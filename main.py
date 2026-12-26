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
        "أهلاً بك في بوت الدومينو 🎲\nاضغط إنشاء غرفة وارسل الكود لأصدقائك",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "create":
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        rooms[code] = [query.from_user.id]
        await query.edit_message_text(
            f"تم إنشاء الغرفة ✅\n\nكود الغرفة: {code}\nاللاعبين: 1/4\n\nارسل الكود لأصدقائك، وخليهم يكتبون في البوت:\n/join {code}"
        )

async def join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("اكتب كود الغرفة، مثال:\n/join A1B2")
        return
    code = context.args[0].upper()
    if code not in rooms:
        await update.message.reply_text("الكود غلط أو الغرفة انتهت ❌")
        return
    if update.effective_user.id not in rooms[code]:
        rooms[code].append(update.effective_user.id)
    await update.message.reply_text(f"دخلت الغرفة {code} ✅\nاللاعبين الآن: {len(rooms[code])}/4")

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("join", join))
    app.add_handler(CallbackQueryHandler(button))
    app.run_polling()
