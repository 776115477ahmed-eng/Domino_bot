import os
import json
import time
import random
import string
import hashlib
import hmac

from urllib.parse import parse_qsl

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles


# =========================================
# إعدادات التطبيق
# =========================================

app = FastAPI(title="Telegram Domino Game")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

DOMAIN = os.getenv(
    "DOMAIN",
    "https://dominobot-production.up.railway.app"
).rstrip("/")

BOT_USERNAME = os.getenv(
    "BOT_USERNAME",
    "Domin_osbot"
)

TURN_SECONDS = 10
WIN_SCORE = 100

rooms = {}


# =========================================
# ملفات الواجهة
# =========================================

if os.path.isdir("static"):
    app.mount(
        "/static",
        StaticFiles(directory="static"),
        name="static"
    )


@app.get("/", response_class=HTMLResponse)
async def home():

    if os.path.isfile("static/Game.html"):
        return FileResponse("static/Game.html")

    return HTMLResponse(
        "<h2>Domino server is running</h2>"
    )


# =========================================
# التحقق من Telegram
# =========================================

def verify_telegram_data(init_data):

    if not BOT_TOKEN:
        raise HTTPException(
            status_code=500,
            detail="BOT_TOKEN غير مضبوط في Railway"
        )

    if not init_data:
        raise HTTPException(
            status_code=401,
            detail="افتح اللعبة من Telegram"
        )

    try:

        parsed = dict(parse_qsl(init_data))

        received_hash = parsed.pop("hash", None)

        if not received_hash:
            raise ValueError("Missing hash")

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(parsed.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            raise ValueError("Invalid hash")

        user_data = json.loads(parsed["user"])

        # التحقق من حداثة بيانات Telegram
        auth_date = int(parsed.get("auth_date", 0))

        if abs(time.time() - auth_date) > 86400:
            raise ValueError("Expired Telegram data")

        return user_data

    except Exception:

        raise HTTPException(
            status_code=401,
            detail="بيانات Telegram غير صحيحة أو منتهية"
        )


async def get_user(request: Request):

    init_data = request.headers.get(
        "X-Telegram-Init-Data",
        ""
    )

    return verify_telegram_data(init_data)


# =========================================
# إنشاء رمز الغرفة
# =========================================

def generate_room_code():

    while True:

        code = "".join(
            random.choices(
                string.ascii_uppercase + string.digits,
                k=6
            )
        )

        if code not in rooms:
            return code


# =========================================
# بيانات اللاعب
# =========================================

def new_player(user):

    name = user.get("first_name", "لاعب")

    if user.get("last_name"):
        name += " " + user["last_name"]

    return {
        "id": str(user["id"]),
        "name": name,
        "hand": [],
        "score": 0,
        "team": 0,
        "seat": "",
        "joined_at": time.time()
    }


def find_player(room, user_id):

    for player in room["players"]:

        if player["id"] == str(user_id):
            return player

    return None


# =========================================
# إنشاء مجموعة الأحجار
# =========================================

def create_domino_set():

    return [
        [a, b]
        for a in range(7)
        for b in range(a, 7)
    ]


# =========================================
# توزيع الأحجار
# =========================================

def deal(room):

    tiles = create_domino_set()

    random.shuffle(tiles)

    players = room["players"]

    room["board"] = []
    room["board_layout"] = []
    room["passes"] = 0
    room["boneyard"] = []

    count = 6 if len(players) == 4 else 7

    for player in players:

        player["hand"] = [
            tiles.pop()
            for _ in range(count)
        ]

    room["boneyard"] = tiles

    room["turn_index"] = 0

    room["started"] = False
    room["round_over"] = False
    room["message"] = ""
    room["turn_started"] = None
    room["match_winner"] = None


# =========================================
# توزيع المقاعد والفرق
# =========================================

def assign_seats(room):

    players = room["players"]

    layouts = {
        2: ["bottom", "top"],
        3: ["bottom", "top", "right"],
        4: ["bottom", "top", "right", "left"]
    }

    seats = layouts[len(players)]

    for index, player in enumerate(players):

        player["seat"] = seats[index]

        if len(players) == 4:

            player["team"] = (
                0 if index < 2 else 1
            )

        else:

            player["team"] = index


# =========================================
# أطراف الميدان
# =========================================

def board_ends(room):

    board = room["board"]

    if not board:
        return None, None

    return board[0][0], board[-1][1]


# =========================================
# معرفة الأطراف القانونية
# =========================================

def valid_sides(room, tile):

    if not room["board"]:
        return ["R"]

    left, right = board_ends(room)

    sides = []

    if tile[0] == left or tile[1] == left:
        sides.append("L")

    if tile[0] == right or tile[1] == right:
        sides.append("R")

    return sides


def get_legal_moves(room, player):

    moves = []

    for index, tile in enumerate(player["hand"]):

        sides = valid_sides(room, tile)

        if sides:

            moves.append({
                "index": index,
                "tile": tile,
                "sides": sides
            })

    return moves


# =========================================
# اللاعب صاحب الدور
# =========================================

def current_player(room):

    players = room["players"]

    if not players:
        return None

    return players[
        room["turn_index"] % len(players)
    ]


def advance_turn(room):

    room["turn_index"] = (
        room["turn_index"] + 1
    ) % len(room["players"])

    room["turn_started"] = time.time()


# =========================================
# محرك ترتيب الأحجار
# =========================================

def build_board_layout(board):

    layout = []

    # مساحة الميدان الافتراضية
    center_x = 600
    center_y = 300

    tile_width = 68
    tile_height = 36

    # ترتيب متعرج على صفوف
    tiles_per_row = 12

    for index, tile in enumerate(board):

        row = index // tiles_per_row

        position = index % tiles_per_row

        if row % 2 == 0:

            column = position

        else:

            column = tiles_per_row - 1 - position

        x = center_x + (
            column - 5
        ) * 74

        y = center_y + row * 48

        vertical = row % 2 == 1

        layout.append({

            "tile": tile,

            "x": x,

            "y": y,

            "vertical": vertical,

            "rotation": (
                90 if vertical else 0
            ),

            "sequence": index

        })

    return layout


# =========================================
# بدء الجولة
# =========================================

def prepare_round(room):

    deal(room)

    assign_seats(room)

    room["started"] = True

    room["round_over"] = False

    room["team_scores"] = room.get(
        "team_scores",
        {}
    )

    room["message"] = "بدأت الجولة"

    # البحث عن حجر 6-6

    starter = None

    for index, player in enumerate(room["players"]):

        for tile in player["hand"]:

            if tile == [6, 6]:

                starter = index
                break

        if starter is not None:
            break

    if starter is None:

        # وضع 6-6 تلقائياً
        # إذا لم يمتلكه أي لاعب

        room["board"].append([6, 6])

        room["turn_index"] = 0

    else:

        player = room["players"][starter]

        player["hand"].remove([6, 6])

        room["board"].append([6, 6])

        room["turn_index"] = starter

    room["board_layout"] = build_board_layout(
        room["board"]
    )

    room["turn_started"] = time.time()


# =========================================
# حساب النقاط المتبقية
# =========================================

def hand_points(player):

    return sum(
        a + b
        for a, b in player["hand"]
    )


# =========================================
# إنهاء الجولة
# =========================================

def end_round(room, winner=None):

    if room["round_over"]:
        return

    players = room["players"]

    if not players:
        return

    if winner is None:

        winner = min(
            players,
            key=hand_points
        )

    winning_team = winner["team"]

    if len(players) == 4:

        points = sum(
            hand_points(player)
            for player in players
            if player["team"] != winning_team
        )

    else:

        points = sum(
            hand_points(player)
            for player in players
            if player["id"] != winner["id"]
        )

    scores = room.setdefault(
        "team_scores",
        {}
    )

    team_key = str(winning_team)

    scores[team_key] = (
        scores.get(team_key, 0) + points
    )

    room["round_over"] = True

    room["started"] = True

    room["turn_started"] = None

    if scores[team_key] >= WIN_SCORE:

        room["match_winner"] = winning_team

        room["message"] = (
            f"انتهت المباراة! "
            f"الفائز هو فريق {winning_team + 1}"
        )

    else:

        room["message"] = (
            f"{winner['name']} فاز بالجولة "
            f"وحصل على {points} نقطة"
        )


# =========================================
# التحقق من انتهاء الجولة
# =========================================

def check_round_end(room):

    for player in room["players"]:

        if not player["hand"]:

            end_round(room, player)

            return True

    return False


# =========================================
# فحص انتهاء الوقت
# =========================================

def check_timeout(room):

    if not room["started"]:
        return

    if room["round_over"]:
        return

    if room["turn_started"] is None:
        return

    elapsed = time.time() - room["turn_started"]

    if elapsed < TURN_SECONDS:
        return

    player = current_player(room)

    if not player:
        return

    # السحب التلقائي عند انتهاء الوقت

    if room["boneyard"]:

        tile = room["boneyard"].pop()

        player["hand"].append(tile)

        room["message"] = (
            f"انتهى وقت {player['name']} "
            f"وتم سحب حجر تلقائياً"
        )

    else:

        room["passes"] += 1

        room["message"] = (
            f"انتهى وقت {player['name']} "
            f"وتم تجاوز دوره"
        )

    advance_turn(room)

    # إذا مر جميع اللاعبين دون لعب
    if room["passes"] >= len(room["players"]):

        if not any(
            get_legal_moves(room, p)
            for p in room["players"]
        ):

            end_round(room)

            return

        room["passes"] = 0


# =========================================
# وضع حجر في الميدان
# =========================================

def play_tile(room, player, tile, side):

    if room["round_over"]:
        raise HTTPException(
            status_code=400,
            detail="انتهت الجولة"
        )

    if current_player(room) != player:
        raise HTTPException(
            status_code=400,
            detail="ليس دورك الآن"
        )

    if tile not in player["hand"]:
        raise HTTPException(
            status_code=400,
            detail="هذا الحجر غير موجود في يدك"
        )

    side = str(side).upper()

    if side not in ["L", "R"]:
        raise HTTPException(
            status_code=400,
            detail="الطرف غير صحيح"
        )

    sides = valid_sides(room, tile)

    if side not in sides:
        raise HTTPException(
            status_code=400,
            detail="لا يمكن وضع الحجر في هذا الطرف"
        )

    placed = tile.copy()

    if not room["board"]:

        room["board"].append(placed)

    elif side == "R":

        right = room["board"][-1][1]

        if placed[0] == right:

            pass

        elif placed[1] == right:

            placed.reverse()

        else:

            raise HTTPException(
                status_code=400,
                detail="الحجر لا يتصل بالطرف الأيمن"
            )

        room["board"].append(placed)

    else:

        left = room["board"][0][0]

        if placed[1] == left:

            pass

        elif placed[0] == left:

            placed.reverse()

        else:

            raise HTTPException(
                status_code=400,
                detail="الحجر لا يتصل بالطرف الأيسر"
            )

        room["board"].insert(0, placed)

    player["hand"].remove(tile)

    room["passes"] = 0

    room["board_layout"] = build_board_layout(
        room["board"]
    )

    room["message"] = (
        f"{player['name']} وضع حجراً"
    )

    if check_round_end(room):
        return

    advance_turn(room)


# =========================================
# السحب اليدوي
# =========================================

def draw_or_pass(room, player):

    if room["round_over"]:
        raise HTTPException(
            status_code=400,
            detail="انتهت الجولة"
        )

    if current_player(room) != player:
        raise HTTPException(
            status_code=400,
            detail="ليس دورك"
        )

    if get_legal_moves(room, player):

        raise HTTPException(
            status_code=400,
            detail="لديك حجر يمكنك لعبه"
        )

    if room["boneyard"]:

        tile = room["boneyard"].pop()

        player["hand"].append(tile)

        room["message"] = (
            f"{player['name']} سحب حجراً"
        )

        room["turn_started"] = time.time()

        return

    room["passes"] += 1

    room["message"] = (
        f"{player['name']} مرر دوره"
    )

    advance_turn(room)

    if room["passes"] >= len(room["players"]):

        if not any(
            get_legal_moves(room, p)
            for p in room["players"]
        ):

            end_round(room)

        else:

            room["passes"] = 0


# =========================================
# الوقت المتبقي
# =========================================

def seconds_left(room):

    if not room["started"]:
        return TURN_SECONDS

    if room["round_over"]:
        return 0

    if room["turn_started"] is None:
        return TURN_SECONDS

    elapsed = time.time() - room["turn_started"]

    remaining = TURN_SECONDS - int(elapsed)

    return max(0, remaining)


# =========================================
# إنشاء الغرفة
# =========================================

@app.post("/api/create")
async def create_room(request: Request):

    user = await get_user(request)

    code = generate_room_code()

    player = new_player(user)

    room = {

        "code": code,

        "host": str(user["id"]),

        "players": [player],

        "board": [],

        "board_layout": [],

        "boneyard": [],

        "turn_index": 0,

        "started": False,

        "round_over": False,

        "message": "",

        "passes": 0,

        "team_scores": {},

        "match_winner": None,

        "turn_started": None

    }

    rooms[code] = room

    return {
        "success": True,
        "room": code,
        "code": code
    }


# =========================================
# الانضمام إلى غرفة
# =========================================

@app.post("/api/join")
async def join_room(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).strip().upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    existing = find_player(
        room,
        user["id"]
    )

    if existing:

        return {
            "success": True,
            "room": code
        }

    if room["started"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة بدأت بالفعل"
        )

    if len(room["players"]) >= 4:

        raise HTTPException(
            status_code=400,
            detail="الغرفة ممتلئة"
        )

    room["players"].append(
        new_player(user)
    )

    return {
        "success": True,
        "room": code
    }


# =========================================
# حالة اللعبة
# =========================================

@app.get("/api/state")
async def game_state(request: Request):

    user = await get_user(request)

    code = request.query_params.get(
        "room",
        ""
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست عضواً في هذه الغرفة"
        )

    check_timeout(room)

    active = current_player(room)

    players_data = []

    for item in room["players"]:

        players_data.append({

            "id": item["id"],

            "name": item["name"],

            "count": len(item["hand"]),

            "score": room.get(
                "team_scores",
                {}
            ).get(
                str(item["team"]),
                0
            ),

            "team": item["team"],

            "seat": item["seat"],

            "me": item["id"] == player["id"],

            "turn": (
                active is not None
                and active["id"] == item["id"]
            )

        })

    legal_moves = []

    if room["started"] and not room["round_over"]:

        legal_moves = get_legal_moves(
            room,
            player
        )

    return {

        "success": True,

        "room": code,

        "host": (
            room["host"] == player["id"]
        ),

        "players": players_data,

        "started": room["started"],

        "round_over": room["round_over"],

        "my_turn": (
            active is not None
            and active["id"] == player["id"]
            and room["started"]
            and not room["round_over"]
        ),

        "hand": player["hand"],

        "board": room["board"],

        "board_layout": room["board_layout"],

        "legal_moves": legal_moves,

        "seconds_left": seconds_left(room),

        "seconds": seconds_left(room),

        "boneyard_count": len(room["boneyard"]),

        "team_scores": room.get(
            "team_scores",
            {}
        ),

        "match_winner": room.get(
            "match_winner"
        ),

        "message": room["message"]

    }


# =========================================
# بدء المباراة
# =========================================

@app.post("/api/start")
async def start_game(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست في الغرفة"
        )

    if room["host"] != player["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع بدء اللعبة"
        )

    if len(room["players"]) < 2:

        raise HTTPException(
            status_code=400,
            detail="تحتاج إلى لاعبين على الأقل"
        )

    if room["started"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة بدأت بالفعل"
        )

    prepare_round(room)

    return {
        "success": True,
        "message": "بدأت اللعبة"
    }


# =========================================
# لعب حجر
# =========================================

@app.post("/api/play")
async def api_play(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست في الغرفة"
        )

    if not room["started"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة لم تبدأ"
        )

    tile = data.get("tile")

    if not isinstance(tile, list) or len(tile) != 2:

        raise HTTPException(
            status_code=400,
            detail="الحجر غير صحيح"
        )

    try:

        tile = [
            int(tile[0]),
            int(tile[1])
        ]

    except Exception:

        raise HTTPException(
            status_code=400,
            detail="قيم الحجر غير صحيحة"
        )

    if any(
        value < 0 or value > 6
        for value in tile
    ):

        raise HTTPException(
            status_code=400,
            detail="قيم الحجر خارج النطاق"
        )

    side = data.get("side", "R")

    play_tile(
        room,
        player,
        tile,
        side
    )

    return {
        "success": True,
        "message": room["message"]
    }


# =========================================
# سحب حجر
# =========================================

@app.post("/api/draw")
async def api_draw(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست في الغرفة"
        )

    if not room["started"]:

        raise HTTPException(
            status_code=400,
            detail="اللعبة لم تبدأ"
        )

    draw_or_pass(
        room,
        player
    )

    return {
        "success": True,
        "message": room["message"]
    }


# =========================================
# الجولة التالية
# =========================================

@app.post("/api/next")
async def next_round(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست في الغرفة"
        )

    if room["host"] != player["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع بدء الجولة التالية"
        )

    if not room["round_over"]:

        raise HTTPException(
            status_code=400,
            detail="الجولة لم تنتهِ بعد"
        )

    if room.get("match_winner") is not None:

        raise HTTPException(
            status_code=400,
            detail="انتهت المباراة، استخدم إعادة المباراة"
        )

    prepare_round(room)

    return {
        "success": True,
        "message": "بدأت الجولة التالية"
    }


# =========================================
# إعادة المباراة
# =========================================

@app.post("/api/restart")
async def restart_game(request: Request):

    user = await get_user(request)

    data = await request.json()

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:

        raise HTTPException(
            status_code=404,
            detail="الغرفة غير موجودة"
        )

    player = find_player(
        room,
        user["id"]
    )

    if not player:

        raise HTTPException(
            status_code=403,
            detail="أنت لست في الغرفة"
        )

    if room["host"] != player["id"]:

        raise HTTPException(
            status_code=403,
            detail="صاحب الغرفة فقط يستطيع إعادة المباراة"
        )

    room["team_scores"] = {}

    room["match_winner"] = None

    prepare_round(room)

    return {
        "success": True,
        "message": "تمت إعادة المباراة"
    }


# =========================================
# فحص صحة الخادم
# =========================================

@app.get("/health")
async def health():

    return {
        "status": "ok",
        "game": "domino",
        "rooms": len(rooms)
    }
