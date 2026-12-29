import os
import json
import time
import random
import string
import hashlib
import hmac
import asyncio
import urllib.request
import urllib.parse

from urllib.parse import parse_qsl
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles


# =====================================
# CONFIGURATION
# =====================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

DOMAIN = os.getenv(
    "DOMAIN",
    "https://dominobot-production.up.railway.app"
).rstrip("/")

BOT_USERNAME = os.getenv("BOT_USERNAME", "Domin_osbot")

TURN_TIMEOUT = 30
MAX_PLAYERS = 4
TARGET_SCORE = 100

rooms = {}


# =====================================
# TELEGRAM AUTHENTICATION
# =====================================

def verify_telegram_data(init_data):

    if not init_data or not BOT_TOKEN:
        return None

    try:

        data = dict(parse_qsl(init_data))

        received_hash = data.pop("hash", None)

        if not received_hash:
            return None

        check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            return None

        auth_date = int(data.get("auth_date", 0))

        now = time.time()

        if auth_date > now + 60:
            return None

        if now - auth_date > 86400:
            return None

        user = json.loads(data.get("user", "{}"))

        if not user.get("id"):
            return None

        return user

    except Exception:
        return None


async def get_user(request):

    init_data = request.headers.get(
        "X-Telegram-Init-Data", ""
    )

    user = verify_telegram_data(init_data)

    if not user:
        raise HTTPException(
            status_code=401,
            detail="تعذر التحقق من حساب Telegram. افتح اللعبة من البوت."
        )

    return {
        "id": str(user["id"]),
        "name": str(user.get("first_name", "لاعب"))[:40]
    }


# =====================================
# ROOM HELPERS
# =====================================

def create_room_code():

    while True:

        code = "".join(
            random.choices(
                string.ascii_uppercase + string.digits,
                k=6
            )
        )

        if code not in rooms:
            return code


def new_player(user):

    return {
        "id": user["id"],
        "name": user["name"],
        "hand": [],
        "score": 0,
        "team": 0
    }


def find_player(room, uid):

    for index, player in enumerate(room["players"]):

        if player["id"] == str(uid):
            return index, player

    return None, None


def assign_teams(room):

    if len(room["players"]) == 4:

        for i, player in enumerate(room["players"]):
            player["team"] = 0 if i < 2 else 1

    else:

        for player in room["players"]:
            player["team"] = 0


# =====================================
# DOMINO TILES
# =====================================

def make_tiles():

    return [
        [a, b]
        for a in range(7)
        for b in range(a, 7)
    ]


def deal_tiles(room):

    tiles = make_tiles()

    random.shuffle(tiles)

    room["board"] = []
    room["boneyard"] = []

    for player in room["players"]:

        player["hand"] = tiles[:7]

        del tiles[:7]

    room["boneyard"] = tiles


# =====================================
# ROUND PREPARATION
# =====================================

def prepare_round(room):

    deal_tiles(room)

    starter_index = None

    for i, player in enumerate(room["players"]):

        for tile in player["hand"]:

            if tile == [6, 6]:

                player["hand"].remove(tile)

                starter_index = i

                break

        if starter_index is not None:
            break

    if starter_index is None:
        raise RuntimeError("حجر البداية غير موجود.")

    room["board"] = [[6, 6]]

    room["turn_index"] = starter_index

    room["passes"] = 0

    room["round_over"] = False

    room["started"] = True

    room["turn_started"] = time.time()


# =====================================
# TURN MANAGEMENT
# =====================================

def next_turn(room):

    if not room["players"]:
        return

    room["turn_index"] = (
        room["turn_index"] + 1
    ) % len(room["players"])

    room["turn_started"] = time.time()


def normalize_side(side):

    if side in ("L", "left"):
        return "L"

    if side in ("R", "right"):
        return "R"

    return None


# =====================================
# VALID MOVES
# =====================================

def valid_sides(room, tile):

    if not room["board"]:
        return ["L", "R"]

    left_value = room["board"][0][0]

    right_value = room["board"][-1][1]

    sides = []

    if tile[0] == left_value or tile[1] == left_value:
        sides.append("L")

    if tile[0] == right_value or tile[1] == right_value:
        sides.append("R")

    return sides


