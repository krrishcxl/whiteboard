"""What could go wrong with PostgreSQL: odd characters, sorting, people working at once, slow waits, and two servers."""
import asyncio, glob, json, os, re, socket, stat, subprocess, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
import requests, websockets
import harness as cdp

P = 25699
B = f"http://127.0.0.1:{P}/api/v1"
def ok(n, c, i=""): print("PASS" if c else "FAIL", n, "" if c else str(i)[:500], flush=True)

tmp = tempfile.TemporaryDirectory(prefix="wb-test-")
# Sorts like a dictionary, as many servers are set up to. Our own order must not depend on it
db = cdp.new_db("TEMPLATE template0 LOCALE_PROVIDER icu ICU_LOCALE 'en-US'")
env = {**cdp.env(db, tmp.name + "/data"), "ALLOW_SIGNUP": "true", "AI_ENABLED": "true", "BACKUP_KEEP": "0", "SECRET_KEY": "x" * 40}
cdp.mkusers(db)
cdp.sql("UPDATE users SET is_admin = 1 WHERE username = 'agent'", db=db)
q = lambda s, *a: cdp.sql(s, *a, db=db)
SLOW = """
import asyncio, server.routers.draw as D, server.routers.ws as W
find_user = W.user_for_token
async def slow_user(*a):
    await asyncio.sleep(.15); return await find_user(*a)
W.user_for_token = slow_user
async def slow(prompt, max_out=0):
    await asyncio.sleep(3); return "ok", [], (1, 1)
D.generate = slow
"""


def create(eid, **data): return {"type": "element.create", "payload": {"element_id": eid, "type": "text", "data": data}}
def delete(*ids): return {"type": "element.delete", "payload": {"element_ids": list(ids)}}


