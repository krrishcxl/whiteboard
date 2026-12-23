"""Plans, AI chat limits and Stripe's notifications."""
import os, sys, tempfile, asyncio, sqlite3, json, time, hmac, hashlib
from datetime import datetime, timedelta, timezone
d = tempfile.mkdtemp(prefix="wb-test-"); __import__("atexit").register(__import__("shutil").rmtree, d, True)
os.environ["WB_SKIP_DOTENV"] = "1"
SECRET = "whsec_test_secret"
os.environ.update(AI_ENABLED="true", DATABASE_PATH=d + "/a.db", BACKUP_KEEP="0", SECRET_KEY="x" * 40,
                  STRIPE_WEBHOOK_SECRET=SECRET, STRIPE_PRO_PRODUCT="prod_pro", STRIPE_TEAM_PRODUCT="prod_team",
                  STRIPE_LINK_PRO_MONTHLY="https://buy.stripe.com/test_pm", STRIPE_LINK_TEAM_YEARLY="https://buy.stripe.com/test_ty?x=1",
                  STRIPE_PORTAL_URL="https://billing.stripe.com/p/login/test_x", AI_MONTHLY_BUDGET="1")
W = str(__import__("pathlib").Path(__file__).resolve().parent.parent); sys.path.insert(0, W); os.chdir(W)
# an account from before plans existed
c = sqlite3.connect(d + "/a.db")
c.execute("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, token_version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)")
c.execute("INSERT INTO users VALUES ('usr_old','oldtimer','',0,'2026-01-01')"); c.commit(); c.close()
from fastapi.testclient import TestClient
import server.main as M, server.routers.draw as D, server.routers.billing as BL, server.ai as AI, aiosqlite
from server.auth import create_user, create_user_for_identity, link_identity
from server.oidc import Identity
from server.models import ChatTurn

P = [0, 0]
def ok(n, c, i=""): P[0] += bool(c); P[1] += 1; print("PASS" if c else "FAIL", n, "" if c else str(i)[:400], flush=True)
def q(sql, *a):
    k = sqlite3.connect(d + "/a.db"); r = k.execute(sql, a).fetchall(); k.commit(); k.close(); return r

seen = {}; answer = {"used": (100, 50), "err": None}
async def fake(prompt, max_out=0):
    seen["p"], seen["max_out"] = str(prompt), max_out
    if answer["err"]: raise answer["err"]
    return "ok", [], answer["used"]
D.generate = fake

subs = {}
async def fetch(sub_id):
    if subs.get("fail"): raise RuntimeError("Stripe is down")
    return subs.get(sub_id)
BL.fetch_subscription = fetch

def sign(body, t=None, secret=SECRET):
    t = int(t or time.time()); s = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={s}"
def sub(sid, product, status="active", qty=1, days=30):
    end = int(time.time() + days * 86400)
    return {"id": sid, "status": status, "customer": "cus_1", "items": {"data": [{"price": {"product": product}, "quantity": qty, "current_period_end": end}]}}

