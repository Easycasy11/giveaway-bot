#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت المسابقات — giveaway bot for Telegram channel owners.

Stdlib only. Long-poll worker (GitHub Actions), same pattern as the Ehalaty bot.
State lives in data/state.json, committed to a PRIVATE state repo — never public.
"""
import json, os, sys, time, hashlib, secrets, subprocess, traceback
import urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
    CAIRO = timezone(timedelta(hours=2))

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
STATE_PATH = os.environ.get("STATE_PATH", "data/state.json")
PLATFORM = os.environ.get("PLATFORM_CHANNEL", "@Easycash26")
PLATFORM_TITLE = os.environ.get("PLATFORM_CHANNEL_TITLE", "Easy Cash")
GIT_PUSH = os.environ.get("GIT_PUSH", "1") == "1"
MAX_MINUTES = int(os.environ.get("MAX_MINUTES", "320"))
LIMIT = 4000
MAX_TICKETS = 11          # 1 + up to 10 extra tickets from invites
REMIND_BEFORE = 3600      # last-hour reminder
RETENTION_AFTER = 24 * 3600


# ------------------------------------------------------------------ telegram
def api(method, _http=70, **params):
    url = "%s/bot%s/%s" % (API, TOKEN, method)
    data = json.dumps(params).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=_http) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            return json.loads(body)
        except Exception:
            return {"ok": False, "description": body, "error_code": e.code}
    except Exception as e:
        return {"ok": False, "description": str(e)}


def send(chat_id, text, kb=None, parse="HTML", reply_to=None, disable_preview=True):
    p = {"chat_id": chat_id, "text": text, "parse_mode": parse,
         "disable_web_page_preview": disable_preview}
    if kb:
        p["reply_markup"] = {"inline_keyboard": kb}
    if reply_to:
        p["reply_to_message_id"] = reply_to
    return api("sendMessage", **p)


def edit(chat_id, message_id, text, kb=None, parse="HTML"):
    p = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": parse,
         "disable_web_page_preview": True}
    if kb is not None:
        p["reply_markup"] = {"inline_keyboard": kb}
    return api("editMessageText", **p)


def answer(cb_id, text=None, alert=False):
    p = {"callback_query_id": cb_id}
    if text:
        p["text"] = text
        p["show_alert"] = bool(alert)
    return api("answerCallbackQuery", **p)


def send_doc(chat_id, filename, content, caption=None, parse="HTML"):
    boundary = "----gw" + secrets.token_hex(8)
    parts = []

    def field(name, value):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, name, value)).encode())

    field("chat_id", str(chat_id))
    if caption:
        field("caption", caption)
        field("parse_mode", parse)
    head = ("--%s\r\nContent-Disposition: form-data; name=\"document\"; filename=\"%s\"\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n" % (boundary, filename)).encode()
    parts.append(head + content + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        "%s/bot%s/sendDocument" % (API, TOKEN), data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False}
    except Exception as e:
        return {"ok": False, "description": str(e)}


# --------------------------------------------------------------------- state
def blank_state():
    return {"offset": 0, "bot": {}, "users": {}, "contests": {}, "next_cid": 1,
            "pending": {}, "started": int(time.time())}


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            st = json.load(f)
    else:
        st = blank_state()
    for k, v in blank_state().items():
        st.setdefault(k, v)
    return st


def save_state(st, force_push=False):
    tmp = STATE_PATH + ".tmp"
    os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)
    git_sync(force_push)


_last_push = [0.0]


def git_sync(force=False):
    if not GIT_PUSH:
        return
    if not force and time.time() - _last_push[0] < 90:
        return
    _last_push[0] = time.time()

    def run(*a):
        return subprocess.run(a, capture_output=True, text=True)

    run("git", "add", STATE_PATH)
    c = run("git", "commit", "-m", "state %d" % int(time.time()))
    if c.returncode != 0:
        return
    if run("git", "push").returncode != 0:
        run("git", "pull", "--rebase", "--autostash")
        run("git", "push")


# --------------------------------------------------------------------- texts
RULES = (
    "📖 <b>قواعد المسابقات</b>\n\n"
    "١) الدخول <b>مجاني</b> — مفيش رسوم، مفيش إيداع، ومفيش شراء تذاكر. أي مسابقة بفلوس ممنوعة.\n"
    "٢) الجايزة <b>حقيقية وبيقدمها صاحب القناة</b>. البوت مش بيستلم فلوس ولا جوائز، ومش وسيط دفع.\n"
    "٣) السحب عشوائي بالكامل: البوت بينشر <b>بصمة السحب</b> قبل ما حد يدخل، وبعدين يكشف المفتاح (nonce) وقائمة التذاكر كاملة.\n"
    "٤) كل واحد بيدخل مرة واحدة، وبياخد تذكرة. وكل واحد يدخل من لينك دعوته ويدخل المسابقة بياخدلك تذكرة زيادة (بحد أقصى ١٠ تذاكر).\n"
    "٥) لازم تكون مشترك في كل القنوات المطلوبة وقت الدخول.\n"
    "٦) لو المسابقة اتلغت، صاحب القناة بيعلن الإلغاء في القناة — البوت مش بيمسح حاجة في السر.\n"
    "٧) الجايزة بتتسلم من صاحب القناة نفسه. لو محدش سلمها، بلغنا."
)

HELP = (
    "❓ <b>البوت بيشتغل إزاي</b>\n\n"
    "لأصحاب القنوات:\n"
    "١) ضيفني <b>أدمن</b> في قناتك بصلاحية <b>نشر الرسائل</b>.\n"
    "٢) دوس «🎉 مسابقة جديدة» واكتب الجايزة وعدد الفايزين والمدة.\n"
    "٣) اختار القنوات اللي لازم المشارك يكون مشترك فيها (قناة Easy Cash دايمًا موجودة).\n"
    "٤) أنا بنشر المسابقة في قناتك، وبسحب الفايز في الميعاد وأعلن النتيجة.\n\n"
    "للمشاركين: دوس «🎟 شارك» في بوست المسابقة. الدخول مجاني.\n\n"
    "السحب بيتأكد إزاي؟ البوت بينشر بصمة (hash) للمفتاح السري قبل الدخول، وبعد السحب بينشر المفتاح وقائمة تذاكر كل المشاركين كملف. أي حد يقدر يتأكد إن تذكرته موجودة وإن الفايزين هما أول تذاكر في الترتيب."
)


def fmt_dt(ts):
    return datetime.fromtimestamp(ts, CAIRO).strftime("%Y-%m-%d %H:%M")


def ticket(cid, nonce, uid, k=1):
    return hashlib.sha256(("%s:%s:%s:%s" % (cid, nonce, uid, k)).encode()).hexdigest()


def invites_of(st, c, uid):
    n = 0
    for p in c["participants"]:
        if str(p["id"]) == str(uid):
            continue
        u = st["users"].get(str(p["id"])) or {}
        if str(u.get("invited_by") or "") == str(uid):
            n += 1
    return n


def tickets_of(st, c, uid):
    return min(1 + invites_of(st, c, uid), MAX_TICKETS)


def seed_hash(cid, nonce):
    return hashlib.sha256(("%s:%s" % (cid, nonce)).encode()).hexdigest()


def uname(u):
    if u.get("username"):
        return "@" + u["username"]
    return u.get("name") or str(u.get("id"))


def remember(st, u):
    if not u:
        return
    uid = str(u.get("id"))
    rec = st["users"].get(uid) or {}
    rec.update({"id": u.get("id"),
                "name": ((u.get("first_name") or "") + " " + (u.get("last_name") or "")).strip() or rec.get("name"),
                "username": u.get("username") or rec.get("username")})
    st["users"][uid] = rec


# ----------------------------------------------------------------- rendering
def req_line(ch):
    if ch.get("username"):
        return "• <a href=\"https://t.me/%s\">%s</a>" % (ch["username"], ch.get("title") or ch["username"])
    return "• %s" % (ch.get("title") or "قناة")


def post_text(c):
    lines = ["🎉 <b>مسابقة %s</b>" % c.get("channel_title", ""), ""]
    lines.append("🎁 <b>الجايزة:</b> %s" % c["prize"])
    lines.append("🏆 <b>عدد الفايزين:</b> %d" % c["winners_n"])
    lines.append("⏰ <b>آخر ميعاد للدخول:</b> %s (القاهرة)" % fmt_dt(c["ends_at"]))
    lines.append("👥 <b>المشاركين لحد دلوقتي:</b> %d" % len(c["participants"]))
    lines.append("")
    lines.append("✅ <b>لازم تكون مشترك في:</b>")
    for ch in c["required"]:
        lines.append(req_line(ch))
    lines.append("")
    lines.append("🔒 <b>بصمة السحب:</b> <code>%s</code>" % c["seed_hash"])
    lines.append("البصمة دي اتنشرت قبل ما حد يدخل، وبعد السحب البوت بيكشف المفتاح وقائمة التذاكر — يعني النتيجة مش متظبطة.")
    lines.append("")
    lines.append("📌 الدخول <b>مجاني</b>: مفيش رسوم ولا إيداع. الجايزة من صاحب القناة، والبوت مش بيستلم فلوس.")
    lines.append("🎟 تذكرة لكل واحد، وكل واحد يدخل من لينك دعوتك ويدخل المسابقة بياخدلك تذكرة زيادة (بحد أقصى ١٠).")
    return "\n".join(lines)


def preview_text(c):
    lines = ["🎉 <b>مراجعة المسابقة</b>", ""]
    lines.append("📢 <b>القناة:</b> %s" % c.get("channel_title", ""))
    lines.append("🎁 <b>الجايزة:</b> %s" % c["prize"])
    lines.append("🏆 <b>عدد الفايزين:</b> %d" % c["winners_n"])
    lines.append("⏰ <b>بتنتهي:</b> %s (القاهرة)" % fmt_dt(c["ends_at"]))
    lines.append("")
    lines.append("✅ <b>قنوات الاشتراك المطلوبة:</b>")
    for ch in c["required"]:
        lock = " 🔒" if ch.get("locked") else ""
        lines.append(req_line(ch) + lock)
    lines.append("")
    lines.append("🔒 بصمة السحب هتتنشر مع البوست: <code>%s</code>" % c["seed_hash"])
    return "\n".join(lines)


def join_kb(cid):
    return [[{"text": "🎟 شارك", "callback_data": "join:%s" % cid}],
            [{"text": "📖 القواعد", "callback_data": "rules"}]]


def result_text(c, late_min=0):
    lines = []
    if late_min > 10:
        lines.append("⏳ <b>السحب اتأخر %d دقيقة عن الميعاد المعلن</b> (ضغط على السيرفر). "
                     "النتيجة اللي تحت هي الرسمية ومحصلش أي تغيير في القواعد." % late_min)
        lines.append("")
    lines.append("🏁 <b>نتيجة مسابقة %s</b>" % c.get("channel_title", ""))
    lines.append("")
    lines.append("🎁 <b>الجايزة:</b> %s" % c["prize"])
    lines.append("👥 <b>عدد المشاركين:</b> %d — <b>إجمالي التذاكر:</b> %d"
                 % (len(c["participants"]), c.get("tickets_count") or len(c["participants"])))
    lines.append("")
    if c["winners"]:
        lines.append("🥇 <b>الفايزين:</b>")
        for i, w in enumerate(c["winners"], 1):
            lines.append("%d) %s — 🎟 %d" % (i, w["label"], w.get("tickets", 1)))
    else:
        lines.append("😔 مفيش فايزين — مفيش حد شارك في المسابقة.")
    lines.append("")
    lines.append("🔑 <b>المفتاح (nonce):</b> <code>%s</code>" % c["nonce"])
    lines.append("🧾 <b>بصمة قائمة التذاكر:</b> <code>%s</code>" % c["tickets_hash"])
    lines.append("")
    lines.append("✅ <b>إزاي تتأكد:</b>")
    lines.append("تذكرتك = <code>SHA256(\"%s:\" + nonce + \":\" + رقمك في تليجرام + \":\" + k)</code>، k من 1 لعدد تذاكرك." % c["cid"])
    lines.append("نزّل ملف التذاكر اللي فوق، اتأكد إن SHA256 بتاعه = البصمة، وشوف تذكرتك موجودة. "
                 "الفايزين هما أول %d تذكرة في الترتيب الأبجدي." % c["winners_n"])
    lines.append("")
    lines.append("🎁 الجايزة بتتسلم من صاحب القناة. البوت مش بيستلم فلوس ولا جوائز.")
    return "\n".join(lines)


# ------------------------------------------------------------------- contests
def new_contest(st, uid):
    cid = st["next_cid"]
    st["next_cid"] = cid + 1
    nonce = secrets.token_hex(16)
    return {"cid": cid, "owner_id": uid, "status": "draft", "prize": "", "winners_n": 1,
            "ends_at": 0, "required": [], "participants": [], "winners": [],
            "nonce": nonce, "seed_hash": seed_hash(cid, nonce), "created_at": int(time.time()),
            "channel_id": None, "channel_username": None, "channel_title": "",
            "message_id": None, "last_edit": 0, "drawn_at": None, "tickets_hash": None}


def chat_ref(c):
    if c.get("channel_username"):
        return "@" + c["channel_username"]
    return c.get("channel_id")


def bot_status(chat, uid):
    r = api("getChatMember", chat_id=chat, user_id=uid)
    if not r.get("ok"):
        return None, r.get("description", "")
    return (r.get("result") or {}).get("status"), ""


def is_member(status):
    return status in ("creator", "administrator", "member")


def publish(st, uid, c):
    r = api("sendMessage", chat_id=chat_ref(c), text=post_text(c), parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup={"inline_keyboard": join_kb(c["cid"])})
    if not r.get("ok"):
        return False, r.get("description", "مش عارف أنشر في القناة")
    c["message_id"] = (r.get("result") or {}).get("message_id")
    c["status"] = "open"
    c["published_at"] = int(time.time())
    st["contests"][str(c["cid"])] = c
    return True, ""


def refresh_post(c):
    if not c.get("message_id"):
        return
    c["last_edit"] = int(time.time())
    edit(chat_ref(c), c["message_id"], post_text(c), join_kb(c["cid"]))


def draw(st, c):
    t = int(time.time())
    c["status"] = "drawn"
    c["drawn_at"] = t
    late_min = int((t - c["ends_at"]) / 60)
    c["late_min"] = late_min
    rows = []
    for p in c["participants"]:
        n = tickets_of(st, c, p["id"])
        p["tickets"] = n
        for k in range(1, n + 1):
            rows.append((ticket(c["cid"], c["nonce"], p["id"], k), p["id"]))
    rows.sort(key=lambda r: r[0])
    parts = c["participants"]
    body = "\n".join("%s %s" % (r[0], r[1]) for r in rows).encode()
    c["tickets_hash"] = hashlib.sha256(body).hexdigest()
    c["tickets_count"] = len(rows)
    byid = {str(p["id"]): p for p in c["participants"]}
    winners, seen = [], set()
    for tk, uid in rows:
        if str(uid) in seen:
            continue
        seen.add(str(uid))
        p = byid[str(uid)]
        winners.append({"id": uid, "label": p.get("label") or str(uid),
                        "ticket": tk, "tickets": p.get("tickets", 1)})
        if len(winners) >= c["winners_n"]:
            break
    c["winners"] = winners
    txt = result_text(c, late_min)
    r = send(chat_ref(c), txt)
    if r.get("ok"):
        c["result_message_id"] = (r.get("result") or {}).get("message_id")
    if rows:
        send_doc(chat_ref(c), "tickets-%s.txt" % c["cid"], body,
                 caption="🧾 تذاكر مسابقة %s — %d مشارك، %d تذكرة\nSHA256: <code>%s</code>"
                         % (c["cid"], len(c["participants"]), len(rows), c["tickets_hash"]))
    if c.get("message_id"):
        edit(chat_ref(c), c["message_id"], post_text(c) + "\n\n🔒 <b>الدخول اتقفل والسحب اتم.</b>", None)
    if c.get("repeat_weekly"):
        spawn_weekly(st, c)
    for w in c["winners"]:
        send(w["id"], "🎉 <b>مبروك! انت فزت</b>\n\n"
                      "🏆 مسابقة: %s\n🎁 الجايزة: %s\n🎟 تذاكرك: %d\n\n"
                      "كلم صاحب القناة عشان تستلم الجايزة. البوت مش بيستلم فلوس ولا جوائز."
                      % (c.get("channel_title", ""), c["prize"], w.get("tickets", 1)))
    return c


# -------------------------------------------------------------------- helpers
def main_menu():
    return [[{"text": "🎉 مسابقة جديدة", "callback_data": "menu:new"}],
            [{"text": "📋 مسابقاتي", "callback_data": "menu:mine"},
             {"text": "📖 القواعد", "callback_data": "rules"}],
            [{"text": "🔍 تحقق من سحب", "callback_data": "menu:verify"},
             {"text": "🔗 لينك دعوتي", "callback_data": "menu:invite"}],
            [{"text": "❓ البوت بيشتغل إزاي", "callback_data": "menu:help"}]]


def parse_chat(text):
    t = (text or "").strip()
    for p in ("https://t.me/", "http://t.me/", "t.me/", "https://telegram.me/", "telegram.me/"):
        if t.lower().startswith(p):
            t = t[len(p):]
    t = t.split("?")[0].split("/")[0].strip()
    if t.startswith("@"):
        t = t[1:]
    return t


def card_kb(c):
    rows = []
    if c["status"] in ("open", "drawn"):
        if c.get("repeat_weekly"):
            rows.append([{"text": "🔕 وقف التكرار الأسبوعي", "callback_data": "repeat:%s" % c["cid"]}])
        elif c["status"] == "open":
            rows.append([{"text": "🔁 كررها أسبوعيًا", "callback_data": "repeat:%s" % c["cid"]}])
    if c["status"] == "open":
        rows.append([{"text": "❌ إلغاء المسابقة", "callback_data": "cancelq:%s" % c["cid"]}])
    rows.append([{"text": "📖 القواعد", "callback_data": "rules"}])
    return rows


def contest_card(c):
    st_ar = {"draft": "مسودة", "open": "شغالة", "drawn": "خلصت", "canceled": "اتلغت"}.get(c["status"], c["status"])
    lines = ["📋 <b>مسابقة #%s</b> — %s" % (c["cid"], st_ar), "",
             "📢 القناة: %s" % (c.get("channel_title") or "-"),
             "🎁 الجايزة: %s" % c["prize"],
             "👥 المشاركين: %d" % len(c["participants"]),
             "🏆 الفايزين: %d" % c["winners_n"]]
    if c["ends_at"]:
        lines.append("⏰ بتنتهي: %s" % fmt_dt(c["ends_at"]))
    if c["status"] == "drawn" and c["winners"]:
        lines.append("")
        lines.append("🥇 " + " · ".join(w["label"] for w in c["winners"]))
    return "\n".join(lines)


# ------------------------------------------------------------------- handlers
def on_message(st, msg):
    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    uid = frm.get("id")
    if not uid or chat.get("type") != "private":
        return
    remember(st, frm)
    text = (msg.get("text") or "").strip()
    p = st["pending"].get(str(uid))

    if text.startswith("/start"):
        st["pending"].pop(str(uid), None)
        _parts = text.split(maxsplit=1)
        payload = _parts[1].strip() if len(_parts) > 1 else ""
        if payload.startswith("inv_"):
            try:
                inv = int(payload[4:])
            except Exception:
                inv = 0
            me = st["users"].get(str(uid)) or {"id": uid}
            if inv and inv != uid and not me.get("invited_by"):
                me["invited_by"] = inv
                st["users"][str(uid)] = me
                send(inv, "🎉 حد دخل البوت من لينك دعوتك!\nكل مسابقة يدخلها هتاخد فيها تذكرة زيادة.")
        send(uid, "أهلًا %s 👋\n\nأنا <b>بوت المسابقات</b>.\n\n"
                  "بعمل مسابقات نزيهة لأصحاب القنوات: انت بتحدد الجايزة والمدة والقنوات المطلوبة، "
                  "وأنا بنشر المسابقة وبسحب الفايز عشوائي. البصمة بتتنشر قبل السحب، والمفتاح بيتكشف بعده — "
                  "يعني أي حد يقدر يتأكد إن النتيجة مش متظبطة.\n\n"
                  "الدخول <b>مجاني دايمًا</b>. مفيش رسوم ولا إيداع، والجايزة بيقدمها صاحب القناة."
                  % (frm.get("first_name") or ""), main_menu())
        return
    if text in ("/rules", "/قواعد"):
        send(uid, RULES, main_menu())
        return
    if text in ("/help", "/مساعدة"):
        send(uid, HELP, main_menu())
        return

    if not p:
        send(uid, "اختار من القايمة 👇", main_menu())
        return

    step = p["step"]
    c = p.get("c")

    if step == "channel":
        name = parse_chat(text)
        if not name:
            send(uid, "ابعت يوزر القناة زي <code>@MyChannel</code> أو لينك <code>t.me/MyChannel</code>.")
            return
        r = api("getChat", chat_id="@" + name)
        if not r.get("ok"):
            send(uid, "مش لاقي القناة <code>@%s</code>. اتأكد إنها قناة عامة واليوزر مظبوط." % name)
            return
        ch = r["result"]
        if ch.get("type") != "channel":
            send(uid, "دي مش قناة. المسابقة بتتنشر في قناة (Channel) بس.")
            return
        stt, err = bot_status(ch["id"], uid)
        if stt not in ("creator", "administrator"):
            send(uid, "انت مش أدمن في <b>%s</b>، فمش ينفع تعمل مسابقة فيها." % ch.get("title"))
            return
        bstt, berr = bot_status(ch["id"], st["bot"]["id"])
        if bstt not in ("administrator", "creator"):
            send(uid, "لازم تضيفني <b>أدمن</b> في <b>%s</b> الأول.\n\n"
                      "من القناة: Administrators → Add Admin → اختار البوت → علّم على <b>Post Messages</b>، "
                      "وبعدين ابعت اليوزر تاني." % ch.get("title"))
            return
        if bstt == "administrator":
            r2 = api("getChatMember", chat_id=ch["id"], user_id=st["bot"]["id"])
            rights = (r2.get("result") or {}) if r2.get("ok") else {}
            if rights.get("can_post_messages") is False:
                send(uid, "أنا أدمن بس مش معايا صلاحية <b>نشر الرسائل</b> في <b>%s</b>. "
                          "فعّلها من إعدادات الأدمن." % ch.get("title"))
                return
        c["channel_id"] = ch["id"]
        c["channel_username"] = ch.get("username")
        c["channel_title"] = ch.get("title") or name
        c["required"] = [{"id": None, "username": PLATFORM.lstrip("@"),
                          "title": PLATFORM_TITLE, "locked": True}]
        p["step"] = "prize"
        send(uid, "تمام ✅ القناة: <b>%s</b>\n\n"
                  "دلوقتي اكتب <b>الجايزة</b> (مثال: 50 نقطة في بوت إحالاتي، أو 5 دولار USDT، أو اشتراك شهر).\n"
                  "اكتبها في رسالة واحدة، وأنا هنشرها زي ما هي." % c["channel_title"])
        return

    if step == "prize":
        if len(text) < 3:
            send(uid, "الجايزة قصيرة أوي. اكتبها واضحة في رسالة واحدة.")
            return
        if len(text) > 300:
            send(uid, "الجايزة طويلة أوي (أقصى 300 حرف). اختصرها.")
            return
        c["prize"] = text
        p["step"] = "winners"
        send(uid, "🎁 الجايزة: <b>%s</b>\n\nكام فايز؟" % text,
             [[{"text": str(n), "callback_data": "wiz:win:%d" % n} for n in (1, 2, 3)],
              [{"text": "5", "callback_data": "wiz:win:5"}, {"text": "10", "callback_data": "wiz:win:10"}]])
        return

    if step == "duration":
        try:
            hours = float(text.replace("،", ".").strip())
        except Exception:
            send(uid, "اكتب عدد الساعات بالأرقام، مثال: <code>24</code>")
            return
        if hours < 0.25 or hours > 24 * 14:
            send(uid, "المدة لازم تكون بين 15 دقيقة و14 يوم.")
            return
        c["ends_at"] = int(time.time() + hours * 3600)
        p["step"] = "extra"
        send(uid, "⏰ بتنتهي: <b>%s</b>\n\n"
                  "تحب تضيف قنوات تانية لازم المشارك يكون مشترك فيها؟\n"
                  "ابعت يوزر القناة أو لينكها، أو اكتب <b>خلاص</b> وتعالى على المراجعة.\n\n"
                  "ملاحظة: قناة <b>Easy Cash</b> موجودة دايمًا ومش بتتشال." % fmt_dt(c["ends_at"]))
        return

    if step == "extra":
        if text in ("خلاص", "تم", "لا", "كفاية", "-"):
            p["step"] = "preview"
            send(uid, preview_text(c),
                 [[{"text": "✅ انشر المسابقة", "callback_data": "wiz:pub"}],
                  [{"text": "✏️ ابدأ من الأول", "callback_data": "wiz:reset"},
                   {"text": "❌ إلغاء", "callback_data": "wiz:drop"}]])
            return
        name = parse_chat(text)
        r = api("getChat", chat_id="@" + name) if name else {"ok": False}
        if not r.get("ok"):
            send(uid, "مش لاقي القناة. ابعت يوزرها زي <code>@MyChannel</code>، أو اكتب <b>خلاص</b>.")
            return
        ch = r["result"]
        if any(x.get("username") == (ch.get("username") or "") for x in c["required"]):
            send(uid, "القناة دي مضافة بالفعل.")
            return
        bstt, _ = bot_status(ch["id"], st["bot"]["id"])
        if not is_member(bstt):
            send(uid, "عشان أقدر أتأكد إن المشاركين مشتركين في <b>%s</b>، لازم أكون موجود فيها. "
                      "ضيفني عضو أو أدمن فيها وابعت اليوزر تاني." % ch.get("title"))
            return
        c["required"].append({"id": ch["id"], "username": ch.get("username"),
                              "title": ch.get("title"), "locked": False})
        send(uid, "اتضافت ✅ <b>%s</b>\nابعت قناة تانية، أو <b>خلاص</b>." % ch.get("title"))
        return

    if step == "verify":
        try:
            cid = int(text.strip().lstrip("#"))
        except Exception:
            send(uid, "ابعت رقم المسابقة (مثال: <code>3</code>).")
            return
        c2 = st["contests"].get(str(cid))
        if not c2:
            send(uid, "مفيش مسابقة بالرقم دا.")
            return
        st["pending"].pop(str(uid), None)
        send(uid, verify_text(st, c2, uid), main_menu())
        return

    send(uid, "مش فاهم الخطوة دي. اكتب /start من الأول.", main_menu())
    st["pending"].pop(str(uid), None)


def invite_text(st, uid):
    link = "https://t.me/%s?start=inv_%s" % (st["bot"].get("username") or "", uid)
    return ("🔗 <b>لينك دعوتك</b>\n<code>%s</code>\n\n"
            "كل واحد يدخل البوت من اللينك دا ويدخل مسابقة، بياخدلك <b>تذكرة زيادة</b> فيها "
            "(بحد أقصى ١٠ تذاكر).\nكل ما تجيب ناس أكتر، فرصتك تكبر." % link)


def verify_text(st, c, uid):
    t = ticket(c["cid"], c["nonce"], uid)
    mine = next((p for p in c["participants"] if str(p["id"]) == str(uid)), None)
    lines = ["🔍 <b>تحقق من مسابقة #%s</b>" % c["cid"], "",
             "🎁 %s" % c["prize"], "👥 المشاركين: %d" % len(c["participants"])]
    if not mine:
        lines.append("")
        lines.append("انت مش من المشاركين في المسابقة دي.")
        return "\n".join(lines)
    cnt = tickets_of(st, c, uid)
    lines.append("🎟 عدد تذاكرك: <b>%d</b>" % cnt)
    for k in range(1, cnt + 1):
        lines.append("• <code>%s</code>" % ticket(c["cid"], c["nonce"], uid, k))
    if c["status"] == "drawn":
        won = any(str(w["id"]) == str(uid) for w in c["winners"])
        lines.append("")
        lines.append("🔑 المفتاح: <code>%s</code>" % c["nonce"])
        lines.append("🧾 بصمة التذاكر: <code>%s</code>" % (c["tickets_hash"] or "-"))
        lines.append("")
        lines.append("🥇 <b>انت من الفايزين</b> 🎉" if won else "😔 للأسف مش من الفايزين هذه المرة.")
    else:
        lines.append("")
        lines.append("المسابقة لسه ما خلصتش. النتيجة هتتنشر في القناة في الميعاد، "
                     "والمفتاح هيظهر هنا بعدها.")
    return "\n".join(lines)


def on_callback(st, cb):
    uid = (cb.get("from") or {}).get("id")
    data = cb.get("data") or ""
    cb_id = cb.get("id")
    msg = cb.get("message") or {}
    remember(st, cb.get("from") or {})
    p = st["pending"].get(str(uid))

    if data == "rules":
        answer(cb_id)
        send(uid, RULES)
        return
    if data == "menu:help":
        answer(cb_id)
        send(uid, HELP, main_menu())
        return
    if data == "menu:invite":
        answer(cb_id)
        send(uid, invite_text(st, uid), main_menu())
        return
    if data == "menu:verify":
        answer(cb_id)
        st["pending"][str(uid)] = {"step": "verify"}
        send(uid, "ابعت رقم المسابقة اللي عايز تتحقق منها.")
        return
    if data == "menu:new":
        answer(cb_id)
        c = new_contest(st, uid)
        st["pending"][str(uid)] = {"step": "channel", "c": c}
        send(uid, "🎉 <b>مسابقة جديدة</b>\n\n"
                  "أول حاجة: المسابقة هتتنشر في أي قناة؟\n"
                  "ابعت يوزر القناة زي <code>@MyChannel</code> أو لينك <code>t.me/MyChannel</code>.\n\n"
                  "لازم تكون <b>أدمن</b> فيها، وأنا كمان لازم أكون <b>أدمن</b> بصلاحية نشر.")
        return
    if data == "menu:mine":
        answer(cb_id)
        mine = [c for c in st["contests"].values() if c["owner_id"] == uid]
        if not mine:
            send(uid, "مفيش مسابقات لسه. دوس «🎉 مسابقة جديدة».", main_menu())
            return
        mine.sort(key=lambda c: c["cid"], reverse=True)
        rows = [[{"text": "#%s %s — %s" % (c["cid"], c["status"] == "open" and "🟢" or "⚪",
                                           c["prize"][:28]), "callback_data": "card:%s" % c["cid"]}]
                for c in mine[:10]]
        send(uid, "📋 <b>مسابقاتك</b>", rows)
        return

    if data.startswith("wiz:win:"):
        n = int(data.split(":")[2])
        if not p or p["step"] != "winners":
            answer(cb_id, "ابدأ مسابقة جديدة الأول.", True)
            return
        p["c"]["winners_n"] = n
        p["step"] = "duration"
        answer(cb_id, "تمام: %d فايز" % n)
        send(uid, "⏰ المسابقة تقعد شغالة قد إيه؟", [
            [{"text": "ساعة", "callback_data": "wiz:dur:1"},
             {"text": "6 ساعات", "callback_data": "wiz:dur:6"}],
            [{"text": "24 ساعة", "callback_data": "wiz:dur:24"},
             {"text": "3 أيام", "callback_data": "wiz:dur:72"}],
            [{"text": "7 أيام", "callback_data": "wiz:dur:168"}],
            [{"text": "مدة تانية (اكتب الساعات)", "callback_data": "wiz:dur:custom"}]])
        return
    if data.startswith("wiz:dur:"):
        v = data.split(":")[2]
        if not p or p["step"] != "duration":
            answer(cb_id, "ابدأ مسابقة جديدة الأول.", True)
            return
        if v == "custom":
            answer(cb_id)
            send(uid, "اكتب عدد الساعات بالأرقام، مثال: <code>12</code>")
            return
        c = p["c"]
        c["ends_at"] = int(time.time() + float(v) * 3600)
        p["step"] = "extra"
        answer(cb_id)
        send(uid, "⏰ بتنتهي: <b>%s</b>\n\n"
                  "تحب تضيف قنوات تانية لازم المشارك يكون مشترك فيها؟\n"
                  "ابعت يوزر القناة أو لينكها، أو اكتب <b>خلاص</b>." % fmt_dt(c["ends_at"]))
        return
    if data == "wiz:reset":
        answer(cb_id)
        c = new_contest(st, uid)
        st["pending"][str(uid)] = {"step": "channel", "c": c}
        send(uid, "من الأول: ابعت يوزر القناة.")
        return
    if data == "wiz:drop":
        answer(cb_id, "اتلغت")
        st["pending"].pop(str(uid), None)
        send(uid, "تمام، مفيش حاجة اتنشرت.", main_menu())
        return
    if data == "wiz:pub":
        if not p or p["step"] != "preview":
            answer(cb_id, "مفيش مسابقة جاهزة.", True)
            return
        c = p["c"]
        ok, err = publish(st, uid, c)
        if not ok:
            answer(cb_id, "مش عارف أنشر في القناة", True)
            send(uid, "❌ النشر فشل: <code>%s</code>\n\nاتأكد إني أدمن في القناة ومعايا صلاحية النشر." % err)
            return
        st["pending"].pop(str(uid), None)
        answer(cb_id, "اتنشرت 🎉")
        send(uid, "🎉 المسابقة اتنشرت في <b>%s</b>.\n\n"
                  "🔒 بصمة السحب: <code>%s</code>\n"
                  "⏰ السحب: %s\n\n"
                  "هسحب الفايز في الميعاد وأعلن النتيجة في القناة وأبعت رسالة لكل فايز."
                  % (c["channel_title"], c["seed_hash"], fmt_dt(c["ends_at"])), main_menu())
        return
    if data.startswith("card:"):
        cid = data.split(":")[1]
        c = st["contests"].get(cid)
        answer(cb_id)
        if c and c["owner_id"] == uid:
            send(uid, contest_card(c), card_kb(c))
        return
    if data.startswith("repeat:"):
        cid = data.split(":")[1]
        c = st["contests"].get(cid)
        answer(cb_id)
        if not c or c["owner_id"] != uid:
            return
        c["repeat_weekly"] = not c.get("repeat_weekly")
        send(uid, ("🔁 تمام — أول ما المسابقة دي تخلص، هعمل نسخة جديدة بنفس الإعدادات لمدة أسبوع."
                   if c["repeat_weekly"] else "🔕 وقفت التكرار. المسابقة دي مش هتتكرر لوحدها."))
        return
    if data.startswith("cancelq:"):
        cid = data.split(":")[1]
        c = st["contests"].get(cid)
        answer(cb_id)
        if not c or c["owner_id"] != uid:
            return
        send(uid, "متأكد إنك عايز تلغي مسابقة <b>#%s</b>؟ الإلغاء بيتعلن في القناة علنًا." % cid,
             [[{"text": "أيوه، الغيها", "callback_data": "cancelok:%s" % cid}],
              [{"text": "لا، سيبها", "callback_data": "card:%s" % cid}]])
        return
    if data.startswith("cancelok:"):
        cid = data.split(":")[1]
        c = st["contests"].get(cid)
        answer(cb_id, "اتلغت")
        if not c or c["owner_id"] != uid or c["status"] != "open":
            return
        c["status"] = "canceled"
        c["canceled_at"] = int(time.time())
        if c.get("message_id"):
            edit(chat_ref(c), c["message_id"],
                 post_text(c) + "\n\n❌ <b>المسابقة دي اتلغت بواسطة صاحب القناة.</b> "
                                "مفيش سحب ومفيش فايزين.", None)
        send(chat_ref(c), "❌ <b>مسابقة %s اتلغت</b> بواسطة صاحب القناة. مفيش سحب ومفيش فايزين."
             % c.get("channel_title", ""))
        send(uid, "اتلغت واتعلن الإلغاء في القناة.")
        return
    if data.startswith("join:"):
        cid = data.split(":")[1]
        c = st["contests"].get(cid)
        if not c:
            answer(cb_id, "المسابقة دي مش موجودة.", True)
            return
        if c["status"] == "canceled":
            answer(cb_id, "المسابقة اتلغت.", True)
            return
        if c["status"] != "open" or int(time.time()) >= c["ends_at"]:
            answer(cb_id, "الدخول اتقفل، السحب اتم أو جاري.", True)
            return
        if any(str(x["id"]) == str(uid) for x in c["participants"]):
            n = [i for i, x in enumerate(c["participants"], 1) if str(x["id"]) == str(uid)][0]
            answer(cb_id, "انت داخل بالفعل ✅ رقمك %d. بالتوفيق!" % n, True)
            return
        missing = []
        for ch in c["required"]:
            ref = ("@" + ch["username"]) if ch.get("username") else ch.get("id")
            stt, _ = bot_status(ref, uid)
            if not is_member(stt):
                missing.append(ch)
        if missing:
            answer(cb_id, "لازم تشترك الأول في: " + "، ".join(m.get("title") or "" for m in missing), True)
            rows = []
            for m in missing:
                if m.get("username"):
                    rows.append([{"text": "اشترك في " + (m.get("title") or m["username"]),
                                  "url": "https://t.me/" + m["username"]}])
            rows.append([{"text": "✅ جرب تاني", "callback_data": "join:%s" % cid}])
            send(uid, "عشان تدخل المسابقة لازم تكون مشترك في:", rows)
            return
        u = st["users"].get(str(uid)) or {"id": uid}
        first_join = not any(str(p["id"]) == str(uid)
                             for x in st["contests"].values() for p in x["participants"])
        c["participants"].append({"id": uid, "label": uname(u), "at": int(time.time())})
        n = tickets_of(st, c, uid)
        answer(cb_id, "تم ✅ انت رقم %d — عندك %d تذكرة. بالتوفيق!"
               % (len(c["participants"]), n), True)
        if first_join:
            send(uid, invite_text(st, uid))
        if time.time() - c.get("last_edit", 0) > 45:
            refresh_post(c)
        return
    answer(cb_id)


def spawn_weekly(st, c):
    n = new_contest(st, c["owner_id"])
    n.update({"prize": c["prize"], "winners_n": c["winners_n"],
              "required": [dict(x) for x in c["required"]],
              "channel_id": c["channel_id"], "channel_username": c["channel_username"],
              "channel_title": c["channel_title"], "repeat_weekly": True,
              "ends_at": int(time.time()) + 7 * 86400})
    ok, err = publish(st, c["owner_id"], n)
    c["next_cid"] = n["cid"] if ok else None
    if ok:
        send(c["owner_id"], "\U0001F501 مسابقة الأسبوع الجاي اتنشرت في <b>%s</b> — #%s، بتنتهي %s"
             % (n["channel_title"], n["cid"], fmt_dt(n["ends_at"])))


# ----------------------------------------------------------------------- loop
def check_retention(st, c):
    ref = chat_ref(c)
    stayed = left = 0
    for p in c["participants"]:
        s2, _ = bot_status(ref, p["id"])
        if is_member(s2):
            stayed += 1
        else:
            left += 1
    total = len(c["participants"])
    c["retention"] = {"at": int(time.time()), "total": total, "stayed": stayed, "left": left}
    if not total:
        return
    send(c["owner_id"], "📊 <b>بعد ٢٤ ساعة من السحب</b>\n\n"
                        "مسابقة #%s في %s\n👥 دخلوا: %d\n✅ لسه مشتركين: %d\n"
                        "🚪 سحبوا: %d\n📈 صافي الزيادة: %d"
         % (c["cid"], c.get("channel_title", ""), total, stayed, left, stayed))


def tick(st):
    t = int(time.time())
    for c in list(st["contests"].values()):
        if c["status"] == "open" and t >= c["ends_at"]:
            try:
                draw(st, c)
                print("drawn #%s winners=%d" % (c["cid"], len(c["winners"])))
            except Exception:
                traceback.print_exc()
        elif c["status"] == "open" and not c.get("reminded") and 0 < c["ends_at"] - t <= REMIND_BEFORE:
            c["reminded"] = True
            try:
                send(chat_ref(c), "⏰ <b>فاضل ساعة</b> على قفل مسابقة %s\n🎁 %s\n\n"
                                   "دوس «🎟 شارك» في البوست اللي فوق قبل ما الوقت يخلص."
                     % (c.get("channel_title", ""), c["prize"]), join_kb(c["cid"]))
            except Exception:
                pass
        elif c["status"] == "open" and c.get("message_id") and t - c.get("last_edit", 0) > 180:
            try:
                refresh_post(c)
            except Exception:
                pass
        if (c["status"] == "drawn" and not c.get("retention")
                and t >= (c.get("drawn_at") or t) + RETENTION_AFTER):
            try:
                check_retention(st, c)
            except Exception:
                traceback.print_exc()


def main():
    if not TOKEN:
        print("BOT_TOKEN missing")
        return 1
    st = load_state()
    api("deleteWebhook", drop_pending_updates=False)
    me = api("getMe")
    if not me.get("ok"):
        print("getMe failed:", me.get("description"))
        return 1
    st["bot"] = {"id": me["result"]["id"], "username": me["result"]["username"]}
    save_state(st, force_push=True)
    print("running as @%s (id %s) for %d min" % (st["bot"]["username"], st["bot"]["id"], MAX_MINUTES))
    deadline = time.time() + MAX_MINUTES * 60
    while time.time() < deadline:
        r = api("getUpdates", timeout=50, offset=st["offset"],
                allowed_updates=["message", "callback_query"])
        if not r.get("ok"):
            print("getUpdates:", r.get("description"))
            time.sleep(5)
            continue
        for u in r.get("result", []):
            st["offset"] = u["update_id"] + 1
            try:
                if "message" in u:
                    on_message(st, u["message"])
                elif "callback_query" in u:
                    on_callback(st, u["callback_query"])
            except Exception:
                traceback.print_exc()
            save_state(st)
        try:
            tick(st)
        except Exception:
            traceback.print_exc()
        save_state(st)
    save_state(st, force_push=True)
    print("worker exiting, state saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