def app_tests():
    H = {u: {"Authorization": "Bearer " + cdp.login_token(f"http://127.0.0.1:{P}", u)} for u in ("tester", "owner", "agent")}
    def api(m, path, u="owner", **k): return requests.request(m, B + path, headers=H[u], timeout=20, **k)
    def board(u="owner", **k): return api("POST", "/whiteboards", u, json={"title": "B", **k}).json()
    post = lambda b, evs, u="owner": requests.post(f"{B}/whiteboards/{b}/events", headers={**H[u], "Content-Type": "application/json"}, data=json.dumps({"events": evs}))
    titles = lambda **k: [w["title"] for w in api("GET", "/whiteboards", params={"per_page": 100, **k}).json()["data"]]

    # sorting and search, on a database that sorts like a dictionary
    ok("the test database does sort like a dictionary", q("SELECT 'apple' < 'ZEBRA'") == [(True,)])
    for title in ("apple", "ZEBRA", "50% off", "a_b", "back\\slash", "日本"): board(title=title)
    ok("titles sort by character code", titles(sort="title:asc") == ["50% off", "ZEBRA", "a_b", "apple", "back\\slash", "日本"], titles(sort="title:asc"))
    ok("search ignores case", titles(q="zeb") == ["ZEBRA"] and titles(q="APP") == ["apple"])
    ok("and takes % _ \\ as they are", [titles(q=x) for x in ("%", "_", "\\", "日")] == [["50% off"], ["a_b"], ["back\\slash"], ["日本"]])
    adm = lambda what, x: api("GET", f"/admin/{what}", "agent", params={"q": x}).json()["data"]
    ok("so does the site admin's", [x["title"] for x in adm("boards", "zEb")] == ["ZEBRA"] and [x["username"] for x in adm("users", "TEST")] == ["tester"])
    q("INSERT INTO events (id, whiteboard_id, seq, ts, client_id, type, payload) VALUES ('t1','wb_t',1,'2026-01-01T00:00:00+00:00','x','canvas.pan','{}'), ('t2','wb_t',2,'2026-01-01T00:00:00.500000+00:00','x','canvas.pan','{}')")
    ok("times compare in order", q("SELECT id FROM events WHERE whiteboard_id = 'wb_t' AND ts > '2026-01-01T00:00:00+00:00'") == [("t2",)])

    # NUL characters, which PostgreSQL cannot store
    b = board(visibility="link-shared"); wid = b["id"]
    got = {
        "title": api("POST", "/whiteboards", json={"title": "a\0b"}), "slug": api("POST", "/whiteboards", json={"title": "a", "slug": "a\0b"}),
        "rename": api("PATCH", f"/whiteboards/{wid}", json={"title": "a\0b"}), "comment": api("POST", f"/whiteboards/{wid}/comments", json={"x": 1, "y": 1, "body": "a\0b"}),
        "search": api("GET", "/whiteboards", params={"q": "a\0b"}), "filter": api("GET", f"/whiteboards/{wid}/events", params={"types": "a\0b"}),
        "address": api("GET", "/whiteboards/a%00b"), "event title": post(wid, [{"type": "whiteboard.update", "payload": {"title": "a\0b"}}]),
        "sign-in": requests.post(B + "/auth/token", json={"username": "a\0b", "password": cdp.PW}),
    }
    ok("NUL is refused politely everywhere", {k: r.status_code for k, r in got.items()} == dict.fromkeys(got, 422), {k: (r.status_code, r.text[:80]) for k, r in got.items()})
    ok("and says why", "NUL" in got["title"].text and "error" in got["search"].json())

    # events that PostgreSQL cannot read as JSON are still stored, shown, and checked when deleting
    odd = [create("nul\0id", text="a\0b"), create('quo"te', text="x"), create("half\ud800", text="\ud83d"), create("nan", x=float("nan")), create("plain", element_id="mine"), {"type": "element.create", "payload": {"element_id": ["list"], "data": {"element_id": "plain"}}}]
    r = post(wid, odd[:2]); ok("events with a NUL are stored", r.status_code == 201, r.text)
    for i, ev in enumerate(odd[2:]):
        q("INSERT INTO events (id, whiteboard_id, seq, ts, client_id, type, payload) VALUES (%s, %s, %s, 't', %s, 'element.create', %s)", f"odd{i}", wid, 90 + i, b["owner_id"], json.dumps(ev["payload"]))
    raw = api("GET", f"/whiteboards/{wid}/events", params={"types": "element.create", "limit": 1}).json()["events"][0]
    ok("and come back as they were", raw["payload"] == odd[0]["payload"], raw)
    post(wid, [create("mine", text="t"), create('my"own', text="t")], "tester")
    ok("others cannot delete the owner's", [post(wid, [delete(i)], "tester").status_code for i in ("nul\0id", 'quo"te', "half\ud800", "nan", "plain")] == [403] * 5)
    ok("nor hide one among their own", post(wid, [delete("mine", "nul\0id")], "tester").status_code == 403)
    ok("but can delete their own", [post(wid, [delete(i)], "tester").status_code for i in ("mine", 'my"own', "no such")] == [201] * 3)

    # failed statements leave the connection usable
    s1 = api("POST", "/whiteboards", json={"title": "s", "slug": "same"}); s2 = [api("POST", "/whiteboards", json={"title": "s", "slug": "same"}).status_code for _ in range(12)]
    ok("a link name is used once", s1.status_code == 201 and s2 == [409] * 12, s2)
    ok("also when renaming", api("PATCH", f"/whiteboards/{wid}", json={"slug": "same"}).status_code == 409 and api("GET", f"/whiteboards/{wid}").json()["slug"] == b["slug"])
    with ThreadPoolExecutor(5) as pool:
        r = list(pool.map(lambda _: requests.post(B + "/auth/signup", json={"username": "twin", "password": cdp.PW}).status_code, range(5)))
    ok("one of five gets a username asked for at once", sorted(r) == [201, 400, 400, 400, 400] and q("SELECT COUNT(*) FROM users WHERE username = 'twin'") == [(1,)], r)

    # two people drawing at once, over http and live connections
    two = board(visibility="link-shared")["id"]
    async def live(u, n):
        async with websockets.connect(f"ws://127.0.0.1:{P}/api/v1/whiteboards/{two}/ws", additional_headers=H[u]) as w:
            await w.send('{"type":"subscribe","since_seq":0}'); seqs = []
            for i in range(n): await w.send(json.dumps({"type": "events", "events": [create(f"w{u}{i}"), create(f"v{u}{i}")]}))
            while len(seqs) < 4 * n + 60:
                m = json.loads(await asyncio.wait_for(w.recv(), 20))
                if m["type"] == "event": seqs.append(m["event"]["seq"])
            return seqs
    async def both():
        web = [asyncio.to_thread(lambda u=u: [post(two, [create(f"h{u}{i}")], u).status_code for i in range(30)]) for u in ("owner", "tester")]
        return await asyncio.gather(live("owner", 30), live("tester", 30), *web)
    a, c, h1, h2 = asyncio.run(both()); want = list(range(1, 181))
    ok("two people drawing at once lose nothing", h1 == h2 == [201] * 30 and [s for s, in q("SELECT seq FROM events WHERE whiteboard_id = %s ORDER BY seq", two)] == want)
    ok("and both see all of it in order", a == c == want, (len(a), len(c)))
    async def just_opened():
        async with websockets.connect(f"ws://127.0.0.1:{P}/api/v1/whiteboards/{two}/ws", additional_headers=H["owner"]) as w:
            r = await asyncio.to_thread(api, "POST", f"/whiteboards/{two}/comments", json={"x": 1, "y": 1, "body": "hi"})
            await w.send('{"type":"subscribe","since_seq":999}')
            try: return r.status_code, json.loads(await asyncio.wait_for(w.recv(), 3))["type"]
            except TimeoutError: return r.status_code, "nothing"
    r = asyncio.run(just_opened()); ok("a comment made just as a board opens is heard of", r == (201, "comments.changed"), r)
    ok("numbers reach the API as numbers", isinstance(api("GET", "/admin/boards", "agent").json()["data"][0]["image_bytes"], int))

    # slow things must not use up the ten connections everyone shares
    def quick(): t = time.time(); return api("GET", "/whiteboards").status_code == 200 and time.time() - t < 1.5
    mine = board("agent")["id"]
    with ThreadPoolExecutor(15) as pool:
        jobs = [pool.submit(lambda: api("POST", f"/whiteboards/{mine}/draw", "agent", json={"prompt": "hi"}).status_code) for _ in range(15)]
        time.sleep(1.5); ok("15 people waiting for the AI do not stop others", quick() and not any(j.done() for j in jobs))
        ok("and all get an answer", [j.result() for j in jobs] == [200] * 15)
    conns = []
    for _ in range(15):
        s = socket.create_connection(("127.0.0.1", P)); conns.append(s)
        s.sendall((f"POST /api/v1/whiteboards/{wid}/images HTTP/1.1\r\nHost: 127.0.0.1:{P}\r\nAuthorization: {H['owner']['Authorization']}\r\nContent-Length: 90000\r\n\r\n").encode() + b"x" * 1000)
    time.sleep(1); ok("nor do 15 slow uploads", quick())
    for s in conns: s.close()
    busy = lambda: q("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database() AND state LIKE 'idle in%'")[0][0]
    for _ in range(50):
        if not busy(): break
        time.sleep(.1)
    ok("no transaction is left open", busy() == 0)


