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

BOT_USERNAME = "Domin_osbot"

rooms = {}

DIRECTIONS = {"U", "D", "L", "R"}

# حجم الميدان المنطقي
BOARD_WIDTH = 25
BOARD_HEIGHT = 15

CENTER_X = 12
CENTER_Y = 7


def error(message, status=400):
    return JSONResponse(
        {"detail": message},
        status_code=status
    )


# =====================================
# التحقق من Telegram
# =====================================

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
            f"{key}={value}"
            for key, value in sorted(data.items())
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


# =====================================
# الغرف
# =====================================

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

    return (
        f"https://t.me/{BOT_USERNAME}"
        f"?start={code}"
    )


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


# =====================================
# إنشاء مجموعة الدومينو
# =====================================

def create_domino_set():

    return [
        [a, b]
        for a in range(7)
        for b in range(a, 7)
    ]


# =====================================
# مسار الأحجار
# =====================================

def create_route(side):

    route = []

    # المسار الأيمن:
    # نزول ثم التفاف يمين ثم صعود
    if side == "R":

        # النزول
        for y in range(9, 14, 2):

            route.append({
                "x": CENTER_X,
                "y": y,
                "orientation": "V",
                "direction": "D"
            })

        # الالتفاف إلى اليمين
        for x in range(14, 19, 2):

            route.append({
                "x": x,
                "y": 13,
                "orientation": "H",
                "direction": "R"
            })

        # الصعود
        for y in range(11, 3, -2):

            route.append({
                "x": 18,
                "y": y,
                "orientation": "V",
                "direction": "U"
            })

        # الالتفاف التالي إلى اليسار
        for x in range(16, 9, -2):

            route.append({
                "x": x,
                "y": 3,
                "orientation": "H",
                "direction": "L"
            })

    # المسار الأيسر:
    # صعود ثم التفاف يسار ثم نزول
    elif side == "L":

        # الصعود
        for y in range(5, 0, -2):

            route.append({
                "x": CENTER_X,
                "y": y,
                "orientation": "V",
                "direction": "U"
            })

        # الالتفاف إلى اليسار
        for x in range(10, 5, -2):

            route.append({
                "x": x,
                "y": 1,
                "orientation": "H",
                "direction": "L"
            })

        # النزول
        for y in range(3, 12, 2):

            route.append({
                "x": 6,
                "y": y,
                "orientation": "V",
                "direction": "D"
            })

        # الالتفاف التالي إلى اليمين
        for x in range(8, 15, 2):

            route.append({
                "x": x,
                "y": 11,
                "orientation": "H",
                "direction": "R"
            })

    return route


def get_layout_position(room, side):

    layout = room["board_layout"]

    used = sum(
        1
        for item in layout
        if item.get("side") == side
    )

    route = create_route(side)

    if used >= len(route):
        return None

    return route[used]


# =====================================
# توزيع الأحجار
# =====================================

def deal(room, first=False, starter=0):

    number = len(room["players"])

    tiles = create_domino_set()

    if number == 3:
        tiles.remove([0, 0])

    random.shuffle(tiles)

    count = 9 if number == 3 else 7

    for player in room["players"]:

        player["hand"] = [
            tiles.pop()
            for _ in range(count)
        ]

    room["boneyard"] = tiles

    room["board"] = []

    room["board_layout"] = []

    room["passes"] = 0

    room["round_over"] = False

    room["results"] = []

    room["message"] = ""

    room["first_round"] = first

    room["turn"] = starter % number

    room["deadline"] = time.time() + 30

    if first:

        for index, player in enumerate(room["players"]):

            if [6, 6] in player["hand"]:

                room["turn"] = index
                break


# =====================================
# أطراف السلسلة
# =====================================

def get_endpoints(room):

    board = room["board"]

    if not board:
        return None, None

    return board[0][0], board[-1][1]


def get_valid_sides(room, tile):

    board = room["board"]

    if not board:
        return ["R"]

    left, right = get_endpoints(room)

    sides = []

    if left in tile:
        sides.append("L")

    if right in tile:
        sides.append("R")

    return sides


# =====================================
# إنهاء الجولة
# =====================================

