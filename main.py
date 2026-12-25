import os
import threading
from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]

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
        "أهلاً بك في بوت الدومينو 🎲\nالبوت اشتغل بنجاح ✅",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

if __name__ == "__main__":
    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.run_polling()