def lock_tests():
    """The server keeps a lock in the database, on a connection of its own."""
    db = cdp.new_db(); e = {**env, "DATABASE_URL": db, "DATA_DIR": tmp.name + "/lock"}
    fast = "import server.database as D; D._LOCK_CHECK = .5; D._LOCK_WAIT = 2"
    kill = "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND application_name = 'drawl-lock'"
    held = "SELECT COUNT(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database WHERE d.datname = current_database() AND locktype = 'advisory'"
    with cdp.server(P + 1, e, fast) as p:
        r = subprocess.run([cdp.PYTHON, "-W", "ignore", "-c", fast + f"\nimport uvicorn; uvicorn.run('server.main:app', port={P + 2})"], cwd=cdp.ROOT, env=e, capture_output=True, text=True, timeout=40)
        ok("a second server refuses to start", r.returncode != 0 and "Another server is already using" in r.stdout + r.stderr, r.stderr[-300:])
        cdp.sql(kill, db=db); cdp.wait(lambda: p.said().index("Reconnected"))
        ok("a server that loses the lock takes it again", p.poll() is None and cdp.sql(held, db=db) == [(1,)], p.said())
        import psycopg
        with psycopg.connect(db, autocommit=True) as other:
            other.execute(kill)
            while not other.execute("SELECT pg_try_advisory_lock(%s)", (0x447261776C,)).fetchone()[0]: other.execute(kill)
            p.wait(25); ok("and stops if another server has it", "Stopping" in p.said(), p.said())


