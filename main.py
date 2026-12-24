import json
import os
import re
import sqlite3
import threading
from flask import Flask, redirect, render_template_string, request, session
import google.generativeai as genai
import telebot

ADMIN_PASSWORD = "admin"

app = Flask(__name__)
app.secret_key = "super_secret_bot_key_12345"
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
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT value FROM config WHERE key=?", (key,))
        row = c.fetchone()
        conn.close()
        return row[0] if row else default
    except:
        return default


def set_config(key, value):
    try:
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
            (key, value),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        print("DB Error:", e)


current_bot = None
is_running = False


def call_gemini(prompt):
    raw_keys = get_config("gemini_keys", "")
    keys = [k.strip() for k in raw_keys.split("\n") if k.strip()]
    if not keys:
        return None

    for key in keys:
        try:
            genai.configure(api_key=key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            response = model.generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"},
            )
            return response.text
        except Exception:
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

        # ১. বটের ইনবক্সে /start দিলে উত্তর দেবে
        @current_bot.message_handler(commands=["start"])
        def handle_start(msg):
            current_bot.reply_to(
                msg,
                "✅ আসসালামু আলাইকুম! আমি সম্পূর্ণ সক্রিয় আছি। আমাকে গ্রুপে অ্যাডমিন হিসেবে যুক্ত করুন।",
            )

        # ২. গ্রুপ এবং ইনবক্সের মেসেজ হ্যান্ডলার
        @current_bot.message_handler(func=lambda msg: True)
        def handle_all_messages(msg):
            if not msg.text:
                return

            user_text = msg.text
            user = msg.from_user
            chat_type = msg.chat.type

            # ইনবক্সে টেস্ট মেসেজ দিলে AI সাধারণ উত্তর দেবে
            if chat_type == "private":
                prompt = f"""
                User said: "{user_text}". 
                Reply politely and smartly in Bengali as an AI assistant.
                Format JSON: {{"reply": "your text"}}
                """
                res = call_gemini(prompt)
                if res:
                    try:
                        reply = json.loads(res).get("reply")
                        if reply:
                            current_bot.reply_to(msg, reply)
                    except:
                        current_bot.reply_to(
                            msg, "বট সচল আছে! (AI কানেক্টেড)"
                        )
                else:
                    current_bot.reply_to(
                        msg,
                        "বট সচল আছে! তবে কোনো Gemini API Key পাওয়া যায়নি। ওয়েব প্যানেল থেকে Key যোগ করুন।",
                    )
                return

            # --- নিচের অংশ শুধু গ্রুপের জন্য ---
            admin_id = get_config("admin_id")

            # সরাসরি লিংক পেলে ডিলিট
            if re.search(URL_REGEX, user_text):
                try:
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass
                return

            # গ্রুপের জন্য AI ব্রেন
            brain_prompt = f"""
            You are an advanced AI moderator for a Telegram group.
            Analyze this message: "{user_text}"
            Decide intent:
            1. "REPORT": User is facing an issue, complaint, bug, scam, topup problem, payment delay, help/moderator needed.
            2. "VIOLATION": Abusive slangs/gali (Bengali/English), sponsor/links, illegal buying/selling, diamond topup promotions.
            3. "GENERAL": Normal group chit-chat, friendly conversation.

            Output ONLY valid JSON:
            {{"category": "REPORT" or "VIOLATION" or "GENERAL", "reply": "Bengali reply if GENERAL, otherwise empty"}}
            """

            res = call_gemini(brain_prompt)
            if not res:
                return

            try:
                data = json.loads(res)
                category = data.get("category")
                reply = data.get("reply")

                if category == "REPORT":
                    try:
                        current_bot.delete_message(msg.chat.id, msg.message_id)
                    except:
                        pass

                    if admin_id:
                        admin_alert = (
                            f"🚨 **নতুন সমস্যা সনাক্ত হয়েছে!**\n\n"
                            f"👤 ইউজার: {user.first_name} (@{user.username})\n"
                            f"🆔 আইডি: `{user.id}`\n"
                            f"💬 মেসেজ: {user_text}"
                        )
                        try:
                            current_bot.send_message(
                                int(admin_id), admin_alert, parse_mode="Markdown"
                            )
                        except:
                            pass

                    current_bot.send_message(
                        msg.chat.id,
                        f"ধন্যবাদ {user.first_name}, আপনার সমস্যাটি সনাক্ত করা হয়েছে এবং পর্যালোচনায় (Under Review) আছে।",
                    )

                elif category == "VIOLATION":
                    try:
                        current_bot.delete_message(msg.chat.id, msg.message_id)
                    except:
                        pass

                elif category == "GENERAL" and reply:
                    current_bot.reply_to(msg, reply)

            except:
                pass

        current_bot.infinity_polling()

    except Exception as e:
        print("Bot polling error:", e)
        is_running = False


def start_bot_thread():
    threading.Thread(target=run_telegram_bot, daemon=True).start()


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
            {% if msg %}<div class="alert alert-success">{{ msg }}</div>{% endif %}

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
                    <input type="text" name="bot_token" class="form-control" value="{{ bot_token }}" required>
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">2. Admin Telegram Chat ID:</label>
                    <input type="text" name="admin_id" class="form-control" value="{{ admin_id }}" required>
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">3. Gemini API Keys (আনলিমিটেড):</label>
                    <textarea name="gemini_keys" rows="4" class="form-control" placeholder="প্রতি লাইনে ১টি করে দিন...">{{ gemini_keys }}</textarea>
                </div>
                <button type="submit" class="btn btn-info w-100 fw-bold py-2">💾 Save & Restart Bot</button>
            </form>
            <div class="text-center mt-3"><a href="/logout" class="text-danger small text-decoration-none">Log out</a></div>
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


@app.route("/save", methods=["GET", "POST"])
def save():
    if request.method == "GET":
        return redirect("/")
    if not session.get("logged_in"):
        return redirect("/")

    set_config("bot_token", request.form.get("bot_token", "").strip())
    set_config("admin_id", request.form.get("admin_id", "").strip())
    set_config("gemini_keys", request.form.get("gemini_keys", "").strip())

    global current_bot
    if current_bot:
        try:
            current_bot.stop_polling()
        except:
            pass

    start_bot_thread()
    return redirect("/?msg=সেটিংস সফলভাবে সেভ হয়েছে এবং বট চালু হয়েছে!")


if __name__ == "__main__":
    start_bot_thread()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
