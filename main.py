import os
import json
import time
import random
import string
import hmac
import hashlib
import urllib.parse
import urllib.request

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI()

TOKEN = os.getenv("BOT_TOKEN", "").strip()
DOMAIN = os.getenv(
    "DOMAIN",
    "https://dominobot-production.up.railway.app"
).rstrip("/")
BOT_USERNAME = os.getenv("BOT_USERNAME", "Domin_osbot").lstrip("@")

rooms = {}
TURN_SECONDS = 10
DIRECTIONS = {"U", "D", "L", "R"}

GRID_W = 17
GRID_H = 19
CENTER_X = GRID_W // 2
CENTER_Y = GRID_H // 2


def error(message, status=400):
    return JSONResponse(
        {"detail": message},
        status_code=status
    )


# =========================
# التحقق من Telegram
# =========================

def verify_telegram(request):

    if not TOKEN:
        return None, "BOT_TOKEN غير مضبوط في Railway"

    raw = request.headers.get(
        "X-Telegram-Init-Data", ""
    )

    if not raw:
        return None, "افتح اللعبة من داخل Telegram"

    try:
        data = dict(
            urllib.parse.parse_qsl(
                raw,
                keep_blank_values=True
            )
        )

        received_hash = data.pop("hash")

        check_string = "\n".join(
            f"{k}={v}"
            for k, v in sorted(data.items())
        )

        secret = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            return None, "فشل التحقق من حساب Telegram"

        auth_date = int(data.get("auth_date", "0"))

        if time.time() - auth_date > 86400:
            return None, "انتهت صلاحية الجلسة"

        user_data = json.loads(data["user"])

        return {
            "id": int(user_data["id"]),
            "name": user_data.get("first_name", "لاعب")
        }, None

    except Exception:
        return None, "بيانات Telegram غير صالحة"


def authenticate(request):

    user, message = verify_telegram(request)

    if message:
        return None, error(message, 401)

    return user, None


async def get_body(request):

    try:
        return await request.json()
    except Exception:
        return {}


# =========================
# الغرف واللاعبون
# =========================

def new_code():

    while True:

        code = "".join(
            random.choices(
                string.ascii_uppercase + string.digits,
                k=6
            )
        )

        if code not in rooms:
            return code


def invite_link(code):
    return f"https://t.me/{BOT_USERNAME}?start={code}"


def game_link(code):
    return f"{DOMAIN}/game?room={code}"


def new_player(user):

    return {
        "id": user["id"],
        "name": user["name"],
        "hand": [],
        "score": 0,
        "rounds": 0,
        "team": 0
    }


def hand_points(player):

    return sum(
        sum(tile)
        for tile in player["hand"]
    )


# =========================
# توزيع الأحجار
# =========================

def create_domino_set():

    return [
        [a, b]
        for a in range(7)
        for b in range(a, 7)
    ]


def deal(room, first=False, starter=0):

    count_players = len(room["players"])

    tiles = create_domino_set()
    random.shuffle(tiles)

    six_six = [6, 6]

    hand_size = 6 if count_players == 4 else 7

    if count_players == 3:
        tiles.remove([0, 0])

    for player in room["players"]:

        player["hand"] = [
            tiles.pop()
            for _ in range(hand_size)
        ]

    room["boneyard"] = tiles
    room["board"] = []
    room["board_layout"] = []

    room["passes"] = 0
    room["round_over"] = False
    room["results"] = []
    room["message"] = ""

    room["first_round"] = first
    room["turn"] = starter % count_players
    room["deadline"] = time.time() + TURN_SECONDS
    room["opening_tile"] = six_six if first else None

    if first:

        holder = next(
            (
                i
                for i, p in enumerate(room["players"])
                if six_six in p["hand"]
            ),
            None
        )

        if holder is not None:

            room["turn"] = holder
            room["opening_tile"] = six_six[:]

        else:

            if six_six in room["boneyard"]:
                room["boneyard"].remove(six_six)

            room["board"] = [six_six[:]]

            room["board_layout"] = [{
                "tile": six_six[:],
                "side": "CENTER",
                "x": CENTER_X,
                "y": CENTER_Y,
                "orientation": "H",
                "direction": "R"
            }]

            room["opening_tile"] = None
            room["turn"] = starter % count_players

            room["message"] = (
                "تم وضع حجر الشيش تلقائياً "
                "لعدم وجوده مع اللاعبين"
            )


# =========================
# أطراف السلسلة
# =========================

