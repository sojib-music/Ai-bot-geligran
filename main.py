import json
import os
import re
import sqlite3
import threading
import time
from flask import Flask, redirect, render_template_string, request
import google.generativeai as genai
import requests
import telebot
from telebot.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    ChatPermissions,
)

DEFAULT_BOT_TOKEN = "9288527328:AAEPUD6cRVth3LA_tLq_et9cbktt9Tqdtc8"

app = Flask(__name__)
DB_FILE = "bot_storage.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute(
        """CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)"""
    )
    c.execute(
        """CREATE TABLE IF NOT EXISTS qa_cache (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_query TEXT UNIQUE,
        ai_reply TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )"""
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


def find_cached_answer(query):
    try:
        clean_q = query.strip().lower()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT ai_reply FROM qa_cache WHERE user_query=?", (clean_q,))
        row = c.fetchone()
        conn.close()
        return row[0] if row else None
    except:
        return None


def save_answer_to_cache(query, reply):
    try:
        clean_q = query.strip().lower()
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO qa_cache (user_query, ai_reply) VALUES (?, ?)",
            (clean_q, reply),
        )
        conn.commit()
        conn.close()
    except:
        pass


def fetch_site_live_context():
    site_url = get_data("site_context_url", "").strip()
    if not site_url:
        return "ওয়েবসাইট লাইভ লিংক দেওয়া হয়নি।"
    try:
        res = requests.get(site_url, timeout=5)
        if res.status_code == 200:
            return res.text[:3000]
    except Exception as e:
        print("Site fetch error:", e)
    return "ওয়েবসাইট থেকে লাইভ ডাটা পাওয়া যায়নি।"


current_bot = None
is_running = False

PREFERRED_MODELS = [
    "gemini-3.1-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-1.5-flash",
]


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


# শুধুমাত্র অনুমোদিত অ্যাডমিন চ্যাট আইডি চেক
def is_strict_admin(user_id):
    admin_id = get_data("admin_id", "").strip()
    if admin_id and str(user_id) == str(admin_id):
        return True
    return False


def get_target_group(msg):
    if msg.chat.type in ["group", "supergroup"]:
        return msg.chat.id
    saved = get_data("group_id", "").strip()
    return int(saved) if saved else None


# অননুমোদিত ইউজার কোনো কমান্ড দিলে হ্যান্ডেল করা
def reject_unauthorized(msg):
    if msg.chat.type in ["group", "supergroup"]:
        try:
            current_bot.delete_message(msg.chat.id, msg.message_id)
        except:
            pass
    else:
        current_bot.reply_to(
            msg,
            "⚠️ দুঃখিত! আপনি এই বটের অ্যাডমিন নন। এই কমান্ড শুধু অনুমোদিত অ্যাডমিনের জন্য।",
        )


