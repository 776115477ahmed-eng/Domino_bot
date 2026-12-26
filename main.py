import os
import random
import string
import threading
import time
from flask import Flask, request, jsonify, send_from_directory
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]
BOT_USERNAME = "Domin_osbot"
GAME_URL = "https://dominobot-production.up.railway.app/game"
rooms = {}
web = Flask(__name__)

@web.route("/")
def home():
    return "Domino bot is running"

@web.route("/game")
def game():
    return send_from_directory("static", "game.html")

def new_code():
    while True:
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        if code not in rooms:
            return code

def add_player(room, user_id, name):
    if user_id not in room["players"] and len(room["players"]) < 4 and not room["started"]:
        room["players"].append(user_id)
        room["names"][user_id] = name or "لاعب"

def next_turn(room):
    room["turn"] = (room["turn"] + 1) % len(room["players"])
    room["turn_started"] = time.time()

def start_game(room):
    tiles = [(i, j) for i in range(7) for j in range(i, 7)]
    random.shuffle(tiles)
    count = 9 if len(room["players"]) == 3 else 7
    room["hands"] = {pid: [tiles.pop() for _ in range(count)] for pid in room["players"]}
    room["leftover_white"] = len(room["players"]) == 3
    room["boneyard"] = [] if len(room["players"]) == 3 else tiles
    room["board"] = []
    room["left"] = None
    room["right"] = None
    room["turn"] = 0
    room["winner"] = None
    room["started"] = True
    room["turn_started"] = time.time()

def check_timeout(room):
    if not room["started"] or room["winner"]:
        return
    if time.time() - room["turn_started"] <= 10:
        return
    current = room["players"][room["turn"]]
    if len(room["players"]) == 2 and room["boneyard"]:
        room["hands"][current].append(room["boneyard"].pop())
    next_turn(room)

@web.route("/api/create", methods=["POST"])
def create():
    data = request.json
    user = int(data["user"])
    code = new_code()
    rooms[code] = {
        "players": [], "names": {}, "host": user, "started": False,
        "hands": {}, "board": [], "left": None, "right": None,
        "turn": 0, "winner": None, "boneyard": [],
        "leftover_white": False, "turn_started": time.time()
    }
    add_player(rooms[code], user, data.get("name"))
    return jsonify(room=code)

@web.route("/api/join", methods=["POST"])
def join_api():
    data = request.json
    room = rooms.get(data["room"].upper())
    if not room:
        return jsonify(error="الغرفة غير موجودة")
    add_player(room, int(data["user"]), data.get("name"))
    return jsonify(ok=True)

@web.route("/api/start", methods=["POST"])
def start_api():
    data = request.json
    room = rooms.get(data["room"].upper())
    if not room or room["host"] != int(data["user"]):
        return jsonify(error="صاحب الغرفة بس يقدر يبدأ")
    if len(room["players"]) < 2:
        return jsonify(error="لازم ينضم لاعب واحد على الأقل")
    if not room["started"]:
        start_game(room)
    return jsonify(ok=True)

@web.route("/api/state")
def state():
    code = request.args.get("room", "").upper()
    user = int(request.args.get("user", 0))
    room = rooms.get(code)
    if not room:
        return jsonify(error="الغرفة غير موجودة، افتح اللعبة من زر Play وسو غرفة جديدة")
    if user not in room["players"]:
        return jsonify(error="أنت مو داخل هذي الغرفة")
    check_timeout(room)
    players = [{"id": pid, "name": room["names"].get(pid, "لاعب")} for pid in room["players"]]
    result = {
        "room": code, "players": players, "host": room["host"],
        "is_host": room["host"] == user, "started": room["started"],
        "share_url": f"https://t.me/{BOT_USERNAME}?start=join_{code}"
    }
    if not room["started"]:
        return jsonify(result)
    hand = room["hands"][user]
    my_turn = room["players"][room["turn"]] == user and not room["winner"]
    playable = list(range(len(hand))) if not room["board"] else [
        i for i, t in enumerate(hand) if room["left"] in t or room["right"] in t
    ]
    if room["winner"]:
        message = "أنت الفائز 🏆" if room["winner"] == user else f"فاز {room['names'].get(room['winner'], 'لاعب')}"
    elif my_turn:
        message = "دورك"
    else:
        message = f"دور {room['names'].get(room['players'][room['turn']], 'لاعب')}"
    result.update(
        hand=hand, board=room["board"], left=room["left"], right=room["right"],
        my_turn=my_turn, playable=playable if my_turn else [],
        winner=room["winner"], message=message,
        counts={str(pid): len(room["hands"][pid]) for pid in room["players"]},
        boneyard=len(room["boneyard"]),
        leftover_white=room["leftover_white"],
        seconds_left=max(0, 10 - int(time.time() - room["turn_started"]))
    )
    return jsonify(result)