def get_endpoints(room):

    if not room["board"]:
        return None, None

    return (
        room["board"][0][0],
        room["board"][-1][1]
    )


def get_valid_sides(room, tile):

    if not room["board"]:

        if room.get("first_round") and room.get("opening_tile"):
            return ["CENTER"] if tile == [6, 6] else []

        return ["R"]

    left, right = get_endpoints(room)

    sides = []

    if left in tile:
        sides.append("L")

    if right in tile:
        sides.append("R")

    return sides


# =========================
# تحديد مواقع الأحجار
# =========================

def route_position(side, step):

    if side == "R":

        x = CENTER_X
        y = CENTER_Y + 1

        for _ in range(step):

            if y < GRID_H - 3 and x % 2 == CENTER_X % 2:
                y += 1

            elif x < GRID_W - 3:
                x += 1

            else:
                y = max(2, y - 1)

        direction = (
            "D" if step == 0
            else "R" if step % 7 == 5
            else "U" if step % 7 == 6
            else "D"
        )

        orientation = (
            "V" if direction in ("U", "D")
            else "H"
        )

        return x, y, orientation, direction

    x = CENTER_X
    y = CENTER_Y - 1

    for _ in range(step):

        if y > 2 and x % 2 == CENTER_X % 2:
            y -= 1

        elif x > 2:
            x -= 1

        else:
            y = min(GRID_H - 3, y + 1)

    direction = (
        "U" if step == 0
        else "L" if step % 7 == 5
        else "D" if step % 7 == 6
        else "U"
    )

    orientation = (
        "V" if direction in ("U", "D")
        else "H"
    )

    return x, y, orientation, direction


def next_layout(room, side, tile):

    existing = [
        item
        for item in room["board_layout"]
        if item.get("side") == side
    ]

    step = len(existing)

    x, y, orientation, direction = route_position(
        side,
        step
    )

    return {
        "tile": tile[:],
        "side": side,
        "step": step,
        "x": x,
        "y": y,
        "orientation": orientation,
        "direction": direction
    }


# =========================
# إنهاء الجولة
# =========================

def end_round(room, winner_index, blocked=False):

    players = room["players"]
    winner = players[winner_index]
    winning_team = winner["team"]
    number = len(players)

    points = 0

    if number == 4:

        points = sum(
            hand_points(p)
            for p in players
            if p["team"] != winning_team
        )

        room["team_scores"][winning_team] += points

        for p in players:
            p["score"] = room["team_scores"][p["team"]]

        winners = [
            i
            for i, p in enumerate(players)
            if p["team"] == winning_team
        ]

        if room["team_scores"][winning_team] >= 100:

room["match_winner"] = (
                "الفريق الأول"
                if winning_team == 0
                else "الفريق الثاني"
            )

    else:

        opponents_points = sum(
            hand_points(p)
            for i, p in enumerate(players)
            if i != winner_index
        )

        points = (
            max(0, opponents_points - hand_points(winner))
            if blocked
            else opponents_points
        )

        winner["score"] += points
        winners = [winner_index]

        if winner["score"] >= 100:
            room["match_winner"] = winner["name"]

    for i in winners:
        players[i]["rounds"] += 1

    room["results"] = []

    for i, p in enumerate(players):

        room["results"].append({
            "name": p["name"],
            "score": p["score"],
            "rounds": p["rounds"],
            "rounds_won": p["rounds"],
            "gained": points if i in winners else 0,
            "remaining": [t[:] for t in p["hand"]],
            "winner": i in winners,
            "team": p["team"]
        })

    room["next_starter"] = winner_index
    room["round_over"] = True

    room["message"] = (
        f"{winner[ name ]} فاز بالجولة "
        f"وحصل على {points} نقطة"
    )

# =========================
# انتقال الدور
# =========================

def advance(room):

    room["turn"] = (
        room["turn"] + 1
    ) % len(room["players"])

    room["deadline"] = time.time() + TURN_SECONDS


# =========================
# وضع حجر الدومينو
# =========================

