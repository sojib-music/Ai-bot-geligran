import json
import os
import re
import sqlite3
import threading
from flask import Flask, redirect, render_template_string, request
import google.generativeai as genai
import telebot

# আপনার বটের টোকেন ডিফল্ট দেওয়া আছে
DEFAULT_BOT_TOKEN = "9288527328:AAEPUD6cRVth3LA_tLq_et9cbktt9Tqdtc8"

app = Flask(__name__)
DB_FILE = "bot_storage.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute(
        """CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)"""
    )
    conn.commit()
    conn.close()


init_db()


def get_data(key, default=""):
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT value FROM config WHERE key=?", (key,))
        row = c.fetchone()
        conn.close()
        return row[0] if row else default
    except:
        return default


def set_data(key, value):
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
            (key, value),
        )
        conn.commit()
        conn.close()
    except:
        pass


current_bot = None
is_running = False

# ৩.১ ফ্ল্যাশ মডেল অগ্রাধিকার হিসেবে সেট করা
PREFERRED_MODELS = [
    "gemini-3.1-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-1.5-flash",
]


# Gemini 3.1 Flash AI ইঞ্জিন
def ask_gemini(prompt):
    raw_keys = get_data("gemini_keys", "")
    keys = [k.strip() for k in raw_keys.split("\n") if k.strip()]
    if not keys:
        return None

    for key in keys:
        try:
            genai.configure(api_key=key)
            for model_name in PREFERRED_MODELS:
                try:
                    model = genai.GenerativeModel(model_name)
                    response = model.generate_content(prompt)
                    if response and response.text:
                        return response.text
                except:
                    continue
        except:
            continue
    return None


def run_telegram_bot():
    global current_bot, is_running
    token = get_data("bot_token", DEFAULT_BOT_TOKEN).strip()
    if not token:
        is_running = False
        return

    try:
        current_bot = telebot.TeleBot(token)
        is_running = True

        # ১. নিজের আইডি জানার কমান্ড
        @current_bot.message_handler(commands=["id", "myid"])
        def get_my_id(msg):
            current_bot.reply_to(
                msg,
                f"👤 আপনার টেলিগ্রাম চ্যাট আইডি হলো:\n`{msg.from_user.id}`\n\n(এটি কপি করে ওয়েব প্যানেলে Admin ID বক্সে দিন)",
                parse_mode="Markdown",
            )

        # ২. Start কমান্ড
        @current_bot.message_handler(commands=["start"])
        def send_welcome(msg):
            current_bot.reply_to(
                msg,
                "👋 আসসালামু আলাইকুম! আমি VENOM TOPUP AI (Powered by Gemini 3.1 Flash)।\nআপনাকে কীভাবে সাহায্য করতে পারি?",
            )

        # ৩. সব মেসেজ হ্যান্ডলার
        @current_bot.message_handler(func=lambda msg: True)
        def handle_messages(msg):
            if not msg.text:
                return

            user_text = msg.text
            user = msg.from_user
            chat_type = msg.chat.type

            # ইনবক্সে স্বাভাবিক মানুষের মতো চ্যাট (Gemini 3.1 Flash দিয়ে)
            if chat_type == "private":
                ai_prompt = f"""
                You are a very friendly, natural, human-like customer support agent for "Venom Topup".
                Talk like a real, polite Bangladeshi person in natural, sweet Bengali. Do NOT sound like a robot.
                User: "{user_text}"
                Reply:
                """
                reply = ask_gemini(ai_prompt)
                if reply:
                    current_bot.reply_to(msg, reply.strip())
                else:
                    current_bot.reply_to(
                        msg,
                        "⚠️ আমার AI ব্রেন এখনো অফ আছে। দয়া করে ওয়েব প্যানেলে Gemini API Key বসান।",
                    )
                return

            # --- গ্রুপের মডারেশন লজিক ---
            URL_REGEX = r"(https?://\S+|t\.me/\S+|www\.\S+)"
            # গ্রুপে লিংক দিলে মুছে ফেলবে
            if re.search(URL_REGEX, user_text):
                try:
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass
                return

            # গ্রুপে সমস্যা / গালি / সাধারণ চ্যাট যাচাই
            brain_prompt = f"""
            You are an advanced AI moderator for Telegram group 'VENOM TOPUP'.
            User message: "{user_text}"

            Classify into:
            1. "REPORT": User is facing problem, delay, payment issue, scam complaint, asking admin/help.
            2. "VIOLATION": Gali/abusive words, unauthorized buy/sell, diamond topup promotions.
            3. "GENERAL": Normal group talk/questions.

            Respond ONLY in strict JSON:
            {{"category": "REPORT" or "VIOLATION" or "GENERAL", "reply": "If GENERAL, write a warm, friendly human Bengali reply. Else leave empty"}}
            """
            res = ask_gemini(brain_prompt)
            if not res:
                return

            try:
                clean_json = re.search(r"\{.*\}", res, re.DOTALL)
                if clean_json:
                    data = json.loads(clean_json.group())
                    cat = data.get("category")
                    ai_reply = data.get("reply")

                    # সমস্যা বা রিপোর্ট হলে
                    if cat == "REPORT":
                        try:
                            current_bot.delete_message(
                                msg.chat.id, msg.message_id
                            )
                        except:
                            pass

                        admin_id = get_data("admin_id", "")
                        if admin_id:
                            admin_alert = (
                                f"🚨 **গ্রুপে নতুন রিপোর্ট এসেছে!**\n\n"
                                f"👤 ইউজার: {user.first_name} (@{user.username})\n"
                                f"🆔 আইডি: `{user.id}`\n"
                                f"💬 সমস্যা: {user_text}"
                            )
                            try:
                                current_bot.send_message(
                                    int(admin_id),
                                    admin_alert,
                                    parse_mode="Markdown",
                                )
                            except:
                                pass

                        current_bot.send_message(
                            msg.chat.id,
                            f"ধন্যবাদ {user.first_name}, আপনার সমস্যাটি সনাক্ত করা হয়েছে এবং অ্যাডমিনের কাছে পাঠানো হয়েছে। এটি পর্যালোচনায় (Under Review) আছে।",
                        )

                    # ভায়োলেশন হলে ডিলিট
                    elif cat == "VIOLATION":
                        try:
                            current_bot.delete_message(
                                msg.chat.id, msg.message_id
                            )
                        except:
                            pass

                    # সাধারণ চ্যাট হলে মানুষের মতো উত্তর
                    elif cat == "GENERAL" and ai_reply:
                        current_bot.reply_to(msg, ai_reply)
            except:
                pass

        current_bot.infinity_polling()

    except Exception as e:
        print("Bot error:", e)
        is_running = False