def setting_tests():
    def start(**k):
        r = subprocess.run([cdp.PYTHON, "-W", "ignore", "-m", "server.admin", k.pop("cmd", "list-users")], cwd=cdp.ROOT, env={**env, **k}, capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr
    rc, o = start(DATABASE_URL=""); ok("without DATABASE_URL it says what to set", rc != 0 and "Set DATABASE_URL" in o and "Traceback" not in o, o)
    rc, o = start(DATABASE_URL="postgresql://drawl:se%cret@h/db"); ok("a bad address does not show the password", rc != 0 and "percent-encoded" in o and "cret" not in o, o)
    # stand-ins for pg_dump: one that writes down how it was called, and one that fails
    for name, script in (("spy", 'echo "$@" > "$SPY"; env | grep -c "^PGPASSWORD=." >> "$SPY"'), ("bad", 'echo "no such server" >&2; exit 1')):
        os.makedirs(f"{tmp.name}/{name}"); f = f"{tmp.name}/{name}/pg_dump"
        with open(f, "w") as fh: fh.write("#!/bin/sh\n" + script + "\n")
        os.chmod(f, 0o700)
    where = {"DATA_DIR": tmp.name + "/b", "SPY": tmp.name + "/said", "cmd": "backup"}
    rc, o = start(PATH=f"{tmp.name}/spy:{env['PATH']}", **where); said = open(tmp.name + "/said").read()
    secret = db.split("//")[1].split("@")[0].split(":")[1]
    ok("the password is not in pg_dump's command", rc == 0 and said.endswith("\n1\n") and secret not in said and "--format=custom" in said, o)
    rc, o = start(PATH=f"{tmp.name}/bad:{env['PATH']}", **where); files = glob.glob(tmp.name + "/b/backups/*")
    ok("a failed backup says so and leaves nothing half made", rc != 0 and "no such server" in o and "Traceback" not in o and len(files) == 1 and stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600, (o, files))


failed = []
def guard(f):
    try: f()
    except BaseException as exc: import traceback; traceback.print_exc(); failed.append(exc)
side = [threading.Thread(target=guard, args=(f,)) for f in (lock_tests, setting_tests)]
for s in side: s.start()
def app():
    with cdp.server(P, env, SLOW) as p:
        app_tests()
        # the slow uploads that hung up are logged too, as ClientDisconnect
        bad = re.findall(r"^(?:[\w.]+(?:Error|Exception|Timeout)\b.*|.*rolling back.*)", p.said(), re.M); ok("no errors in the server's log", not bad, bad)
guard(app)
for s in side: s.join()
if failed: raise SystemExit(f"Error: {failed[0]!r}")