def play_tile(room, index, tile, side):

    player = room["players"][index]

    if tile not in player["hand"]:
        return "الحجر ليس في يدك"

    if not room["board"]:

        if room.get("first_round") and room.get("opening_tile"):

            if tile != [6, 6]:
                return "يجب أن تبدأ بحجر الشيش 6-6"

            player["hand"].remove(tile)
            room["opening_tile"] = None

            room["board"] = [tile[:]]

            room["board_layout"] = [{
                "tile": tile[:],
                "side": "CENTER",
                "x": CENTER_X,
                "y": CENTER_Y,
                "orientation": "H",
                "direction": "R"
            }]

        else:

            player["hand"].remove(tile)

            room["board"] = [tile[:]]

            room["board_layout"] = [{
                "tile": tile[:],
                "side": "CENTER",
                "x": CENTER_X,
                "y": CENTER_Y,
                "orientation": "H",
                "direction": "R"
            }]

    elif side == "L":

        end = room["board"][0][0]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيسر"

        player["hand"].remove(tile)

        other = (
            tile[1]
            if tile[0] == end
            else tile[0]
        )

        placed = [other, end]

        layout = next_layout(
            room,
            "L",
            placed
        )

        room["board"].insert(0, placed)

        room["board_layout"].insert(
            0,
            layout
        )

    elif side == "R":

        end = room["board"][-1][1]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيمن"

        player["hand"].remove(tile)

        other = (
            tile[1]
            if tile[0] == end
            else tile[0]
        )

        placed = [end, other]

        layout = next_layout(
            room,
            "R",
            placed
        )

        room["board"].append(placed)

        room["board_layout"].append(layout)

    else:

        return "طرف اللعب غير صالح"

    room["passes"] = 0

    if not player["hand"]:

        end_round(room, index)

    else:

        advance(room)

    return None


# =========================
# السحب والتمرير
# =========================

def draw_or_pass(room, index):

    if room["boneyard"]:

        tile = room["boneyard"].pop()

        room["players"][index]["hand"].append(tile)

        room["deadline"] = time.time() + TURN_SECONDS

        room["message"] = "تم سحب حجر؛ أكمل دورك"

    else:

        room["passes"] += 1

        if room["passes"] >= len(room["players"]):

            if len(room["players"]) == 4:

                totals = [

                    sum(
                        hand_points(p)
                        for p in room["players"]
                        if p["team"] == team
                    )

                    for team in (0, 1)
                ]

                winning_team = (
                    0 if totals[0] <= totals[1] else 1
                )

                winner_index = next(
                    i
                    for i, p in enumerate(room["players"])
                    if p["team"] == winning_team
                )

            else:

                winner_index = min(
                    range(len(room["players"])),
                    key=lambda i: hand_points(
                        room["players"][i]
                    )
                )

            end_round(
                room,
                winner_index,
                blocked=True
            )

        else:

            advance(room)


# =========================
# انتهاء الوقت تلقائياً
# =========================

def check_timeout(room):

    if (
        not room["started"]
        or room["round_over"]
        or room["match_winner"]
    ):
        return

    if time.time() <= room["deadline"]:
        return

    index = room["turn"]

    if room["boneyard"]:

        room["players"][index]["hand"].append(
            room["boneyard"].pop()
        )

        room["message"] = (
            "انتهى الوقت؛ تم سحب حجر تلقائياً وانتقل الدور"
        )

    else:

        room["passes"] += 1

        room["message"] = (
            "انتهى الوقت ولا توجد أحجار للسحب"
        )

    advance(room)


# =========================
# الصفحة الرئيسية
# =========================

@app.get("/")
@app.get("/game")
def home():

    path = "static/Game.html"

    if not os.path.exists(path):

        return HTMLResponse(
            "ملف اللعبة غير موجود",
            status_code=500
        )

    with open(path, encoding="utf-8") as file:

        return HTMLResponse(file.read())


# =========================
# إنشاء غرفة
# =========================