def end_round(room, winner_index, blocked=False):

    number = len(room["players"])

    winner = room["players"][winner_index]

    winning_team = winner["team"]

    points = 0

    if number == 4:

        points = sum(
            hand_points(player)
            for player in room["players"]
            if player["team"] != winning_team
        )

        room["team_scores"][winning_team] += points

        for player in room["players"]:

            player["score"] = room["team_scores"][
                player["team"]
            ]

        winners = [
            i
            for i, player in enumerate(room["players"])
            if player["team"] == winning_team
        ]

        if room["team_scores"][winning_team] >= 100:

            room["match_winner"] = (
                "الفريق الأول"
                if winning_team == 0
                else "الفريق الثاني"
            )

    else:

        opponents_points = sum(
            hand_points(player)
            for i, player in enumerate(room["players"])
            if i != winner_index
        )

        if blocked:

            points = max(
                0,
                opponents_points - hand_points(winner)
            )

        else:

            points = opponents_points

        winner["score"] += points

        winners = [winner_index]

        if winner["score"] >= 100:
            room["match_winner"] = winner["name"]

    for index in winners:
        room["players"][index]["rounds"] += 1

    room["results"] = []

    for index, player in enumerate(room["players"]):

        room["results"].append({

            "name": player["name"],
            "score": player["score"],
            "rounds": player["rounds"],
            "rounds_won": player["rounds"],
            "gained": points if index in winners else 0,

            "remaining": [
                list(tile)
                for tile in player["hand"]
            ],

            "winner": index in winners,
            "team": player["team"]
        })

    room["next_starter"] = winner_index

    room["round_over"] = True

    room["message"] = (
        winner["name"]
        + " فاز بالجولة وحصل على "
        + str(points)
        + " نقطة"
    )


# =====================================
# انتقال الدور
# =====================================

def advance(room):

    room["turn"] = (
        room["turn"] + 1
    ) % len(room["players"])

    room["deadline"] = time.time() + 30


# =====================================
# وضع الحجر
# =====================================

def play_tile(room, index, tile, side):

    player = room["players"][index]

    if tile not in player["hand"]:
        return "الحجر ليس في يدك"

    board = room["board"]

    if not board:

        if room["first_round"] and tile != [6, 6]:
            return "الجولة الأولى تبدأ بحجر 6-6"

        player["hand"].remove(tile)

        room["board"] = [tile[:]]

        room["board_layout"] = [{
            "side": "CENTER",
            "x": CENTER_X,
            "y": CENTER_Y,
            "direction": "H",
            "orientation": "H",
            "tile": tile[:]
        }]

    elif side == "L":

        end = board[0][0]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيسر"

        position = get_layout_position(room, "L")

        if position is None:
            return "وصل مسار الأحجار إلى نهايته"

        player["hand"].remove(tile)

        other = (
            tile[1]
            if tile[0] == end
            else tile[0]
        )

        placed_tile = [other, end]

        room["board"].insert(0, placed_tile)

        room["board_layout"].append({

            "side": "L",

            "x": position["x"],

            "y": position["y"],

            "direction": position["direction"],

            "orientation": position["orientation"],

            "tile": placed_tile[:]

        })

    elif side == "R":

        end = board[-1][1]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيمن"

        position = get_layout_position(room, "R")

        if position is None:
            return "وصل مسار الأحجار إلى نهايته"

        player["hand"].remove(tile)

        other = (
            tile[1]
            if tile[0] == end
            else tile[0]
        )

        placed_tile = [end, other]

        room["board"].append(placed_tile)

        room["board_layout"].append({

            "side": "R",

            "x": position["x"],

            "y": position["y"],

            "direction": position["direction"],

            "orientation": position["orientation"],

            "tile": placed_tile[:]

        })

    else:

        return "طرف اللعب غير صالح"

    room["passes"] = 0

    if not player["hand"]:

        end_round(room, index)

    else:

        advance(room)

    return None


# =====================================
# السحب والتمرير
# =====================================

def draw_or_pass(room, index):

    if room["boneyard"]:

        tile = room["boneyard"].pop()

        room["players"][index]["hand"].append(tile)

        room["deadline"] = time.time() + 30

    else:

        room["passes"] += 1

        if room["passes"] >= len(room["players"]):

            if len(room["players"]) == 4:

                team_points = [

                    sum(
                        hand_points(player)
                        for player in room["players"]
                        if player["team"] == team
                    )

                    for team in (0, 1)
                ]

                winning_team = (
                    0
                    if team_points[0] <= team_points[1]
                    else 1
                )

                winner_index = next(
                    i
                    for i, player in enumerate(room["players"])
                    if player["team"] == winning_team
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


# =====================================
# انتهاء الوقت
# =====================================

def check_timeout(room):

    if not room["started"]:
        return

    if room["round_over"] or room["match_winner"]:
        return

    if time.time() <= room["deadline"]:
        return

    index = room["turn"]

    if len(room["players"]) == 4:
        advance(room)
    else:
        draw_or_pass(room, index)


# =====================================
# الصفحة الرئيسية
# =====================================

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


# =====================================
# إنشاء غرفة
# =====================================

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

        "passes": 0,

        "deadline": 0,

        "next_starter": 0,

        "round": 1
    }

    return {
        "room": code,
        "share": invite_link(code)
    }


