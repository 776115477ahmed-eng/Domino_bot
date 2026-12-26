import os
import random
import string
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]
rooms = {}

web = Flask(__name__)

@web.route("/")
def home():
    return "Domino bot is running"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    web.run(host="0.0.0.0", port=port)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("🎲 إنشاء غرفة", callback_data="create")]]
    await update.message.reply_text(
        "أهلاً بك في بوت الدومينو 🎲",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "create":
        keyboard = [[
            InlineKeyboardButton("2 لاعبين", callback_data="max_2"),
            InlineKeyboardButton("3 لاعبين", callback_data="max_3"),
            InlineKeyboardButton("4 لاعبين", callback_data="max_4"),
        ]]
        await query.edit_message_text(
            "كم عدد اللاعبين في الغرفة؟",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif query.data.startswith("max_"):
        max_players = int(query.data.split("_")[1])
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        rooms[code] = {"players": [query.from_user.id], "max": max_players}
        await query.edit_message_text(
            f"تم إنشاء غرفة {max_players} لاعبين ✅\n\n"
            f"كود الغرفة: {code}\n"
            f"اللاعبين: 1/{max_players}\n\n"
            f"ارسل الكود لأصدقائك، وخليهم يكتبون في البوت:\n/join {code}"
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
    if update.effective_user.id in room["players"]:
        await update.message.reply_text("أنت داخل الغرفة أصلاً ✅")
        return
    if len(room["players"]) >= room["max"]:
        await update.message.reply_text("الغرفة مليانة ❌")
        return
    room["players"].append(update.effective_user.id)
    count = len(room["players"])
    if count == room["max"]:
        await update.message.reply_text(f"اكتملت الغرفة ✅\nاللاعبين: {count}/{room['max']}\nجاهزين نبدأ اللعب 🎲")
    else:
        await update.message.reply_text(f"دخلت الغرفة {code} ✅\nاللاعبين الآن: {count}/{room['max']}")

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("join", join))
    app.add_handler(CallbackQueryHandler(button))
    app.run_polling()
