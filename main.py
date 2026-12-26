import os
import random
import string
import threading
from flask import Flask, request, jsonify, send_from_directory
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]
GAME_URL = "https://dominobot-production.up.railway.app/game"
rooms = {}

web = Flask(__name__)

@web.route("/")
def home():
    return "Domino bot is running"

@web.route("/game")
def game():
    return send_from_directory("static", "game.html")

def start_game(room):
    tiles = [(i, j) for i in range(7) for j in range(i, 7)]
    random.shuffle(tiles)
    room["hands"] = {pid: [tiles.pop() for _ in range(7)] for pid in room["players"]}
    room["boneyard"] = tiles
    room["board"] = []
    room["left"] = None
    room["right"] = None
    room["turn"] = 0
    room["winner"] = None
    room["started"] = True

@web.route("/api/state")
def state():
    code = request.args.get("room", "").upper()
    user = int(request.args.get("user", 0))
    room = rooms.get(code)
    if not room:
        return jsonify(error="الغرفة غير موجودة، ارجع للبوت وسو غرفة جديدة")
    if user not in room["players"]:
        return jsonify(error="أنت مو داخل هذي الغرفة")
    if not room.get("started"):
        return jsonify(error=f"انتظار اللاعبين: {len(room['players'])}/{room['max']}")
    hand = room["hands"][user]
    my_turn = room["players"][room["turn"]] == user and not room["winner"]
    if not room["board"]:
        playable = list(range(len(hand)))
    else:
        playable = [i for i, t in enumerate(hand) if room["left"] in t or room["right"] in t]
    if room["winner"]:
        message = "أنت الفائز 🏆" if room["winner"] == user else "انتهت اللعبة، فاز لاعب ثاني"
    elif my_turn:
        message = "دورك، اختر حجر أصفر"
    else:
        message = "انتظر دورك..."
    return jsonify(
        hand=hand, board=room["board"], left=room["left"], right=room["right"],
        my_turn=my_turn, playable=playable if my_turn else [],
        winner=room["winner"], message=message
    )

@web.route("/api/play", methods=["POST"])
def play():
    data = request.json
    room = rooms.get(data["room"].upper())
    user = int(data["user"])
    tile = tuple(data["tile"])
    if not room or room["players"][room["turn"]] != user:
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
        room["turn"] = (room["turn"] + 1) % len(room["players"])
    return jsonify(ok=True)

@web.route("/api/draw", methods=["POST"])
def draw():
    data = request.json
    room = rooms.get(data["room"].upper())
    user = int(data["user"])
    if not room or room["players"][room["turn"]] != user:
        return jsonify(ok=False)
    if room["boneyard"]:
        room["hands"][user].append(room["boneyard"].pop())
    else:
        room["turn"] = (room["turn"] + 1) % len(room["players"])
    return jsonify(ok=True)

def run_web():
    port = int(os.environ.get("PORT", 8080))
    web.run(host="0.0.0.0", port=port)

def play_button(code):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎲 العب الآن", web_app=WebAppInfo(url=f"{GAME_URL}?room={code}"))
    ]])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("🎲 إنشاء غرفة", callback_data="create")]]
    await update.message.reply_text("أهلاً بك في بوت الدومينو 🎲", reply_markup=InlineKeyboardMarkup(keyboard))

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "create":
        keyboard = [[
            InlineKeyboardButton("2 لاعبين", callback_data="max_2"),
            InlineKeyboardButton("3 لاعبين", callback_data="max_3"),
            InlineKeyboardButton("4 لاعبين", callback_data="max_4"),
        ]]
        await query.edit_message_text("كم عدد اللاعبين؟", reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data.startswith("max_"):
        max_players = int(query.data.split("_")[1])
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        rooms[code] = {"players": [query.from_user.id], "max": max_players, "started": False}
        await query.edit_message_text(
            f"غرفة {max_players} لاعبين ✅\nكود الغرفة: {code}\nاللاعبين: 1/{max_players}\n\n"
            f"خلي صديقك يكتب في البوت:\n/join {code}\n\nوبعد ما يكتمل العدد اضغط العب الآن",
            reply_markup=play_button(code)
        )

async def join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("اكتب كود الغرفة، مثال:\n/join A1B2")
        return
    code = context.args[0].upper()
    room = rooms.get(code)
    if not room:
        await update.message.reply_text("الكود غلط أو الغرفة انتهت ❌")
        return
    if update.effective_user.id not in room["players"]:
        if len(room["players"]) >= room["max"]:
            await update.message.reply_text("الغرفة مليانة ❌")
            return
        room["players"].append(update.effective_user.id)
    if len(room["players"]) == room["max"] and not room["started"]:
        start_game(room)
    await update.message.reply_text(
        f"دخلت الغرفة {code} ✅\nاللاعبين: {len(room['players'])}/{room['max']}",
        reply_markup=play_button(code)
    )

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("join", join))
    app.add_handler(CallbackQueryHandler(button))
    app.run_polling()