with TestClient(M.app, raise_server_exceptions=False) as t:
    ok("old accounts start on Free", q("SELECT plan, plan_seats FROM users WHERE id='usr_old'") == [("free", 1)])
    async def mk():
        async with aiosqlite.connect(d + "/a.db") as db:
            db.row_factory = aiosqlite.Row
            for n in ("fran", "tina", "erin", "boss", "paula"): await create_user(n, "test-password-1", db)
            await db.execute("UPDATE users SET can_use_ai=1"); await db.execute("UPDATE users SET is_admin=1 WHERE username='boss'"); await db.commit()
    asyncio.run(mk())
    H = {n: {"Authorization": "Bearer " + t.post("/api/v1/auth/token", json={"username": n, "password": "test-password-1"}).json()["token"]} for n in ("fran", "tina", "erin", "boss", "paula")}
    t.cookies.clear()
    ids = {n: t.get("/api/v1/auth/me", headers=H[n]).json()["user"]["id"] for n in H}
    board = {n: t.post("/api/v1/whiteboards", headers=H[n], json={"title": "B"}).json()["id"] for n in H}
    draw = lambda n, **k: t.post(f"/api/v1/whiteboards/{board[n]}/draw", headers=H[n], json={"prompt": "draw a cat", **k})
    bill = lambda n: t.get("/api/v1/billing", headers=H[n]).json()

    # who gets the AI chat without asking an admin
    ai_of = lambda name: q("SELECT can_use_ai FROM users WHERE username=?", name)[0][0]
    async def google():
        async with aiosqlite.connect(d + "/a.db") as db:
            db.row_factory = aiosqlite.Row
            await create_user_for_identity(Identity("https://accounts.google.com", "g1", "gina@gmail.com", "gmail.com", "Gina"), db)
            await create_user_for_identity(Identity("https://idp.example", "x1", None, None, "Nomail"), db)
            for n in ("pam", "bob"): await create_user(n, "test-password-1", db)
            await db.execute("UPDATE users SET can_use_ai=0, ai_blocked=1 WHERE username='bob'")
            for n, sub in (("pam", "g2"), ("bob", "g3")):
                uid = (await (await db.execute("SELECT id FROM users WHERE username=?", (n,))).fetchone())[0]
                await link_identity(uid, Identity("https://accounts.google.com", sub, f"{n}@gmail.com", "gmail.com", n), db)
            await db.commit()
    asyncio.run(google())
    ok("signing up with Google gives the AI chat", ai_of("gina") == 1)
    ok("but not without a verified email", ai_of("nomail") == 0)
    ok("linking Google to a password account gives it", ai_of("pam") == 1)
    ok("unless an admin took it away", ai_of("bob") == 0)
    k = sqlite3.connect(d + "/a.db"); k.execute("UPDATE users SET can_use_ai=0 WHERE username='pam'"); k.commit(); k.close()

    b = bill("fran")
    ok("starts on Free with 30 chats", b["plan"] == "free" and b["usage"]["chat_limit"] == 30 and b["usage"]["chats"] == 0, b)
    ok("payment links carry the account", b["links"].get("pro_monthly") == f"https://buy.stripe.com/test_pm?client_reference_id={ids['fran']}"
       and b["links"].get("team_yearly") == f"https://buy.stripe.com/test_ty?x=1&client_reference_id={ids['fran']}" and "pro_yearly" not in b["links"], b["links"])
    ok("and the place to manage it", b["portal_url"] == "https://billing.stripe.com/p/login/test_x")
    ok("billing needs sign-in", t.get("/api/v1/billing").status_code == 401)

    r = draw("fran"); ok("a chat reports what is left", r.status_code == 200 and r.json()["usage"]["chats"] == 1 and r.json()["usage"]["tokens"] == 150, r.text)
    ok("free answers are capped at 4,000 tokens", seen["max_out"] == 4000)
    for _ in range(29): draw("fran")
    r = draw("fran"); e = r.json().get("error", {})
    ok("the 31st chat is refused", r.status_code == 429 and e.get("code") == "AI_LIMIT" and "all 30 AI chats" in e.get("message", "") and e["details"]["usage"]["chats"] == 30, r.text)
    ok("and was not counted", bill("fran")["usage"]["chats"] == 30 and q("SELECT chats FROM ai_usage WHERE user_id=?", ids["fran"]) == [(30,)])

    answer["used"] = (100_000, 60_000); draw("tina"); answer["used"] = (100, 50)
    r = draw("tina"); ok("the token allowance also stops chats", r.status_code == 429 and "allowance" in r.json()["error"]["message"], r.text)

    # a big board is trimmed to fit
    evs = [{"type": "element.create", "payload": {"element_id": f"e{i}", "type": "text", "data": {"x": i, "y": 0, "content": "word " * 60}}} for i in range(300)]
    t.post(f"/api/v1/whiteboards/{board['erin']}/events", headers=H["erin"], json={"events": evs})
    hist = [{"role": "user" if i % 2 == 0 else "assistant", "text": "x" * 1500} for i in range(10)]
    r = draw("erin", history=hist)
    room = 8000 * 3.5 - len(AI._SYSTEM)
    ok("a big board is trimmed to the free input limit", r.status_code == 200 and len(seen["p"]) <= room and "Latest message: draw a cat" in seen["p"]
       and "Conversation so far" in seen["p"] and seen["p"].count("assistant: ") <= 1, (len(seen["p"]), room))
    small = AI.build_prompt("hi", {}, None, [ChatTurn(role="user", text="earlier")], max_tokens=8000)
    ok("a small one is sent whole", "user: earlier" in small and "Current board: 0 elements" in small)

    answer["err"] = AI.AIError("The drawing was too large to finish.", used=(5000, 4000)); before = bill("erin")["usage"]
    r = draw("erin"); after = bill("erin")["usage"]
    ok("a cut-off answer still counts its tokens", r.status_code == 502 and after["chats"] == before["chats"] + 1 and after["tokens"] == before["tokens"] + 9000, (before, after))
    answer["err"] = AI.AIError("The AI request failed. Try again."); r = draw("erin")
    ok("a request that never reached the model is given back", r.status_code == 502 and bill("erin")["usage"]["chats"] == after["chats"])
    answer["err"] = None

    for _ in range(35): r = draw("boss")
    b = bill("boss")
    ok("site admins have no limit", r.status_code == 200 and b["usage"]["unlimited"] and b["usage"]["chats"] == 35 and seen["max_out"] == 32000, b)

    # site admin sets plans
    A = lambda m, p, **k: t.request(m, "/api/v1/admin" + p, headers=H["boss"], **k)
    future = (datetime.now(timezone.utc) + timedelta(days=180)).date().isoformat()
    r = A("PATCH", f"/users/{ids['fran']}", json={"plan": "pro", "plan_until": future})
    ok("an admin gives Pro until a date", r.status_code == 200 and r.json()["plan"] == "pro" and r.json()["plan_until"].startswith(future), r.text)
    b = bill("fran"); ok("which raises the limit", b["plan"] == "pro" and b["usage"]["chat_limit"] == 100 and draw("fran").status_code == 200, b)
    ok("pro answers may be longer", seen["max_out"] == 16000)
    ok("people are listed with plan and chats", {u["username"]: (u["plan"], u["ai_chats"]) for u in A("GET", "/users").json()["data"]}["fran"] == ("pro", 31))
    q("UPDATE users SET plan_until='2020-01-01T00:00:00+00:00' WHERE id=?", ids["fran"])
    ok("a plan past its end is Free", bill("fran")["plan"] == "free" and draw("fran").status_code == 429)
    ok("dates must be dates", A("PATCH", f"/users/{ids['fran']}", json={"plan": "pro", "plan_until": "soon"}).status_code == 400)
    ok("only admins set plans", t.patch(f"/api/v1/admin/users/{ids['fran']}", headers=H["tina"], json={"plan": "team"}).status_code == 403)
    ok("and it is in the activity log", any(r["action"] == "user.plan" and r["actor_name"] == "boss" for r in A("GET", "/log").json()["data"]))

    # Stripe
    def hook(ev, sig=None, raw=None):
        body = raw or json.dumps(ev).encode()
        return t.post("/api/v1/billing/stripe", content=body, headers={"Stripe-Signature": sig or sign(body), "Content-Type": "application/json"})
    plan_of = lambda n: q("SELECT plan, plan_seats, stripe_customer, stripe_subscription FROM users WHERE id=?", ids[n])[0]
    paid = {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {"client_reference_id": ids["paula"], "customer": "cus_1", "subscription": "sub_1"}}}
    ok("unsigned notifications are refused", hook(paid, sig="t=1,v1=00").status_code == 400 and plan_of("paula")[0] == "free")
    ok("so are ones signed with another secret", hook(paid, sig=sign(json.dumps(paid).encode(), secret="whsec_other")).status_code == 400)
    ok("and old ones", hook(paid, sig=sign(json.dumps(paid).encode(), t=time.time() - 3600)).status_code == 400)
    subs["fail"] = True
    ok("if Stripe cannot be read, it is tried again later", hook(paid).status_code == 500 and q("SELECT COUNT(*) FROM stripe_events") == [(0,)] and plan_of("paula")[0] == "free")
    subs["fail"] = False; subs["sub_1"] = sub("sub_1", "prod_pro")
    r = hook(paid); b = bill("paula")
    ok("a finished checkout gives the plan", r.status_code == 200 and plan_of("paula") == ("pro", 1, "cus_1", "sub_1") and b["plan"] == "pro", (r.text, plan_of("paula")))
    end = datetime.fromisoformat(b["plan_until"]); want = datetime.now(timezone.utc) + timedelta(days=33)
    ok("until the period ends, plus 3 days' grace", abs((end - want).total_seconds()) < 120, b["plan_until"])
    ok("and the activity log says Stripe did it", any(r["action"] == "user.plan" and r["actor_name"] == "Stripe" and r["target_name"] == "paula" for r in A("GET", "/log").json()["data"]))
    n_log = len(A("GET", "/log").json()["data"]); q("UPDATE users SET plan='free' WHERE id=?", ids["paula"])
    ok("the same notification twice is handled once", hook(paid).status_code == 200 and plan_of("paula")[0] == "free" and len(A("GET", "/log").json()["data"]) == n_log)
    q("UPDATE users SET plan='pro' WHERE id=?", ids["paula"])

    subs["sub_1"] = sub("sub_1", "prod_team", qty=4)
    hook({"id": "evt_2", "type": "customer.subscription.updated", "data": {"object": {"id": "sub_1", "customer": "cus_1"}}})
    ok("a change to Team with 4 editors", plan_of("paula")[:2] == ("team", 4) and bill("paula")["usage"]["chat_limit"] == 200, plan_of("paula"))
    subs["sub_9"] = sub("sub_9", "prod_other")
    hook({"id": "evt_3", "type": "customer.subscription.created", "data": {"object": {"id": "sub_9", "customer": "cus_1"}}})
    ok("other products are ignored", plan_of("paula")[:2] == ("team", 4))
    ok("unknown customers are ignored", hook({"id": "evt_4", "type": "customer.subscription.updated", "data": {"object": {"id": "sub_1", "customer": "cus_nobody"}}}).status_code == 200)
    subs["sub_1"] = sub("sub_1", "prod_team", status="canceled")
    hook({"id": "evt_5", "type": "customer.subscription.deleted", "data": {"object": {"id": "sub_1", "customer": "cus_1"}}})
    ok("a cancelled subscription returns to Free", plan_of("paula") == ("free", 1, "cus_1", None) and bill("paula")["plan"] == "free")

    A("PATCH", f"/users/{ids['paula']}", json={"plan": "pro", "plan_until": future})
    subs["sub_2"] = sub("sub_2", "prod_pro", status="canceled")
    hook({"id": "evt_6", "type": "customer.subscription.deleted", "data": {"object": {"id": "sub_2", "customer": "cus_1"}}})
    ok("but a plan an admin gave stays", plan_of("paula")[0] == "pro")
    ok("other notifications are accepted and ignored", hook({"id": "evt_7", "type": "invoice.paid", "data": {"object": {}}}).status_code == 200)

    # the site's monthly budget ($1 here)
    ok("admins see the site's AI spending", 0 < bill("boss")["site_spend"] < 1 and bill("boss")["site_budget"] == 1 and bill("tina").get("site_spend") is None, bill("boss"))
    answer["used"] = (0, 100_000); r = draw("paula"); answer["used"] = (100, 50)
    r = draw("paula"); e = r.json().get("error", {})
    ok("reaching it pauses the chat", r.status_code == 503 and e.get("code") == "AI_PAUSED" and "spending limit" in e.get("message", ""), r.text)
    ok("without using a chat", bill("paula")["usage"]["chats"] == 1)
    ok("site admins can still use it", draw("boss").status_code == 200 and bill("boss")["site_spend"] >= 1)
    r = A("PATCH", f"/users/{ids['erin']}", json={"can_use_ai": False})
    ok("removing someone's AI chat blocks it for good", r.json()["can_use_ai"] is False and q("SELECT ai_blocked FROM users WHERE id=?", ids["erin"]) == [(1,)])
    A("PATCH", f"/users/{ids['erin']}", json={"can_use_ai": True})
    ok("and allowing it again lifts that", q("SELECT ai_blocked FROM users WHERE id=?", ids["erin"]) == [(0,)])

    # AI settings from the web page
    import server.routers.admin as AD, server.settings as ST
    from fastapi import HTTPException
    async def check(which, key):
        if key.endswith("bad"): raise HTTPException(400, f"{which} did not accept that key. Nothing was saved.")
    AD.check_key = check
    g = A("GET", "/ai").json()
    ok("admins see the AI settings", g["enabled"] is True and g["model"] == "gpt-4o" and g["budget"] == 1 and g["openai_key"] is None, g)
    ok("only admins", t.get("/api/v1/admin/ai", headers=H["tina"]).status_code == 403)
    r = A("PUT", "/ai", json={"openai_key": "sk-test-bad"})
    ok("a refused key is not saved", r.status_code == 400 and A("GET", "/ai").json()["openai_key"] is None and not ST.PATH.exists(), r.text)
    r = A("PUT", "/ai", json={"openai_key": " sk-test-1234abcd ", "budget": 0})
    g = r.json()
    ok("a key is saved and shown only by its end", g["openai_key"] == "…abcd" and g["openai_key_from"] == "site" and "sk-test" not in r.text and g["ready"], r.text)
    ok("in a file only the server can read", ST.PATH.exists() and oct(ST.PATH.stat().st_mode & 0o777) == "0o600" and json.loads(ST.PATH.read_text())["openai_key"] == "sk-test-1234abcd")
    ok("and not in the database", not any("sk-test" in str(row) for row in q("SELECT * FROM admin_log") + q("SELECT * FROM users")))
    ok("the AI uses it", __import__("server.settings", fromlist=["x"]).key() == "sk-test-1234abcd")
    ok("a budget of 0 lifts the pause", draw("paula").status_code == 200)
    ok("the change is in the activity log", any("…abcd" in (r[0] or "") for r in q("SELECT detail FROM admin_log WHERE action='settings.ai'")), q("SELECT * FROM admin_log WHERE action='settings.ai'"))
    r = A("PUT", "/ai", json={"enabled": False})
    ok("turning the chat off stops it", r.json()["enabled"] is False and draw("paula").status_code == 404 and 'data-chat="off"' in t.get("/").text)
    A("PUT", "/ai", json={"enabled": True, "model": "claude-sonnet-5-5", "price_in": 3, "price_out": 15})
    g = A("GET", "/ai").json()
    ok("a Claude model needs an Anthropic key", g["model"] == "claude-sonnet-5-5" and not g["ready"] and 'data-chat="on"' in t.get("/").text and g["price_out"] == 15, g)
    ok("the settings survive a restart", (ST.load(), ST.model())[1] == "claude-sonnet-5-5")
    r = A("PUT", "/ai", json={"openai_key": "", "model": "gpt-4o"})
    ok("a key set here can be cleared", r.json()["openai_key"] is None and "openai_key" not in json.loads(ST.PATH.read_text()), r.text)
    ok("bad values are refused", A("PUT", "/ai", json={"budget": -5}).status_code == 422)
    ST.save({"budget": None, "price_in": None, "price_out": None})

    BL.STRIPE_WEBHOOK_SECRET = ""
    ok("without Stripe set up, nobody can pay", bill("tina")["links"] == {} and hook({"id": "evt_8", "type": "x"}).status_code == 404)

print(f"\n{P[0]} of {P[1]} passed")
sys.exit(P[0] != P[1])