def start_bot():
    threading.Thread(target=run_telegram_bot, daemon=True).start()


# ওয়েব ড্যাশবোর্ড
HTML_CODE = """
<!DOCTYPE html>
<html>
<head>
    <title>Venom Bot Settings</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>body{background:#0f172a;color:#fff;} .card{background:#1e293b;border:1px solid #334155;border-radius:12px;}</style>
</head>
<body class="p-3 p-md-5">
    <div class="container" style="max-width: 600px;">
        <div class="card p-4 shadow">
            <h3 class="text-center text-info mb-1">🤖 Venom Bot AI Dashboard</h3>
            <p class="text-center text-secondary small mb-3">Powered by Gemini 3.1 Flash</p>
            {% if is_running %}<div class="alert alert-success p-2 text-center">🟢 Bot Active & Running</div>{% endif %}

            <form method="POST" action="/save">
                <div class="mb-3">
                    <label class="form-label text-warning">1. Telegram Bot Token:</label>
                    <input type="text" name="bot_token" class="form-control bg-dark text-white" value="{{ bot_token }}">
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">2. Admin Chat ID:</label>
                    <input type="text" name="admin_id" class="form-control bg-dark text-white" value="{{ admin_id }}" placeholder="বটে /id লিখে আইডি পাবেন">
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">3. Gemini API Keys (মেইন ব্রেন):</label>
                    <textarea name="gemini_keys" rows="4" class="form-control bg-dark text-white" placeholder="aistudio.google.com থেকে কি এনে প্রতি লাইনে ১টি করে দিন...">{{ gemini_keys }}</textarea>
                </div>
                <button type="submit" class="btn btn-info w-100 fw-bold py-2">💾 Save & Connect Gemini 3.1 Flash</button>
            </form>
        </div>
    </div>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(
        HTML_CODE,
        bot_token=get_data("bot_token", DEFAULT_BOT_TOKEN),
        admin_id=get_data("admin_id", ""),
        gemini_keys=get_data("gemini_keys", ""),
        is_running=is_running,
    )


@app.route("/save", methods=["POST"])
def save():
    set_data("bot_token", request.form.get("bot_token", "").strip())
    set_data("admin_id", request.form.get("admin_id", "").strip())
    set_data("gemini_keys", request.form.get("gemini_keys", "").strip())

    global current_bot
    if current_bot:
        try:
            current_bot.stop_polling()
        except:
            pass
    start_bot()
    return redirect("/")


if __name__ == "__main__":
    start_bot()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
