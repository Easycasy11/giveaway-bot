#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end test for bot.py against a fake Telegram Bot API.

Starts a mock api.telegram.org, runs the real bot as a subprocess, drives a full
contest (create -> publish -> joins -> membership refusal -> cancel -> draw),
then re-computes the draw from the published nonce to prove it is reproducible.
"""
import hashlib, http.server, json, os, re, shutil, subprocess, sys, threading, time, socketserver

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8765
BASE = "http://127.0.0.1:%d" % PORT
STATE = "/tmp/gwtest/state.json"
BOT_ID = 999
PLATFORM = -100555
MYCHAN = -100777

FAILS = []


def check(cond, label, extra=""):
    print(("PASS  " if cond else "FAIL  ") + label + (("  <- " + str(extra)) if (extra and not cond) else ""))
    if not cond:
        FAILS.append(label)


class Mock:
    def __init__(self):
        self.lock = threading.Lock()
        self.cv = threading.Condition(self.lock)
        self.updates = []
        self.sent = []
        self.docs = []
        self.mid = 5000
        self.chats = {
            "@Easycash26": {"id": PLATFORM, "type": "channel", "title": "Easy Cash", "username": "Easycash26"},
            "@MyChan": {"id": MYCHAN, "type": "channel", "title": "قناة تجربة", "username": "MyChan"},
        }
        self.members = {
            (PLATFORM, 111): "creator", (MYCHAN, 111): "creator",
            (PLATFORM, BOT_ID): "administrator", (MYCHAN, BOT_ID): "administrator",
        }

    def push(self, upd):
        with self.cv:
            self.updates.append(upd)
            self.cv.notify_all()

    def record(self, method, params, result=None):
        with self.lock:
            self.mid += 1
            self.sent.append({"method": method, "params": params, "result": result, "mid": self.mid})
        return self.mid


M = Mock()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        method = self.path.rsplit("/", 1)[-1]
        ct = self.headers.get("Content-Type") or ""
        if "json" in ct:
            params = json.loads(raw or b"{}")
        else:
            params = {"_raw": raw[:200000], "_len": len(raw)}
        res = self.dispatch(method, params)
        body = json.dumps(res).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self, method, p):
        if method == "getMe":
            return {"ok": True, "result": {"id": BOT_ID, "is_bot": True, "username": "gw_test_bot",
                                           "first_name": "gw"}}
        if method in ("deleteWebhook", "answerCallbackQuery"):
            M.record(method, p)
            return {"ok": True, "result": True}
        if method == "getChat":
            key = p.get("chat_id")
            ch = M.chats.get(key) if isinstance(key, str) else None
            if ch:
                return {"ok": True, "result": ch}
            return {"ok": False, "description": "Bad Request: chat not found"}
        if method == "getChatMember":
            cid = p.get("chat_id")
            if isinstance(cid, str) and cid.startswith("@"):
                cid = (M.chats.get(cid) or {}).get("id", cid)
            st = M.members.get((cid, p.get("user_id")))
            if not st:
                return {"ok": False, "description": "Bad Request: user not found"}
            return {"ok": True, "result": {"status": st, "can_post_messages": True}}
        if method == "getUpdates":
            to = min(float(p.get("timeout") or 1), 3)
            end = time.time() + to
            with M.cv:
                while not M.updates and time.time() < end:
                    M.cv.wait(0.1)
                ups = M.updates[:]
                M.updates.clear()
            return {"ok": True, "result": ups}
        if method == "sendMessage":
            mid = M.record("sendMessage", p)
            return {"ok": True, "result": {"message_id": mid, "chat": {"id": p.get("chat_id")}}}
        if method == "editMessageText":
            M.record("editMessageText", p)
            return {"ok": True, "result": {"message_id": p.get("message_id")}}
        if method == "sendDocument":
            with M.lock:
                M.docs.append(p)
            mid = M.record("sendDocument", {"chat_id": None})
            return {"ok": True, "result": {"message_id": mid}}
        M.record(method, p)
        return {"ok": True, "result": True}


def start_server():
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def start_bot():
    env = dict(os.environ)
    env.update({"BOT_TOKEN": "test", "TELEGRAM_API_BASE": BASE, "STATE_PATH": STATE,
                "GIT_PUSH": "0", "MAX_MINUTES": "5", "PLATFORM_CHANNEL": "@Easycash26",
                "PLATFORM_CHANNEL_TITLE": "Easy Cash"})
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "bot.py")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p


_uid = [1000]


def upd_msg(uid, text, first="User"):
    _uid[0] += 1
    return {"update_id": _uid[0], "message": {
        "message_id": _uid[0], "date": int(time.time()),
        "chat": {"id": uid, "type": "private"}, "from": {"id": uid, "is_bot": False, "first_name": first},
        "text": text}}


def upd_cb(uid, data):
    _uid[0] += 1
    return {"update_id": _uid[0], "callback_query": {
        "id": "cb%d" % _uid[0], "from": {"id": uid, "is_bot": False, "first_name": "User%d" % uid},
        "data": data, "message": {"message_id": 1, "chat": {"id": uid, "type": "private"}}}}


ALIAS = {MYCHAN: ("@MyChan", "@mychan"), PLATFORM: ("@Easycash26", "@easycash26")}


def sent_to(chat_id, method="sendMessage", since=0):
    ok = set(ALIAS.get(chat_id, ())) | {chat_id}
    with M.lock:
        return [s for s in M.sent[since:] if s["method"] == method and s["params"].get("chat_id") in ok]


def wait(pred, timeout=12, label=""):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.15)
    print("   (timeout waiting for %s)" % label)
    return False


def text_of(s):
    return s["params"].get("text") or ""


def main():
    shutil.rmtree("/tmp/gwtest", ignore_errors=True)
    srv = start_server()
    bot = start_bot()
    try:
        # ---- owner creates a contest -------------------------------------
        M.push(upd_msg(111, "/start", "صاحب القناة"))
        ok = wait(lambda: any("بوت المسابقات" in text_of(s) for s in sent_to(111)), 10, "welcome")
        check(ok, "start menu answered")

        M.push(upd_cb(111, "menu:new"))
        ok = wait(lambda: any("هتتنشر في أي قناة" in text_of(s) for s in sent_to(111)), 8, "ask channel")
        check(ok, "new contest asks for channel")

        M.push(upd_msg(111, "@MyChan"))
        ok = wait(lambda: any("الجايزة" in text_of(s) and "القناة" in text_of(s) for s in sent_to(111)), 8, "ask prize")
        check(ok, "channel accepted, asks prize")

        M.push(upd_msg(111, "50 نقطة في بوت إحالاتي"))
        ok = wait(lambda: any("كام فايز" in text_of(s) for s in sent_to(111)), 8, "ask winners")
        check(ok, "prize accepted, asks winners")

        M.push(upd_cb(111, "wiz:win:2"))
        ok = wait(lambda: any("شغالة قد إيه" in text_of(s) for s in sent_to(111)), 8, "ask duration")
        check(ok, "winners accepted, asks duration")

        M.push(upd_cb(111, "wiz:dur:24"))
        ok = wait(lambda: any("قنوات تانية" in text_of(s) for s in sent_to(111)), 8, "ask extra")
        check(ok, "duration accepted, asks extra channels")

        M.push(upd_msg(111, "خلاص"))
        ok = wait(lambda: any("مراجعة المسابقة" in text_of(s) for s in sent_to(111)), 8, "preview")
        check(ok, "preview shown")
        prev = [s for s in sent_to(111) if "مراجعة المسابقة" in text_of(s)][-1]
        check("Easy Cash" in text_of(prev), "platform channel forced into requirements")
        check("50 نقطة" in text_of(prev), "prize in preview")

        before = len(M.sent)
        M.push(upd_cb(111, "wiz:pub"))
        ok = wait(lambda: any(text_of(s).startswith("🎉") and "مسابقة" in text_of(s) for s in sent_to(MYCHAN, since=before)), 8, "channel post")
        check(ok, "contest published to channel")
        post = [s for s in sent_to(MYCHAN, since=before) if "بصمة السحب" in text_of(s)][-1]
        ptxt = text_of(post)
        check("بصمة السحب" in ptxt, "post carries the seed commitment")
        check("الدخول" in ptxt and "مجاني" in ptxt, "post states free entry")
        seed = re.search(r"<code>([0-9a-f]{64})</code>", ptxt).group(1)
        check(len(seed) == 64, "seed hash is sha256")

        # ---- membership gate --------------------------------------------
        M.push(upd_cb(222, "join:1"))
        ok = wait(lambda: any(s["method"] == "answerCallbackQuery" and "لازم تشترك" in (s["params"].get("text") or "")
                              for s in M.sent), 8, "membership refusal")
        check(ok, "non-member is refused with the missing channels")
        check(not [s for s in sent_to(222) if "عشان تدخل المسابقة" not in text_of(s)], "no entry recorded for non-member")

        # ---- three members join -----------------------------------------
        for u in (222, 333, 444):
            M.members[(PLATFORM, u)] = "member"
            M.members[(MYCHAN, u)] = "member"
        for u in (222, 333, 444):
            M.push(upd_cb(u, "join:1"))
        ok = wait(lambda: len([s for s in M.sent if s["method"] == "answerCallbackQuery"
                               and "انت رقم" in (s["params"].get("text") or "")]) >= 3, 12, "3 joins")
        check(ok, "three subscribed users joined")
        M.push(upd_cb(222, "join:1"))
        ok = wait(lambda: any("داخل بالفعل" in (s["params"].get("text") or "") for s in M.sent), 8, "duplicate")
        check(ok, "second tap says already entered")

        # ---- invite link gives the inviter an extra ticket ---------------
        M.push(upd_msg(555, "/start inv_333", "مدعو"))
        ok = wait(lambda: any("لينك دعوتك" in text_of(s) for s in sent_to(333)), 8, "invite dm")
        check(ok, "inviter is told someone came through their link")
        M.members[(PLATFORM, 555)] = "member"
        M.members[(MYCHAN, 555)] = "member"
        M.push(upd_cb(555, "join:1"))
        ok = wait(lambda: any("عندك" in (s["params"].get("text") or "") for s in M.sent
                              if s["method"] == "answerCallbackQuery"), 8, "ticket count popup")
        check(ok, "join popup shows the ticket count")
        ok = wait(lambda: any("لينك دعوتك" in text_of(s) for s in sent_to(555)), 8, "own invite link")
        check(ok, "first-time joiner is DM'd their own invite link")

        st = json.load(open(STATE))
        c = st["contests"]["1"]
        check(len(c["participants"]) == 4, "exactly 4 participants stored", len(c["participants"]))
        check(st["users"]["555"].get("invited_by") == 333, "invite credited to the inviter",
              st["users"]["555"].get("invited_by"))
        check(c["required"][0]["locked"] is True, "platform channel locked")
        nonce = c["nonce"]
        check(hashlib.sha256(("%s:%s" % (c["cid"], nonce)).encode()).hexdigest() == seed,
              "published seed == sha256(cid:nonce)")

        # ---- second contest, then cancel it publicly --------------------
        M.push(upd_cb(111, "menu:new"))
        wait(lambda: any("هتتنشر في أي قناة" in text_of(s) for s in sent_to(111)), 6, "new2")
        M.push(upd_msg(111, "@MyChan"))
        wait(lambda: any("دلوقتي اكتب" in text_of(s) for s in sent_to(111)), 6, "prize2")
        M.push(upd_msg(111, "جايزة تانية"))
        wait(lambda: any("كام فايز" in text_of(s) for s in sent_to(111)), 6, "win2")
        M.push(upd_cb(111, "wiz:win:1"))
        wait(lambda: any("شغالة قد إيه" in text_of(s) for s in sent_to(111)), 6, "dur2")
        M.push(upd_cb(111, "wiz:dur:6"))
        wait(lambda: any("قنوات تانية" in text_of(s) for s in sent_to(111)), 6, "extra2")
        M.push(upd_msg(111, "خلاص"))
        wait(lambda: any("مراجعة المسابقة" in text_of(s) for s in sent_to(111)), 6, "prev2")
        M.push(upd_cb(111, "wiz:pub"))
        ok = wait(lambda: any("جايزة تانية" in text_of(s) for s in sent_to(MYCHAN)), 8, "post2")
        check(ok, "second contest published")
        M.push(upd_cb(111, "cancelq:2"))
        wait(lambda: any("متأكد" in text_of(s) for s in sent_to(111)), 6, "confirm cancel")
        M.push(upd_cb(111, "cancelok:2"))
        ok = wait(lambda: any("اتلغت" in text_of(s) for s in sent_to(MYCHAN)), 8, "cancel notice")
        check(ok, "cancel is announced publicly in the channel")
        st = json.load(open(STATE))
        check(st["contests"]["2"]["status"] == "canceled", "contest 2 status canceled")

        # ---- deadline passes: restart the worker and let it draw --------
        st["contests"]["1"]["ends_at"] = int(time.time()) - 20 * 60
        json.dump(st, open(STATE, "w"), ensure_ascii=False)
        bot.terminate()
        bot.wait(timeout=10)
        before = len(M.sent)
        bot = start_bot()
        ok = wait(lambda: any("نتيجة مسابقة" in text_of(s) for s in sent_to(MYCHAN, since=before)), 25, "draw")
        check(ok, "draw published at the deadline")
        res = [s for s in sent_to(MYCHAN, since=before) if "نتيجة مسابقة" in text_of(s)][-1]
        rt = text_of(res)
        check("اتأخر" in rt and "دقيقة" in rt, "late draw says it was late instead of pretending")
        check(nonce in rt, "nonce revealed in the result post")
        check(len(M.docs) >= 1, "ticket list published as a file")

        st = json.load(open(STATE))
        c = st["contests"]["1"]
        check(c["status"] == "drawn", "contest marked drawn")
        check(len(c["winners"]) == 2, "two winners drawn", len(c["winners"]))
        # reproduce the draw independently
        rows = []
        for p in c["participants"]:
            for k in range(1, (p.get("tickets") or 1) + 1):
                rows.append((hashlib.sha256(("%s:%s:%s:%s" % (c["cid"], c["nonce"], p["id"], k)).encode()).hexdigest(),
                             p["id"]))
        rows.sort()
        expect = []
        for _t, _u in rows:
            if _u not in expect:
                expect.append(_u)
        check([w["id"] for w in c["winners"]] == expect[:2], "winners reproducible from nonce + tickets")
        u333 = [p for p in c["participants"] if p["id"] == 333][0]
        check(u333.get("tickets") == 2, "inviter got a second ticket in the draw", u333.get("tickets"))
        check(len(rows) == 5, "5 tickets for 4 participants", len(rows))
        body = "\n".join("%s %s" % (t, u) for t, u in rows).encode()
        check(hashlib.sha256(body).hexdigest() == c["tickets_hash"], "ticket-file hash matches published hash")
        for w in c["winners"]:
            check(any("مبروك" in text_of(s) and s["params"].get("chat_id") == w["id"] for s in M.sent),
                  "winner %s got a DM" % w["id"])

        # ---- verification command ---------------------------------------
        wid = c["winners"][0]["id"]
        M.push(upd_cb(wid, "menu:verify"))
        wait(lambda: any("رقم المسابقة" in text_of(s) for s in sent_to(wid)), 6, "verify ask")
        M.push(upd_msg(wid, "1"))
        ok = wait(lambda: any("عدد تذاكرك" in text_of(s) and "من الفايزين" in text_of(s) for s in sent_to(wid)), 8, "verify")
        check(ok, "a participant can verify their own ticket and win")

        # ---- reminder + 24h retention after a restart -------------------
        st = json.load(open(STATE))
        st["contests"]["1"]["drawn_at"] = int(time.time()) - 25 * 3600
        c2 = st["contests"]["2"]
        c2["status"] = "open"
        c2["ends_at"] = int(time.time()) + 1800
        c2["reminded"] = False
        json.dump(st, open(STATE, "w"), ensure_ascii=False)
        bot.terminate()
        bot.wait(timeout=10)
        before = len(M.sent)
        bot = start_bot()
        ok = wait(lambda: any("فاضل ساعة" in text_of(s) for s in sent_to(MYCHAN, since=before)), 20, "reminder")
        check(ok, "last-hour reminder posted in the channel")
        ok = wait(lambda: any("صافي الزيادة" in text_of(s) for s in sent_to(111)), 25, "retention")
        check(ok, "owner gets the 24h retention report")
        st = json.load(open(STATE))
        r = st["contests"]["1"].get("retention") or {}
        check(r.get("total") == 4 and r.get("stayed") == 4, "retention counted 4/4 stayed", r)

        # ---- weekly repeat ----------------------------------------------
        M.push(upd_cb(111, "repeat:1"))
        ok = wait(lambda: any("هعمل نسخة جديدة" in text_of(s) for s in sent_to(111)), 8, "repeat toggle")
        check(ok, "owner can turn on weekly repeat")
        st = json.load(open(STATE))
        check(st["contests"]["1"].get("repeat_weekly") is True, "weekly repeat flag stored")
    finally:
        try:
            bot.terminate()
            bot.wait(timeout=10)
        except Exception:
            bot.kill()
        srv.shutdown()

    print()
    print("FAILURES: %d" % len(FAILS))
    for f in FAILS:
        print(" -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
