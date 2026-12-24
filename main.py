import json
import os
import re
import threading
from flask import Flask, redirect, render_template_string, request, session
import google.generativeai as genai
import telebot

# ================= সরাসরি সেট করা কনফিগ =================
# আপনার স্ক্রিনশট থেকে নেওয়া বটের টোকেন
DEFAULT_BOT_TOKEN = "9288527328:AAEPUD6cRVth3LA_tLq_et9cbktt9Tqdtc8"
ADMIN_PASSWORD = "admin"
# =======================================================

app = Flask(__name__)
app.secret_key = "secret_key_venom_bot_99"

# মেমোরি কনফিগ
CONFIG = {
    "bot_token": DEFAULT_BOT_TOKEN,
    "admin_id": "",  # ওয়েব প্যানেল থেকে আপনার টেলিগ্রাম আইডি দেবেন
    "gemini_keys": "",  # ওয়েব প্যানেল থেকে জেমিনি কি দেবেন
}

current_bot = None
is_running = False


# AI ইঞ্জিন
def call_gemini(prompt):
    raw_keys = CONFIG["gemini_keys"]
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
        except:
            continue
    return None


# টেলিগ্রাম বট ইঞ্জিন
def run_telegram_bot():
    global current_bot, is_running
    token = CONFIG["bot_token"].strip()

    if not token:
        is_running = False
        return

    try:
        current_bot = telebot.TeleBot(token)
        is_running = True
        print(">>> Bot successfully started polling! <<<")

        # ১. ইনবক্সে /start দিলে সাথে সাথে রিপ্লাই দেবে
        @current_bot.message_handler(commands=["start"])
        def send_welcome(msg):
            current_bot.reply_to(
                msg,
                "✅ আসসালামু আলাইকুম! VENOM TOPUP AI সফলভাবে চালু হয়েছে এবং সক্রিয় আছে!\n\n"
                "আমাকে আপনার গ্রুপে অ্যাডমিন হিসেবে যুক্ত করুন।",
            )

        # ২. সাধারণ সব মেসেজ হ্যান্ডলার (গ্রুপ ও ইনবক্স)
        @current_bot.message_handler(func=lambda msg: True)
        def handle_all_messages(msg):
            if not msg.text:
                return

            user_text = msg.text
            user = msg.from_user
            chat_type = msg.chat.type

            # ইনবক্সে কথা বললে AI উত্তর দেবে
            if chat_type == "private":
                res = call_gemini(
                    f'Reply politely in Bengali to: "{user_text}". Format JSON: {{"reply": "your text"}}'
                )
                if res:
                    try:
                        reply = json.loads(res).get("reply")
                        if reply:
                            current_bot.reply_to(msg, reply)
                            return
                    except:
                        pass
                current_bot.reply_to(
                    msg, f"আমি আপনার মেসেজ পেয়েছি: '{user_text}'"
                )
                return

            # --- গ্রুপ লজিক ---
            URL_REGEX = r"(https?://\S+|t\.me/\S+|www\.\S+)"
            # লিংক পেলে মুছে ফেলবে
            if re.search(URL_REGEX, user_text):
                try:
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass
                return

            # গ্রুপের AI ব্রেন
            brain_prompt = f"""
            You are an advanced AI moderator for Telegram group.
            Analyze message: "{user_text}"
            Decide intent:
            1. "REPORT": User facing problem, complaint, bug, scam, topup problem, payment delay, needing help/admin.
            2. "VIOLATION": Gali/slangs, link/sponsor, unauthorized diamond selling.
            3. "GENERAL": Casual friendly talk.
            Format JSON ONLY: {{"category": "REPORT" or "VIOLATION" or "GENERAL", "reply": "Bengali reply if GENERAL"}}
            """

            res = call_gemini(brain_prompt)
            if not res:
                return

            try:
                data = json.loads(res)
                cat = data.get("category")
                reply = data.get("reply")

                if cat == "REPORT":
                    try:
                        current_bot.delete_message(msg.chat.id, msg.message_id)
                    except:
                        pass

                    admin_id = CONFIG["admin_id"].strip()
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

                elif cat == "VIOLATION":
                    try:
                        current_bot.delete_message(msg.chat.id, msg.message_id)
                    except:
                        pass

                elif cat == "GENERAL" and reply:
                    current_bot.reply_to(msg, reply)
            except:
                pass

        current_bot.infinity_polling()

    except Exception as e:
        print("Bot start error:", e)
        is_running = False


def start_bot_thread():
    threading.Thread(target=run_telegram_bot, daemon=True).start()


# ================= ওয়েব অ্যাডমিন ড্যাশবোর্ড =================

HTML_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>Venom Bot Admin</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>body{background:#0f172a;color:#fff;} .card{background:#1e293b;border:1px solid #334155;border-radius:10px;}</style>
</head>
<body class="p-3 p-md-5">
    <div class="container" style="max-width: 600px;">
        <div class="card p-4 shadow">
            <h3 class="text-center text-info mb-3">🤖 Venom Bot Dashboard</h3>
            
            <div class="text-center mb-3">
                {% if is_running %}
                <span class="badge bg-success p-2">🟢 Bot Active & Running</span>
                {% else %}
                <span class="badge bg-danger p-2">🔴 Bot Offline</span>
                {% endif %}
            </div>

            <form method="POST" action="/save">
                <div class="mb-3">
                    <label class="form-label text-warning">1. Telegram Bot Token:</label>
                    <input type="text" name="bot_token" class="form-control bg-dark text-white" value="{{ config['bot_token'] }}" required>
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">2. Admin Telegram Chat ID:</label>
                    <input type="text" name="admin_id" class="form-control bg-dark text-white" value="{{ config['admin_id'] }}" placeholder="আপনার নিউমেরিক চ্যাট আইডি দিন">
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">3. Gemini API Keys (প্রতি লাইনে ১টি):</label>
                    <textarea name="gemini_keys" rows="4" class="form-control bg-dark text-white" placeholder="AIzaSy...">{{ config['gemini_keys'] }}</textarea>
                </div>
                <button type="submit" class="btn btn-info w-100 fw-bold">💾 Save Settings</button>
            </form>
        </div>
    </div>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(HTML_PAGE, config=CONFIG, is_running=is_running)


@app.route("/save", methods=["GET", "POST"])
def save():
    if request.method == "POST":
        CONFIG["bot_token"] = request.form.get("bot_token", "").strip()
        CONFIG["admin_id"] = request.form.get("admin_id", "").strip()
        CONFIG["gemini_keys"] = request.form.get("gemini_keys", "").strip()

        global current_bot
        if current_bot:
            try:
                current_bot.stop_polling()
            except:
                pass
        start_bot_thread()
    return redirect("/")


if __name__ == "__main__":
    start_bot_thread()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