@web.route("/api/play", methods=["POST"])
def play():
    data = request.json
    room = rooms.get(data["room"].upper())
    user = int(data["user"])
    tile = tuple(data["tile"])
    if not room or not room["started"]:
        return jsonify(ok=False)
    check_timeout(room)
    if room["players"][room["turn"]] != user:
        return jsonify(ok=False)
    hand = room["hands"][user]
    if tile not in hand:
        tile = (tile[1], tile[0])
    if tile not in hand:
        return jsonify(ok=False)
    if not room["board"]:
        room["board"].append(tile)
        room["left"], room["right"] = tile
    elif data["side"] == "left" and room["left"] in tile:
        placed = tile if tile[1] == room["left"] else (tile[1], tile[0])
        room["board"].insert(0, placed)
        room["left"] = placed[0]
    elif data["side"] == "right" and room["right"] in tile:
        placed = tile if tile[0] == room["right"] else (tile[1], tile[0])
        room["board"].append(placed)
        room["right"] = placed[1]
    else:
        return jsonify(ok=False)
    hand.remove(tile)
    if not hand:
        room["winner"] = user
    else:
        next_turn(room)
    return jsonify(ok=True)

@web.route("/api/draw", methods=["POST"])
def draw():
    data = request.json
    room = rooms.get(data["room"].upper())
    user = int(data["user"])
    if not room or not room["started"]:
        return jsonify(ok=False)
    check_timeout(room)
    if room["players"][room["turn"]] != user:
        return jsonify(ok=False)
    if len(room["players"]) == 2 and room["boneyard"]:
        room["hands"][user].append(room["boneyard"].pop())
        room["turn_started"] = time.time()
    else:
        next_turn(room)
    return jsonify(ok=True)

def run_web():
    port = int(os.environ.get("PORT", 8080))
    web.run(host="0.0.0.0", port=port)

def play_button(code=None):
    url = GAME_URL + (f"?room={code}" if code else "")
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎲 العب", web_app=WebAppInfo(url=url))
    ]])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if context.args and context.args[0].startswith("join_"):
        code = context.args[0].replace("join_", "").upper()
        room = rooms.get(code)
        if not room:
            await update.message.reply_text("هذي الدعوة انتهت، خلي صاحبك يرسل دعوة جديدة ❌")
            return
        if room["started"]:
            await update.message.reply_text("اللعبة بدأت خلاص ❌")
            return
        if user.id not in room["players"] and len(room["players"]) >= 4:
            await update.message.reply_text("الغرفة مليانة، 4 لاعبين ❌")
            return
        add_player(room, user.id, user.first_name)
        await update.message.reply_text(
            f"صديقك دعاك تلعب دومينو 🎲\nاللاعبين المنضمين: {len(room['players'])}/4\nاضغط العب وانتظر صاحب الغرفة يبدأ",
            reply_markup=play_button(code)
        )
        return
    await update.message.reply_text(
        "أهلاً بك في بوت الدومينو 🎲\nاضغط العب، وبعدها أضف صديق من داخل اللعبة",
        reply_markup=play_button()
    )

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.run_polling()