def place_tile(room, tile, side):

    if not room["board"]:
        room["board"].append(tile)
        return True

    side = normalize_side(side)

    if side == "L":

        edge = room["board"][0][0]

        if tile[1] == edge:

            room["board"].insert(0, tile)

            return True

        if tile[0] == edge:

            room["board"].insert(
                0,
                [tile[1], tile[0]]
            )

            return True

    if side == "R":

        edge = room["board"][-1][1]

        if tile[0] == edge:

            room["board"].append(tile)

            return True

        if tile[1] == edge:

            room["board"].append(
                [tile[1], tile[0]]
            )

            return True

    return False


# =====================================
# BOARD LAYOUT
# =====================================

def build_board_layout(board):

    layout = []

    x = 30
    y = 30

    direction = 1
    row = 0

    tile_width = 72
    tile_height = 38

    max_x = 850

    for index, tile in enumerate(board):

        if x + tile_width > max_x:

            row += 1
            y += 65

            direction *= -1

            if direction == -1:
                x = max_x - tile_width
            else:
                x = 30

        layout.append({
            "tile": tile,
            "x": x,
            "y": y,
            "rotation": 180 if row % 2 else 0,
            "index": index
        })

        x += direction * (tile_width + 5)

    return layout


# =====================================
# SCORING
# =====================================

def finish_round(room, winning_team=None):

    room["round_over"] = True

    if winning_team is None:

        team_points = {}

        for player in room["players"]:

            points = sum(
                tile[0] + tile[1]
                for tile in player["hand"]
            )

            team = player["team"]

            team_points[team] = (
                team_points.get(team, 0) + points
            )

        winning_team = min(
            team_points,
            key=team_points.get
        )

    points = 0

    for player in room["players"]:

        if player["team"] != winning_team:

            points += sum(
                tile[0] + tile[1]
                for tile in player["hand"]
            )

    for player in room["players"]:

        if player["team"] == winning_team:

            player["score"] += points

    team_scores = {}

    for player in room["players"]:

        team = player["team"]

        team_scores[team] = player["score"]

    room["match_winner"] = None

    for team, score in team_scores.items():

        if score >= TARGET_SCORE:

            room["match_winner"] = team

            break


def check_round_end(room):

    for player in room["players"]:

        if not player["hand"]:

            finish_round(room, player["team"])

            return True

    if room["passes"] >= len(room["players"]):

        finish_round(room)

        return True

    return False


# =====================================
# AUTOMATIC TURN
# =====================================

def automatic_turn(room):

    if not room["started"] or room["round_over"]:
        return

    if time.time() - room["turn_started"] < TURN_TIMEOUT:
        return

    player = room["players"][room["turn_index"]]

    if room["boneyard"]:

        player["hand"].append(
            room["boneyard"].pop()
        )

    room["passes"] += 1

    if check_round_end(room):
        return

    next_turn(room)


# =====================================
# GAME STATE
# =====================================

def get_state(room, uid):

    player_index, player = find_player(room, uid)

    if player is None:

        raise HTTPException(
            status_code=403,
            detail="أنت لست ضمن هذه الغرفة."
        )

    current_index = room["turn_index"]

    is_my_turn = (
        room["started"]
        and not room["round_over"]
        and current_index == player_index
    )

    legal_moves = []

    if is_my_turn:

        for i, tile in enumerate(player["hand"]):

            legal_moves.append({
                "index": i,
                "tile": tile,
                "sides": valid_sides(room, tile)
            })

    seconds_left = TURN_TIMEOUT

    if room["started"] and not room["round_over"]:

        elapsed = time.time() - room["turn_started"]

        seconds_left = max(
            0,
            TURN_TIMEOUT - int(elapsed)
        )

    players_data = []

    for i, p in enumerate(room["players"]):

        players_data.append({
            "id": p["id"],
            "name": p["name"],
            "score": p["score"],
            "team": p["team"],
            "count": len(p["hand"]),
            "seat": i,
            "is_turn": i == current_index
        })

    return {
        "room": room["code"],
        "host": room["host"] == str(uid),
        "started": room["started"],
        "round_over": room["round_over"],
        "my_turn": is_my_turn,
        "players": players_data,
        "hand": player["hand"],
        "board": room["board"],
        "board_layout": build_board_layout(room["board"]),
        "legal_moves": legal_moves,
        "seconds_left": seconds_left,
        "boneyard_count": len(room["boneyard"]),
        "current_player": (
            room["players"][current_index]["name"]
            if room["players"] else None
        ),
        "match_winner": room["match_winner"],
        "passes": room["passes"]
    }


