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


def error(message, status=400):
    return JSONResponse(
        {"detail": message},
        status_code=status
    )


# التحقق من بيانات Telegram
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
            return None, "انتهت صلاحية الجلسة، أغلق اللعبة وافتحها مجدداً"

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


# إنشاء رمز الغرفة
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


# رابط الدعوة الذي يفتح البوت داخل Telegram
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


# توزيع الأحجار
def deal(room, first=False, starter=0):

    number = len(room["players"])

    tiles = [
        [a, b]
        for a in range(7)
        for b in range(a, 7)
    ]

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
    room["passes"] = 0
    room["round_over"] = False
    room["results"] = []
    room["message"] = ""
    room["first_round"] = first
    room["turn"] = starter % number
    room["deadline"] = time.time() + 10

    if first:

        for index, player in enumerate(room["players"]):

            if [6, 6] in player["hand"]:
                room["turn"] = index
                break


# إنهاء الجولة
def end_round(room, winner_index, blocked=False):

    number = len(room["players"])

    winner = room["players"][winner_index]
    winning_team = winner["team"]

    if number == 4:

        points = sum(
            hand_points(player)
            for player in room["players"]
            if player["team"] != winning_team
        )

        room["team_scores"][winning_team] += points

        for player in room["players"]:

            player["score"] = room["team_scores"][player["team"]]

        winners = [
            i for i, player in enumerate(room["players"])
            if player["team"] == winning_team
        ]

        if room["team_scores"][winning_team] >= 100:

            room["match_winner"] = (
                "الفريق الأول" if winning_team == 0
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
                list(tile) for tile in player["hand"]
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


def advance(room):

    room["turn"] = (
        room["turn"] + 1
    ) % len(room["players"])

    room["deadline"] = time.time() + 10


# وضع الحجر
def play_tile(room, index, tile, side):

    player = room["players"][index]

    if tile not in player["hand"]:
        return "الحجر ليس في يدك"

    if not room["board"]:

        if room["first_round"] and tile != [6, 6]:
            return "الجولة الأولى تبدأ بحجر 6-6"

        player["hand"].remove(tile)
        room["board"] = [tile[:]]

    elif side == "L":

        end = room["board"][0][0]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيسر"

        player["hand"].remove(tile)

        other = (
            tile[1] if tile[0] == end else tile[0]
        )

        room["board"].insert(
            0,
            [other, end]
        )

    elif side == "R":

        end = room["board"][-1][1]

        if end not in tile:
            return "الحجر لا يناسب الطرف الأيمن"

        player["hand"].remove(tile)

        other = (
            tile[1] if tile[0] == end else tile[0]
        )

        room["board"].append(
            [end, other]
        )

    else:

        return "طرف اللعب غير صالح"

    room["passes"] = 0

    if not player["hand"]:

        end_round(room, index)

    else:

        advance(room)

    return None


# السحب أو تمرير الدور
def draw_or_pass(room, index):

    if room["boneyard"]:

        tile = room["boneyard"].pop()

        room["players"][index]["hand"].append(tile)

        room["deadline"] = time.time() + 10

    else:

        room["passes"] += 1

        if room["passes"] >= len(room["players"]):

            if len(room["players"]) == 4:

                team_points = [
                    sum(
                        hand_points(p)
                        for p in room["players"]
                        if p["team"] == team
                    )
                    for team in (0, 1)
                ]

                winning_team = (
                    0 if team_points[0] <= team_points[1]
                    else 1
                )

                winner_index = next(
                    i for i, p in enumerate(room["players"])
                    if p["team"] == winning_team
                )

            else:

                winner_index = min(
                    range(len(room["players"])),
                    key=lambda i: hand_points(room["players"][i])
                )

            end_round(
                room,
                winner_index,
                blocked=True
            )

        else:

            advance(room)


# فحص انتهاء الوقت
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


# الصفحة الرئيسية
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


# إنشاء غرفة
@app.post("/api/create")
async def create(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    code = new_code()

    rooms[code] = {

        "host": user["id"],
        "players": [new_player(user)],
        "started": False,
        "board": [],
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


# الانضمام إلى غرفة
@app.post("/api/join")
async def join(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper().strip()

    room = rooms.get(code)

    if not room:
        return error("الغرفة غير موجودة أو انتهت صلاحيتها", 404)

    if any(p["id"] == user["id"] for p in room["players"]):
        return {"ok": True}

    if room["started"]:
        return error("اللعبة بدأت بالفعل")

    if len(room["players"]) >= 4:
        return error("الغرفة ممتلئة")

    room["players"].append(new_player(user))

    return {"ok": True}


# بدء اللعبة
@app.post("/api/start")
async def start(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper()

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


# الجولة التالية
@app.post("/api/next")
async def next_round(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper()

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


# إعادة اللعبة
@app.post("/api/restart")
async def restart(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper()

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


# لعب حجر
@app.post("/api/play")
async def api_play(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper()

    room = rooms.get(code)

    if not room:
        return error("الغرفة غير موجودة", 404)

    check_timeout(room)

    index = next(
        (
            i for i, p in enumerate(room["players"])
            if p["id"] == user["id"]
        ),
        -1
    )

    if index < 0:
        return error("لست لاعباً في هذه الغرفة", 403)

    if index != room["turn"] or room["round_over"]:
        return error("ليس دورك")

    try:

        tile = [
            int(data["tile"][0]),
            int(data["tile"][1])
        ]

    except Exception:

        return error("الحجر غير صالح")

    if len(tile) != 2 or any(x < 0 or x > 6 for x in tile):
        return error("الحجر غير صالح")

    message = play_tile(
        room,
        index,
        tile,
        data.get("side", "R")
    )

    if message:
        return error(message)

    return {"ok": True}


# سحب حجر
@app.post("/api/draw")
async def api_draw(request: Request):

    user, auth_error = authenticate(request)

    if auth_error:
        return auth_error

    data = await get_body(request)

    code = str(data.get("room", "")).upper()

    room = rooms.get(code)

    if not room:
        return error("الغرفة غير موجودة", 404)

    check_timeout(room)

    index = next(
        (
            i for i, p in enumerate(room["players"])
            if p["id"] == user["id"]
        ),
        -1
    )

    if index < 0:
        return error("لست لاعباً في هذه الغرفة", 403)

    if index != room["turn"] or room["round_over"]:
        return error("ليس دورك")

    draw_or_pass(room, index)

    return {"ok": True}


# حالة اللعبة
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
            i for i, p in enumerate(game["players"])
            if p["id"] == user["id"]
        ),
        -1
    )

    if my_index < 0:
        return error("لم تنضم إلى هذه الغرفة بعد", 403)

    left = (
        game["board"][0][0]
        if game["board"] else None
    )

    right = (
        game["board"][-1][1]
        if game["board"] else None
    )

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
            for tile in game["players"][my_index]["hand"]
        ],

        "board": game["board"],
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


# استقبال رسائل Telegram
@app.post("/webhook")
async def webhook(request: Request):

    data = await get_body(request)

    message = data.get("message") or {}

    chat = (message.get("chat") or {}).get("id")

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

        print("Telegram sendMessage error:", e)

    return {"ok": True}


# إعداد Webhook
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

            print("Webhook:", response.read().decode())

        except Exception as e:

            print("Webhook setup error:", e)