@app.post("/api/create")
async def create(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    code = new_code()

    rooms[code] = {

        "host": user["id"],

        "players": [
            new_player(user)
        ],

        "started": False,

        "board": [],

        "board_layout": [],

        "boneyard": [],

        "turn": 0,

        "team_scores": [0, 0],

        "round_over": False,

        "results": [],

        "message": "",

        "match_winner": "",

        "first_round": True,

        "opening_tile": None,

        "passes": 0,

        "deadline": 0,

        "next_starter": 0,

        "round": 1
    }

    return {
        "room": code,
        "share": invite_link(code),
        "game_url": game_link(code)
    }


# =========================
# الانضمام إلى غرفة
# =========================

@app.post("/api/join")
async def join(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(
        data.get("room", "")
    ).upper().strip()

    room = rooms.get(code)

    if not room:

        return error(
            "الغرفة غير موجودة أو انتهت صلاحيتها",
            404
        )

    if any(
        p["id"] == user["id"]
        for p in room["players"]
    ):

        return {
            "ok": True,
            "share": invite_link(code)
        }

    if room["started"]:
        return error("اللعبة بدأت بالفعل")

    if len(room["players"]) >= 4:
        return error("الغرفة ممتلئة")

    room["players"].append(
        new_player(user)
    )

    return {
        "ok": True,
        "share": invite_link(code)
    }


# =========================
# بدء المباراة
# =========================

@app.post("/api/start")
async def start(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:
        return error("الغرفة غير موجودة", 404)

    if room["host"] != user["id"]:

        return error(
            "صاحب الغرفة فقط يستطيع البدء",
            403
        )

    if room["started"]:
        return error("اللعبة بدأت بالفعل")

    number = len(room["players"])

    if number < 2:
        return error("تحتاج لاعبين على الأقل")

    for i, player in enumerate(room["players"]):

        player["team"] = 0 if i in (0, 1) else 1

        player["score"] = 0
        player["rounds"] = 0

    room["team_scores"] = [0, 0]

    room["match_winner"] = ""

    room["round"] = 1

    room["started"] = True

    deal(room, first=True)

    return {"ok": True}


# =========================
# الجولة التالية
# =========================

@app.post("/api/next")
async def next_round(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

room = rooms.get(
        str(data.get("room", "")).upper()
    )

    if not room:
        return error("الغرفة غير موجودة", 404)

    if room["host"] != user["id"]:

        return error(
            "صاحب الغرفة فقط يستطيع الانتقال للجولة التالية",
            403
        )

    if room["round_over"] and not room["match_winner"]:

        room["round"] += 1

        deal(
            room,
            first=False,
            starter=room["next_starter"]
        )

    return {"ok": True}


# =========================
# إعادة المباراة
# =========================

@app.post("/api/restart")
async def restart(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    room = rooms.get(
        str(data.get("room", "")).upper()
    )

    if not room:
        return error("الغرفة غير موجودة", 404)

    if room["host"] != user["id"]:

        return error(
            "صاحب الغرفة فقط يستطيع الإعادة",
            403
        )

    if room["match_winner"]:

        for player in room["players"]:

            player["score"] = 0
            player["rounds"] = 0

        room["team_scores"] = [0, 0]

        room["match_winner"] = ""

        room["round"] = 1

        deal(room, first=True)

    return {"ok": True}

# =========================
# لعب حجر
# =========================

@app.post("/api/play")
async def api_play(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(
        data.get("room", "")
    ).upper()

    room = rooms.get(code)

    if not room:
        return error("الغرفة غير موجودة", 404)

    check_timeout(room)

    index = next(
        (
            i
            for i, player in enumerate(room["players"])
            if player["id"] == user["id"]
        ),
        -1
    )

    if index < 0:
        return error("لست لاعباً في هذه الغرفة", 403)

    if not room["started"]:
        return error("المباراة لم تبدأ")

    if index != room["turn"] or room["round_over"]:
        return error("ليس دورك")

    try:

        raw = data["tile"]

        if not isinstance(raw, list) or len(raw) != 2:
            return error("الحجر غير صالح")

        tile = [
            int(raw[0]),
            int(raw[1])
        ]

    except Exception:

        return error("الحجر غير صالح")

    if any(
        value < 0 or value > 6
        for value in tile
    ):
        return error("أرقام الحجر غير صالحة")

    side = str(
        data.get("side", "R")
    ).upper()

    if side not in ("L", "R", "CENTER"):
        return error("طرف اللعب غير صالح")

    message = play_tile(
        room,
        index,
        tile,
        side
    )

    if message:
        return error(message)

    return {"ok": True}


# =========================
# سحب حجر
# =========================

@app.post("/api/draw")
async def api_draw(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    room = rooms.get(
        str(data.get("room", "")).upper()
    )

    if not room:
        return error("الغرفة غير موجودة", 404)

    check_timeout(room)

    index = next(
        (
            i
            for i, player in enumerate(room["players"])
            if player["id"] == user["id"]
        ),
        -1
    )

    if index < 0:
        return error("لست لاعباً في هذه الغرفة", 403)

    if index != room["turn"] or room["round_over"]:
        return error("ليس دورك")

    draw_or_pass(room, index)

    return {"ok": True}


# =========================
# حالة اللعبة
# =========================

@app.get("/api/state")
def state(request: Request, room: str):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    code = room.upper()

    game = rooms.get(code)

    if not game:
        return error(
            "الغرفة غير موجودة أو انتهت صلاحيتها",
            404
        )

    check_timeout(game)

    my_index = next(
        (
            i
            for i, player in enumerate(game["players"])
            if player["id"] == user["id"]
        ),
        -1
    )

    if my_index < 0:
        return error(
            "لم تنضم إلى هذه الغرفة بعد",
            403
        )

    hand = game["players"][my_index]["hand"]

    legal_moves = []

    for idx, tile in enumerate(hand):

        legal_moves.append({

            "index": idx,

            "tile": tile[:],

            "sides": get_valid_sides(
                game,
                tile
            )
        })

    left, right = get_endpoints(game)

    return {

        "room": code,

        "host": game["host"] == user["id"],

        "started": game["started"],

        "players": [

            {
                "id": player["id"],
                "name": player["name"],
                "score": player["score"],
                "rounds": player["rounds"],
                "rounds_won": player["rounds"],
                "team": player["team"],
                "count": len(player["hand"]),
                "turn": i == game["turn"],
                "me": i == my_index,

                "seat": [
                    "bottom",
                    "top",
                    "right",
                    "left"
                ][i]
            }

            for i, player in enumerate(game["players"])
        ],

        "hand": [
            tile[:]
            for tile in hand
        ],

        "board": game["board"],

        "board_layout": game["board_layout"],

        "legal_moves": legal_moves,

        "boneyard": len(game["boneyard"]),

        "my_turn": (
            my_index == game["turn"]
            and game["started"]
            and not game["round_over"]
        ),

        "seconds": max(
            0,
            int(game["deadline"] - time.time())
        ) if game["started"] else 0,

        "seconds_left": max(
            0,
            int(game["deadline"] - time.time())
        ) if game["started"] else 0,

        "turn_seconds": TURN_SECONDS,

        "round": game["round"],

        "round_over": game["round_over"],

        "results": game["results"],

        "message": game["message"],

        "match_winner": game["match_winner"],

        "first_round": game["first_round"],

        "first_move": (
            game["first_round"]
            and not game["board"]
        ),

        "opening_tile": game.get("opening_tile"),

        "left": left,

        "right": right,

        "grid": {
            "width": GRID_W,
            "height": GRID_H,
            "center_x": CENTER_X,
            "center_y": CENTER_Y
        },

        "share": invite_link(code),

        "game_url": game_link(code)
    }


# =========================
# استقبال رسائل Telegram
# =========================

@app.post("/webhook")
async def webhook(request: Request):

    data = await get_body(request)

    message = data.get("message") or {}

    chat = (
        message.get("chat") or {}
    ).get("id")

    text_value = message.get("text") or ""

    if not chat or not text_value.startswith("/start"):
        return {"ok": True}

    parts = text_value.split(maxsplit=1)

    code = (
        parts[1].strip().upper()
        if len(parts) > 1
        else ""
    )

    if code and code not in rooms:
        code = ""

    if code:

        message_text = (
            "🎉 تمت دعوتك إلى غرفة دومينو!\n"
            "اضغط الزر أدناه للانضمام إلى الغرفة."
        )

        url = game_link(code)

    else:

        message_text = (
            "أهلاً بك في لعبة الدومينو!\n"
            "اضغط الزر أدناه لفتح اللعبة."
        )

        url = DOMAIN + "/game"

    payload = {

        "chat_id": chat,

        "text": message_text,

        "reply_markup": {

            "inline_keyboard": [[

                {
                    "text": "العب الدومينو 🁣",

                    "web_app": {
                        "url": url
                    }
                }

            ]]
        }
    }

    request_data = urllib.request.Request(

        f"https://api.telegram.org/bot{TOKEN}/sendMessage",

        data=json.dumps(payload).encode(),

        headers={
            "Content-Type": "application/json"
        }
    )

    try:

        urllib.request.urlopen(
            request_data,
            timeout=10
        ).read()

    except Exception as exc:

        print(
            "Telegram sendMessage error:",
            exc
        )

    return {"ok": True}


# =========================
# إعداد Webhook
# =========================

@app.on_event("startup")
def setup():

    if TOKEN and DOMAIN.startswith("https://"):

        try:

            payload = json.dumps({

                "url": DOMAIN + "/webhook"

            }).encode()

            request_data = urllib.request.Request(

                f"https://api.telegram.org/bot{TOKEN}/setWebhook",

                data=payload,

                headers={
                    "Content-Type": "application/json"
                }
            )

            response = urllib.request.urlopen(
                request_data,
                timeout=10
            )

            print(
                "Webhook:",
                response.read().decode()
            )

        except Exception as exc:

            print(
                "Webhook setup error:",
                exc
            )