# =====================================
# FASTAPI
# =====================================

@asynccontextmanager
async def lifespan(app):

    yield


app = FastAPI(lifespan=lifespan)

os.makedirs("static", exist_ok=True)

app.mount(
    "/static",
    StaticFiles(directory="static"),
    name="static"
)


@app.get("/")
async def home():

    try:

        with open(
            "static/Game.html",
            "r",
            encoding="utf-8"
        ) as f:

            return HTMLResponse(f.read())

    except FileNotFoundError:

        return HTMLResponse(
            "Game.html not found",
            status_code=404
        )


# =====================================
# CREATE ROOM
# =====================================

@app.post("/api/create")
async def create_room(request: Request):

    user = await get_user(request)

    code = create_room_code()

    player = new_player(user)

    room = {
        "code": code,
        "host": user["id"],
        "players": [player],
        "board": [],
        "boneyard": [],
        "turn_index": 0,
        "started": False,
        "round_over": False,
        "passes": 0,
        "turn_started": time.time(),
        "match_winner": None
    }

    rooms[code] = room

    return {
        "success": True,
        "room": code,
        "code": code,
        "user": user["id"]
    }


# =====================================
# JOIN ROOM
# =====================================

@app.post("/api/join")
async def join_room(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if not code or code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    _, existing = find_player(room, user["id"])

    if existing:

        return {
            "success": True,
            "room": code,
            "user": user["id"]
        }

    if room["started"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة بدأت بالفعل."
        )

    if len(room["players"]) >= MAX_PLAYERS:

        raise HTTPException(
            status_code=400,
            detail="الغرفة ممتلئة."
        )

    room["players"].append(
        new_player(user)
    )

    assign_teams(room)

    return {
        "success": True,
        "room": code,
        "user": user["id"]
    }


# =====================================
# GAME STATE
# =====================================

@app.get("/api/state")
async def game_state(request: Request, room: str):

    user = await get_user(request)

    code = room.upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    game = rooms[code]

    automatic_turn(game)

    return get_state(game, user["id"])


# =====================================
# START GAME
# =====================================

@app.post("/api/start")
async def start_game(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    if room["host"] != user["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع بدء اللعبة."
        )

    if len(room["players"]) < 2:

        raise HTTPException(
            status_code=400,
            detail="تحتاج إلى لاعبين على الأقل."
        )

    if room["started"] and not room["round_over"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة بدأت بالفعل."
        )

    prepare_round(room)

    return {
        "success": True,
        "started": True
    }


# =====================================
# PLAY TILE
# =====================================

@app.post("/api/play")
async def play_tile_api(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    automatic_turn(room)

    if not room["started"] or room["round_over"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة غير نشطة."
        )

    player_index, player = find_player(
        room,
        user["id"]
    )

    if player is None:

        raise HTTPException(
            status_code=403,
            detail="أنت لست ضمن هذه الغرفة."
        )

    if player_index != room["turn_index"]:

        raise HTTPException(
            status_code=400,
            detail="ليس دورك الآن."
        )

    try:

        tile_index = int(body.get("tile"))

    except Exception:

        raise HTTPException(
            status_code=400,
            detail="رقم الحجر غير صحيح."
        )

    if tile_index < 0 or tile_index >= len(player["hand"]):

        raise HTTPException(
            status_code=400,
            detail="الحجر غير موجود."
        )

    tile = player["hand"][tile_index]

    side = normalize_side(body.get("side"))

    if not side or side not in valid_sides(room, tile):

        raise HTTPException(
            status_code=400,
            detail="لا يمكن وضع الحجر في هذه الجهة."
        )

    if not place_tile(room, tile, side):

        raise HTTPException(
            status_code=400,
            detail="تعذر وضع الحجر."
        )

    player["hand"].pop(tile_index)

    room["passes"] = 0

    if check_round_end(room):

        return {
            "success": True,
            "round_over": True
        }

    next_turn(room)

    return {
        "success": True,
        "round_over": False
    }


# =====================================
# DRAW TILE
# =====================================

@app.post("/api/draw")
async def draw_tile_api(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    automatic_turn(room)

    if not room["started"] or room["round_over"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة غير نشطة."
        )

    player_index, player = find_player(
        room,
        user["id"]
    )

    if player is None or player_index != room["turn_index"]:

        raise HTTPException(
            status_code=400,
            detail="ليس دورك."
        )

    if room["boneyard"]:

        player["hand"].append(
            room["boneyard"].pop()
        )

        room["turn_started"] = time.time()

        return {
            "success": True,
            "drawn": True
        }

    room["passes"] += 1

    if check_round_end(room):

        return {
            "success": True,
            "drawn": False,
            "round_over": True
        }

    next_turn(room)

    return {
        "success": True,
        "drawn": False,
        "passed": True
    }


# =====================================
# NEXT ROUND
# =====================================

@app.post("/api/next")
async def next_round(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    if room["host"] != user["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع بدء الجولة."
        )

    if not room["round_over"]:

        raise HTTPException(
            status_code=400,
            detail="الجولة لم تنتهِ بعد."
        )

    if room["match_winner"] is not None:

        raise HTTPException(
            status_code=400,
            detail="انتهت المباراة."
        )

    prepare_round(room)

    return {
        "success": True,
        "started": True
    }


# =====================================
# RESTART MATCH
# =====================================

@app.post("/api/restart")
async def restart_match(request: Request):

    body = await request.json()

    user = await get_user(request)

    code = str(
        body.get("room", "")
    ).upper().strip()

    if code not in rooms:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة."
        )

    room = rooms[code]

    if room["host"] != user["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع إعادة المباراة."
        )

    for player in room["players"]:

        player["score"] = 0

        player["hand"] = []

    room["match_winner"] = None

    prepare_round(room)

    return {
        "success": True,
        "started": True
    }


# =====================================
# TELEGRAM BOT
# =====================================

def telegram_send_message(
    chat_id,
    text,
    reply_markup=None
):

    if not BOT_TOKEN:
        return

    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    data = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_markup:

        data["reply_markup"] = json.dumps(
            reply_markup,
            ensure_ascii=False
        )

    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(data).encode(),
        method="POST"
    )

    try:

        with urllib.request.urlopen(
            request,
            timeout=15
        ) as response:

            response.read()

    except Exception as e:

        print("Telegram send error:", str(e))


# =====================================
# TELEGRAM WEBHOOK
# =====================================

@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):

    update = await request.json()

    message = update.get("message", {})

    chat = message.get("chat", {})

    chat_id = chat.get("id")

    if not chat_id:

        return {"ok": True}

    text = message.get("text", "").strip()

    if text.startswith("/start"):

        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": "🎲 العب الدومينو",
                        "web_app": {
                            "url": DOMAIN
                        }
                    }
                ]
            ]
        }

        await asyncio.to_thread(
            telegram_send_message,
            chat_id,
            "🎲 مرحباً بك في لعبة الدومينو!\n\n"
            "أنشئ غرفة جديدة أو انضم إلى أصدقائك "
            "واستمتع باللعب.",
            keyboard
        )

    else:

        await asyncio.to_thread(
            telegram_send_message,
            chat_id,
            "🎲 لفتح اللعبة اضغط /start"
        )

    return {"ok": True}


# =====================================
# HEALTH CHECK
# =====================================

@app.get("/health")
async def health():

    return {
        "status": "ok",
        "rooms": len(rooms),
        "players": sum(
            len(room["players"])
            for room in rooms.values()
        )
    }
