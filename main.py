import json
import os
import re
import sqlite3
import threading
import time
from flask import Flask, redirect, render_template_string, request, session
import google.generativeai as genai
import telebot

# ওয়েব প্যানেলের ডিফল্ট পাসওয়ার্ড (আপনি চাইলে পরিবর্তন করতে পারেন)
ADMIN_PASSWORD = "admin"

app = Flask(__name__)
app.secret_key = "super_secret_bot_key_change_me"

# --- ডাটাবেজ তৈরি ---
DB_FILE = "settings.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute(
        """CREATE TABLE IF NOT EXISTS config (
            key TEXT PRIMARY KEY,
            value TEXT
        )"""
    )
    conn.commit()
    conn.close()


init_db()


def get_config(key, default=""):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT value FROM config WHERE key=?", (key,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else default


def set_config(key, value):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute(
        "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (key, value)
    )
    conn.commit()
    conn.close()


# --- বটের মূল "Brain" এবং AI ইঞ্জিন ---
current_bot = None
bot_thread = None
is_running = False


def call_gemini(prompt):
    raw_keys = get_config("gemini_keys", "")
    keys = [k.strip() for k in raw_keys.split("\n") if k.strip()]
    if not keys:
        return None

    # আনলিমিটেড API রোটেশন লজিক (একটি ফুরিয়ে গেলে স্বয়ংক্রিয়ভাবে পরেরটি ট্রাই করবে)
    for key in keys:
        try:
            genai.configure(api_key=key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            response = model.generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"},
            )
            return response.text
        except Exception as e:
            print(f"Key failed, switching to next. Error: {e}")
            continue
    return None


def run_telegram_bot():
    global current_bot, is_running
    token = get_config("bot_token")
    if not token:
        is_running = False
        return

    try:
        current_bot = telebot.TeleBot(token)
        is_running = True

        URL_REGEX = r"(https?://\S+|t\.me/\S+|www\.\S+)"

        @current_bot.message_handler(func=lambda msg: True)
        def handle_all_messages(msg):
            if msg.chat.type not in ["group", "supergroup"] or not msg.text:
                return

            user_text = msg.text
            user = msg.from_user
            admin_id = get_config("admin_id")

            # ১. সরাসরি লিংক ফিল্টার (সাথে সাথে ডিলিট)
            if re.search(URL_REGEX, user_text):
                try:
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass
                return

            # ২. বটের বিল্ট-ইন ব্রেন (AI Intent Detection)
            brain_prompt = f"""
            You are an advanced AI moderator for a Telegram group.
            Analyze this message: "{user_text}"

            Decide the intent:
            1. "REPORT": User is facing an issue, complaint, bug, scam, topup problem, payment delay, or asking for help/moderator (even without tagging admin).
            2. "VIOLATION": Abusive slangs/gali (Bengali/English), sponsor/links, illegal buying/selling, diamond topup promotions.
            3. "GENERAL": Normal group chit-chat, questions, friendly conversation.

            Output ONLY valid JSON:
            {{
                "category": "REPORT" or "VIOLATION" or "GENERAL",
                "reply": "If GENERAL, write a smart, friendly, short Bengali response. If REPORT or VIOLATION, leave empty."
            }}
            """

            res = call_gemini(brain_prompt)
            if not res:
                return

            try:
                data = json.loads(res)
                category = data.get("category")
                reply = data.get("reply")

                # রিপোর্ট বা সমস্যা হলে
                if category == "REPORT":
                    current_bot.delete_message(msg.chat.id, msg.message_id)

                    if admin_id:
                        admin_alert = (
                            f"🚨 **স্বয়ংক্রিয় সমস্যা/রিপোর্ট সনাক্ত হয়েছে!**\n\n"
                            f"👤 ইউজার: {user.first_name} (@{user.username})\n"
                            f"🆔 আইডি: `{user.id}`\n"
                            f"💬 মেসেজ: {user_text}"
                        )
                        current_bot.send_message(
                            int(admin_id), admin_alert, parse_mode="Markdown"
                        )

                    current_bot.send_message(
                        msg.chat.id,
                        f"ধন্যবাদ {user.first_name}, আপনার সমস্যাটি সনাক্ত করা হয়েছে এবং অ্যাডমিনের কাছে পাঠানো হয়েছে। এটি পর্যালোচনায় (Under Review) আছে।",
                    )

                # গালি, স্প্যাম বা বেচাকেনা হলে
                elif category == "VIOLATION":
                    current_bot.delete_message(msg.chat.id, msg.message_id)

                # সাধারণ কথা হলে AI উত্তর দেবে
                elif category == "GENERAL" and reply:
                    current_bot.reply_to(msg, reply)

            except Exception as err:
                print("Brain error:", err)

        current_bot.infinity_polling()

    except Exception as e:
        print("Bot start error:", e)
        is_running = False


def start_bot_thread():
    global bot_thread
    bot_thread = threading.Thread(target=run_telegram_bot, daemon=True)
    bot_thread.start()