# =====================================
# الانضمام
# =====================================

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
        return error("الغرفة غير موجودة أو انتهت صلاحيتها", 404)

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


# =====================================
# بدء المباراة
# =====================================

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
        return error("صاحب الغرفة فقط يستطيع البدء", 403)

    if room["started"]:
        return error("اللعبة بدأت بالفعل")

    if len(room["players"]) < 2:
        return error("تحتاج لاعبين على الأقل")

    for index, player in enumerate(room["players"]):

        player["team"] = 0 if index < 2 else 1

        player["score"] = 0
        player["rounds"] = 0

    room["team_scores"] = [0, 0]

    room["match_winner"] = ""

    room["round"] = 1

    room["started"] = True

    deal(room, first=True)

    return {"ok": True}


# =====================================
# الجولة التالية
# =====================================

@app.post("/api/next")
async def next_round(request: Request):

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
        return error("صاحب الغرفة فقط يستطيع الانتقال للجولة التالية", 403)

    if room["round_over"] and not room["match_winner"]:

        room["round"] += 1

        deal(
            room,
            first=False,
            starter=room["next_starter"]
        )

    return {"ok": True}


# =====================================
# إعادة المباراة
# =====================================

@app.post("/api/restart")
async def restart(request: Request):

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
        return error("صاحب الغرفة فقط يستطيع الإعادة", 403)

    if room["match_winner"]:

        for player in room["players"]:

            player["score"] = 0
            player["rounds"] = 0

        room["team_scores"] = [0, 0]

        room["match_winner"] = ""

        room["round"] = 1

        deal(room, first=True)

    return {"ok": True}


# =====================================
# لعب حجر
# =====================================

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

        raw_tile = data["tile"]

        if not isinstance(raw_tile, list) or len(raw_tile) != 2:
            return error("الحجر غير صالح")

        tile = [
            int(raw_tile[0]),
            int(raw_tile[1])
        ]

    except Exception:

        return error("الحجر غير صالح")

    if any(x < 0 or x > 6 for x in tile):
        return error("أرقام الحجر غير صالحة")

    side = str(
        data.get("side", "R")
    ).upper()

    if side not in ("L", "R"):
        return error("طرف اللعب غير صالح")

    message = play_tile(
        room,
        index,
        tile,
        side
    )

    if message:
        return error(message)

    left, right = get_endpoints(room)

    return {
        "ok": True,
        "left": left,
        "right": right
    }


# =====================================
# سحب حجر
# =====================================

@app.post("/api/draw")
async def api_draw(request: Request):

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

    if index != room["turn"] or room["round_over"]:
        return error("ليس دورك")

    draw_or_pass(room, index)

    return {"ok": True}


# =====================================
# حالة اللعبة
# =====================================

@app.get("/api/state")
def state(request: Request, room: str):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    code = room.upper()

    game = rooms.get(code)

    if not game:
        return error("الغرفة غير موجودة أو انتهت صلاحيتها", 404)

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
        return error("لم تنضم إلى هذه الغرفة بعد", 403)

    left, right = get_endpoints(game)

    current_hand = game["players"][my_index]["hand"]

    legal_moves = []

    for index, tile in enumerate(current_hand):

        legal_moves.append({

            "index": index,

            "tile": list(tile),

            "sides": get_valid_sides(
                game,
                tile
            )
        })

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
                "me": i == my_index
            }

            for i, player in enumerate(game["players"])
        ],

        "hand": [
            list(tile)
            for tile in current_hand
        ],

        "board": game["board"],

        "board_layout": game["board_layout"],

        "legal_moves": legal_moves,

        "board_width": BOARD_WIDTH,

        "board_height": BOARD_HEIGHT,

        "center": {
            "x": CENTER_X,
            "y": CENTER_Y
        },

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

        "left": left,

        "right": right,

        "share": invite_link(code)
    }


# =====================================
# استقبال رسائل Telegram
# =====================================

@app.post("/webhook")
async def webhook(request: Request):

    data = await get_body(request)

    message = data.get("message") or {}

    chat = (
        message.get("chat") or {}
    ).get("id")

    text = message.get("text") or ""

    if not chat or not text.startswith("/start"):
        return {"ok": True}

    parts = text.split(maxsplit=1)

    code = ""

    if len(parts) > 1:
        code = parts[1].strip().upper()

    if code and code not in rooms:
        code = ""

    if code:

        message_text = (
            "🎉 تمت دعوتك إلى غرفة دومينو!\n"
            "اضغط الزر أدناه لفتح اللعبة والانضمام تلقائياً."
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

    except Exception as e:

        print(
            "Telegram sendMessage error:",
            e
        )

    return {"ok": True}


# =====================================
# إعداد Webhook
# =====================================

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

        except Exception as e:

            print(
                "Webhook setup error:",
                e
            )