def run_telegram_bot():
    global current_bot, is_running
    token = get_data("bot_token", DEFAULT_BOT_TOKEN).strip()
    if not token:
        is_running = False
        return

    try:
        current_bot = telebot.TeleBot(token)
        is_running = True

        admin_id_val = get_data("admin_id", "").strip()

        # ১. সাধারণ মেম্বারদের জন্য কমান্ড (তারা অ্যাডমিন টুলস দেখতেই পাবে না)
        try:
            current_bot.set_my_commands(
                [
                    BotCommand("start", "বট শুরু করুন"),
                    BotCommand("id", "নিজের চ্যাট আইডি দেখুন"),
                ],
                scope=BotCommandScopeDefault(),
            )
        except Exception as e:
            print("Default command register error:", e)

        # ২. শুধুমাত্র আসল অ্যাডমিনের জন্য এক্সক্লুসিভ কমান্ড লিস্ট (স্ক্রিনে ভেসে উঠবে)
        if admin_id_val and admin_id_val.isdigit():
            try:
                current_bot.set_my_commands(
                    [
                        BotCommand(
                            "clean", "গ্রুপ চ্যাট ডিলিট করা (/clean 30)"
                        ),
                        BotCommand(
                            "remove", "মেম্বার রিমুভ / ব্যান (রিপ্লাই দিয়ে)"
                        ),
                        BotCommand("unban", "আনব্যান করা (/unban আইডি)"),
                        BotCommand("mute", "মিউট করা (/mute 10)"),
                        BotCommand("unmute", "মিউট খুলে দেওয়া"),
                        BotCommand("say", "গ্রুপে বার্তা পাঠানো (/say টেক্সট)"),
                        BotCommand("id", "আইডি দেখা"),
                    ],
                    scope=BotCommandScopeChat(chat_id=int(admin_id_val)),
                )
            except Exception as e:
                print("Admin command register error:", e)

        # ১. চ্যাট ডিলিট কমান্ড (/clean বা /purge)
        @current_bot.message_handler(commands=["clean", "purge"])
        def cmd_clean(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return

            target_chat = get_target_group(msg)
            if not target_chat:
                current_bot.reply_to(msg, "⚠️ কোনো গ্রুপ শনাক্ত করা যায়নি।")
                return

            parts = msg.text.split()
            count = (
                int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 20
            )
            count = min(count, 100)

            try:
                current_bot.delete_message(msg.chat.id, msg.message_id)
            except:
                pass

            deleted = 0
            base_id = msg.message_id
            for mid in range(base_id, base_id - count - 15, -1):
                try:
                    current_bot.delete_message(target_chat, mid)
                    deleted += 1
                    if deleted >= count:
                        break
                except:
                    continue

            notice = current_bot.send_message(
                target_chat, f"🧹 সফলভাবে {deleted}টি মেসেজ মুছে ফেলা হয়েছে।"
            )
            time.sleep(3)
            try:
                current_bot.delete_message(target_chat, notice.message_id)
            except:
                pass

        # ২. মেসেজ ডিলিট (/del রিপ্লাই দিয়ে)
        @current_bot.message_handler(commands=["del", "delete"])
        def cmd_del(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            if msg.reply_to_message:
                try:
                    current_bot.delete_message(
                        msg.chat.id, msg.reply_to_message.message_id
                    )
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass

        # ৩. মেম্বার রিমুভ / ব্যান (/remove বা /ban)
        @current_bot.message_handler(commands=["remove", "ban", "kick"])
        def cmd_ban(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            target_chat = get_target_group(msg)
            if not target_chat:
                return

            target_user_id = None
            target_name = "User"

            if msg.reply_to_message:
                target_user_id = msg.reply_to_message.from_user.id
                target_name = msg.reply_to_message.from_user.first_name
            else:
                parts = msg.text.split()
                if len(parts) > 1 and parts[1].isdigit():
                    target_user_id = int(parts[1])

            if target_user_id:
                try:
                    current_bot.ban_chat_member(target_chat, target_user_id)
                    current_bot.send_message(
                        target_chat,
                        f"🚫 {target_name} কে গ্রুপ থেকে রিমুভ/ব্যান করা হয়েছে।",
                    )
                except Exception as e:
                    current_bot.reply_to(msg, f"ব্যর্থ হয়েছে: {e}")
            else:
                current_bot.reply_to(
                    msg, "ব্যবহার: ইউজারের মেসেজে রিপ্লাই দিয়ে `/remove` লিখুন।"
                )

        # ৪. আনব্যান কমান্ড (/unban)
        @current_bot.message_handler(commands=["unban"])
        def cmd_unban(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            target_chat = get_target_group(msg)
            parts = msg.text.split()
            if len(parts) > 1 and parts[1].isdigit():
                uid = int(parts[1])
                try:
                    current_bot.unban_chat_member(
                        target_chat, uid, only_if_banned=True
                    )
                    current_bot.reply_to(
                        msg, f"✅ আইডি `{uid}` আনব্যান করা হয়েছে।"
                    )
                except Exception as e:
                    current_bot.reply_to(msg, f"ব্যর্থ: {e}")

        # ৫. মিউট কমান্ড (/mute 10)
        @current_bot.message_handler(commands=["mute"])
        def cmd_mute(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            target_chat = get_target_group(msg)
            if msg.reply_to_message:
                t_user = msg.reply_to_message.from_user
                parts = msg.text.split()
                mins = (
                    int(parts[1])
                    if len(parts) > 1 and parts[1].isdigit()
                    else 15
                )
                until = int(time.time()) + (mins * 60)
                try:
                    current_bot.restrict_chat_member(
                        target_chat,
                        t_user.id,
                        until_date=until,
                        permissions=ChatPermissions(can_send_messages=False),
                    )
                    current_bot.send_message(
                        target_chat,
                        f"🔇 {t_user.first_name} কে {mins} মিনিটের জন্য মিউট করা হয়েছে।",
                    )
                except Exception as e:
                    current_bot.reply_to(msg, f"ব্যর্থ: {e}")

        # ৬. আনমিউট কমান্ড (/unmute)
        @current_bot.message_handler(commands=["unmute"])
        def cmd_unmute(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            target_chat = get_target_group(msg)
            if msg.reply_to_message:
                t_user = msg.reply_to_message.from_user
                try:
                    current_bot.restrict_chat_member(
                        target_chat,
                        t_user.id,
                        permissions=ChatPermissions(
                            can_send_messages=True,
                            can_send_media_messages=True,
                            can_send_other_messages=True,
                            can_add_web_page_previews=True,
                        ),
                    )
                    current_bot.send_message(
                        target_chat,
                        f"🔊 {t_user.first_name} এর মিউট খুলে দেওয়া হয়েছে।",
                    )
                except Exception as e:
                    current_bot.reply_to(msg, f"ব্যর্থ: {e}")

        # ৭. বট দিয়ে বার্তা পাঠানো (/say টেক্সট)
        @current_bot.message_handler(commands=["say", "broadcast"])
        def cmd_say(msg):
            if not is_strict_admin(msg.from_user.id):
                reject_unauthorized(msg)
                return
            target_chat = get_target_group(msg)
            parts = msg.text.split(maxsplit=1)
            if len(parts) > 1 and target_chat:
                current_bot.send_message(target_chat, parts[1])

        # ৮. আইডি দেখা
        @current_bot.message_handler(commands=["id", "myid"])
        def get_my_id(msg):
            current_bot.reply_to(
                msg,
                f"👤 আপনার টেলিগ্রাম চ্যাট আইডি হলো:\n`{msg.from_user.id}`\n\n(এটি কপি করে ওয়েব প্যানেলে দিন)",
                parse_mode="Markdown",
            )

        # ৯. Start কমান্ড (মুসলিম স্টাইল)
        @current_bot.message_handler(commands=["start"])
        def send_welcome(msg):
            current_bot.reply_to(
                msg,
                "👋 আসসালামু আলাইকুম! আমি VENOM TOPUP AI।\nআপনাকে কীভাবে সাহায্য করতে পারি বলুন?",
            )

        # ১০. সাধারণ মেসেজ ও চ্যাট হ্যান্ডলার
        @current_bot.message_handler(func=lambda msg: True)
        def handle_messages(msg):
            if not msg.text:
                return

            user_text = msg.text
            user = msg.from_user
            chat_type = msg.chat.type

            if chat_type in ["group", "supergroup"]:
                set_data("group_id", str(msg.chat.id))

            # ইনবক্স চ্যাট
            if chat_type == "private":
                # অ্যাডমিন ইনবক্সে ডিলিট করতে বললে শুধুমাত্র অ্যাডমিনের জন্য এক্সিকিউট হবে
                if is_strict_admin(user.id):
                    t_lower = user_text.lower()
                    if (
                        "delete" in t_lower
                        or "ডিলিট" in t_lower
                        or "clean" in t_lower
                    ):
                        target_chat = get_target_group(msg)
                        if target_chat:
                            count = 30
                            deleted = 0
                            for mid in range(
                                msg.message_id, msg.message_id - 100, -1
                            ):
                                try:
                                    current_bot.delete_message(target_chat, mid)
                                    deleted += 1
                                    if deleted >= count:
                                        break
                                except:
                                    continue
                            current_bot.reply_to(
                                msg,
                                f"✅ গ্রুপ থেকে শেষ {deleted}টি মেসেজ মুছে দেওয়া হয়েছে।",
                            )
                            return

                cached_ans = find_cached_answer(user_text)
                if cached_ans:
                    current_bot.reply_to(msg, cached_ans)
                    return

                site_info = fetch_site_live_context()
                ai_prompt = f"""
                You are a polite, helpful customer support agent for 'Venom Topup' (Bangladesh).
                CRITICAL RULE: NEVER greet with 'নমস্কার' or non-Islamic greetings. ALWAYS greet with 'আসসালামু আলাইকুম', 'হ্যালো' or 'Hi'.
                Here is our LIVE STORE DATA from our website:
                {site_info}

                User asked: "{user_text}"
                Reply warmly, respectfully and accurately in natural Bengali.
                """
                reply = ask_gemini(ai_prompt)
                if reply:
                    reply_clean = reply.strip()
                    save_answer_to_cache(user_text, reply_clean)
                    current_bot.reply_to(msg, reply_clean)
                else:
                    current_bot.reply_to(
                        msg, "আসসালামু আলাইকুম, আমি আপনার মেসেজ পেয়েছি।"
                    )
                return

            # গ্রুপ লিংক ফিল্টার
            URL_REGEX = r"(https?://\S+|t\.me/\S+|www\.\S+)"
            if re.search(URL_REGEX, user_text):
                try:
                    current_bot.delete_message(msg.chat.id, msg.message_id)
                except:
                    pass
                return

            site_info = fetch_site_live_context()
            brain_prompt = f"""
            You are an advanced AI moderator for Telegram group 'VENOM TOPUP'.
            CRITICAL RULE: NEVER use 'নমস্কার'. ALWAYS use 'আসসালামু আলাইকুম' or 'Hi'.
            Live website data:
            {site_info}

            User message: "{user_text}"

            Classify into:
            1. "REPORT": User is facing problem, delay, payment issue, scam complaint, asking admin/help.
            2. "VIOLATION": Gali/abusive words, unauthorized buy/sell, diamond topup promotions.
            3. "GENERAL": Normal group talk/questions.

            Respond ONLY in strict JSON:
            {{"category": "REPORT" or "VIOLATION" or "GENERAL", "reply": "If GENERAL, write a warm, friendly Islamic Bengali reply. Else leave empty"}}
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

                    elif cat == "VIOLATION":
                        try:
                            current_bot.delete_message(
                                msg.chat.id, msg.message_id
                            )
                        except:
                            pass

                    elif cat == "GENERAL" and ai_reply:
                        save_answer_to_cache(user_text, ai_reply)
                        current_bot.reply_to(msg, ai_reply)
            except:
                pass

        current_bot.infinity_polling()

    except Exception as e:
        print("Bot error:", e)
        is_running = False


def start_bot():
    threading.Thread(target=run_telegram_bot, daemon=True).start()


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
                    <label class="form-label text-warning">2. Admin Chat ID (একমাত্র অনুমোদিত আইডি):</label>
                    <input type="text" name="admin_id" class="form-control bg-dark text-white" value="{{ admin_id }}" placeholder="বটে /id লিখে আইডি পাবেন">
                    <small class="text-secondary">এই আইডি ছাড়া অন্য কেউ কোনো কমান্ড দিতে পারবে না।</small>
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">3. Website Live Context URL:</label>
                    <input type="url" name="site_context_url" class="form-control bg-dark text-white" value="{{ site_context_url }}">
                </div>
                <div class="mb-3">
                    <label class="form-label text-warning">4. Gemini API Keys (মেইন ব্রেন):</label>
                    <textarea name="gemini_keys" rows="4" class="form-control bg-dark text-white">{{ gemini_keys }}</textarea>
                </div>
                <button type="submit" class="btn btn-info w-100 fw-bold py-2">💾 Save & Sync</button>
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
        site_context_url=get_data(
            "site_context_url", "https://www.venomtopup.shop/ai_context.php"
        ),
        gemini_keys=get_data("gemini_keys", ""),
        is_running=is_running,
    )


@app.route("/save", methods=["POST"])
def save():
    set_data("bot_token", request.form.get("bot_token", "").strip())
    set_data("admin_id", request.form.get("admin_id", "").strip())
    set_data(
        "site_context_url", request.form.get("site_context_url", "").strip()
    )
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