# ================= ওয়েব অ্যাডমিন প্যানেল UI =================

HTML_DASHBOARD = """
<!DOCTYPE html>
<html>
<head>
    <title>Bot Web Control Panel</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background: #0f172a; color: #fff; font-family: sans-serif; }
        .card { background: #1e293b; border-radius: 12px; border: 1px solid #334155; }
        .form-control { background: #0f172a; border: 1px solid #475569; color: #fff; }
        .form-control:focus { background: #0f172a; color: #fff; border-color: #38bdf8; box-shadow: none; }
    </style>
</head>
<body class="p-3 p-md-5">
    <div class="container" style="max-width: 650px;">
        <div class="card p-4 shadow-lg">
            <h3 class="text-center text-info mb-3">🤖 Bot Web Admin Panel</h3>
            <p class="text-center text-secondary small mb-4">সব ব্রেন ভেতরে সেট করা আছে। শুধু নিচের তথ্যগুলো দিন।</p>
            
            {% if msg %}
            <div class="alert alert-success">{{ msg }}</div>
            {% endif %}

            <div class="mb-3 text-center">
                {% if is_running %}
                <span class="badge bg-success p-2">🟢 Bot Active & Running</span>
                {% else %}
                <span class="badge bg-danger p-2">🔴 Bot Stopped (Need Token)</span>
                {% endif %}
            </div>

            <form method="POST" action="/save">
                <div class="mb-3">
                    <label class="form-label text-warning">1. Telegram Bot Token:</label>
                    <input type="text" name="bot_token" class="form-control" value="{{ bot_token }}" placeholder="123456789:ABCdefGhI..." required>
                </div>

                <div class="mb-3">
                    <label class="form-label text-warning">2. Admin Telegram Chat ID:</label>
                    <input type="text" name="admin_id" class="form-control" value="{{ admin_id }}" placeholder="আপনার নিউমেরিক আইডি (যেমন: 987654321)" required>
                </div>

                <div class="mb-3">
                    <label class="form-label text-warning">3. Gemini API Keys (আনলিমিটেড):</label>
                    <textarea name="gemini_keys" rows="5" class="form-control" placeholder="প্রতি লাইনে ১টি করে যত খুশি Gemini API Key দিন...">{{ gemini_keys }}</textarea>
                    <small class="text-secondary">প্রতি লাইনে ১টি করে কি (Key) দিন। একটির লিমিট শেষ হলে বট স্বয়ংক্রিয়ভাবে পরেরটাতে সুইচ করবে।</small>
                </div>

                <button type="submit" class="btn btn-info w-100 fw-bold py-2">💾 Save & Restart Bot</button>
            </form>
            <div class="text-center mt-3">
                <a href="/logout" class="text-danger small text-decoration-none">Log out</a>
            </div>
        </div>
    </div>
</body>
</html>
"""

HTML_LOGIN = """
<!DOCTYPE html>
<html>
<head>
    <title>Login - Bot Admin</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>body { background: #0f172a; color: #fff; display: flex; align-items: center; justify-content: center; height: 100vh; }</style>
</head>
<body>
    <div class="card p-4 shadow" style="width: 320px; background: #1e293b; border: 1px solid #334155;">
        <h4 class="text-center text-info mb-3">Admin Login</h4>
        {% if error %}<div class="alert alert-danger p-2 small">{{ error }}</div>{% endif %}
        <form method="POST" action="/login">
            <div class="mb-3">
                <label class="small text-secondary">Password:</label>
                <input type="password" name="password" class="form-control bg-dark text-white" placeholder="admin" required>
            </div>
            <button class="btn btn-info w-100">Login</button>
        </form>
    </div>
</body>
</html>
"""


@app.route("/")
def index():
    if not session.get("logged_in"):
        return render_template_string(HTML_LOGIN)
    return render_template_string(
        HTML_DASHBOARD,
        bot_token=get_config("bot_token"),
        admin_id=get_config("admin_id"),
        gemini_keys=get_config("gemini_keys"),
        is_running=is_running,
        msg=request.args.get("msg"),
    )


@app.route("/login", methods=["POST"])
def login():
    if request.form.get("password") == ADMIN_PASSWORD:
        session["logged_in"] = True
        return redirect("/")
    return render_template_string(HTML_LOGIN, error="ভুল পাসওয়ার্ড!")


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/save", methods=["POST"])
def save():
    if not session.get("logged_in"):
        return redirect("/")

    set_config("bot_token", request.form.get("bot_token", "").strip())
    set_config("admin_id", request.form.get("admin_id", "").strip())
    set_config("gemini_keys", request.form.get("gemini_keys", "").strip())

    # বট নতুন টোকেন দিয়ে রিস্টার্ট করা
    global current_bot
    if current_bot:
        try:
            current_bot.stop_polling()
        except:
            pass
    start_bot_thread()

    return redirect("/?msg=সেটিংস সফলভাবে সেভ হয়েছে এবং বট চালু হয়েছে!")


# সার্ভার চালু
if __name__ == "__main__":
    start_bot_thread()
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
