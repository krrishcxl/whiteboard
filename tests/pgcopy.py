"""tools/drawl_to_postgres.py: moving a SQLite database from an older Drawl to PostgreSQL. Made-up data only."""
import os, shutil, sqlite3, subprocess, sys, tempfile
from pathlib import Path
import requests
import harness as cdp

P = 25702
B = f"http://127.0.0.1:{P}/api/v1"
def ok(n, c, i=""): print("PASS" if c else "FAIL", n, "" if c else str(i)[:600], flush=True)
tmp = tempfile.TemporaryDirectory(prefix="wb-test-"); D = Path(tmp.name)
os.environ["DATABASE_URL"] = cdp.PG  # server.auth needs one to be imported
sys.path.insert(0, cdp.ROOT)
from server.auth import hash_password

HERE = Path(__file__).resolve().parent
PICTURE = bytes(range(256)) * 40
TEXT = 'tab\there, line\nbreak, \\N \\. back\\slash, "quotes\', हिन्दी 日本語 🎨, odd ends \u2028 \x85 \x1c'
c = sqlite3.connect(D / "old.db"); c.executescript((HERE / "sqlite_schema.sql").read_text())
put = lambda table, *rows: c.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)
put("users", *((f"usr_{n}", n, hash_password(cdp.PW), 0, "2026-01-01T00:00:00+00:00", adm, None, ai, "free", None, 1, None, None, blocked)
               for n, adm, ai, blocked in (("amy", 1, 0, 0), ("bob", 0, 1, 0), ("cat", 0, 0, 1))))
put("whiteboards", ("wb_1", "first", TEXT, "2026-01-01", "2026-01-02", "usr_amy", "private", "viewer", '{"a": 1}', None), ("wb_2", "gone", "Gone", "2026-01-01", "2026-01-01", "usr_bob", "public", "editor", "{}", "2026-01-03"))
put("events", *((f"evt_{i}", "wb_1", i, "2026-01-01T00:00:00+00:00", "usr_amy", "element.create", '{"element_id": "e%d", "type": "text", "data": {"text": "a\\u0000b \\ud83c\\udfa8"}}' % i) for i in range(1, 301)))
put("images", ("img_1", "wb_1", "image/png", PICTURE, "usr_amy", "2026-01-01"), ("img_2", "wb_1", "image/png", b"", "usr_amy", "2026-01-01"))
# made in the same moment, so only the order they were added in tells them apart
put("comments", *((f"cmt_{x}", "wb_1", "cmt_m", 1 / 3, -2e-9, "usr_bob", x + " " + TEXT, "2026-01-01T00:00:00+00:00", None, None, None) for x in "mzaqb"))
put("members", ("wb_1", "usr_bob", "editor", 1, "2026-01-01")); put("visits", ("usr_cat", "wb_1", "2026-01-01"))
put("identities", ("https://issuer.test", "s1", "usr_bob", "bob@example.com", "2026-01-01")); put("invites", ("new@example.com", "2026-01-01"))
put("share_notices", ("wb_1", "usr_bob", "usr_amy", "2026-01-01")); put("stripe_events", ("evt_x", "2026-01-01"))
put("admin_log", (7, "2026-01-01", "usr_amy", "amy", "user.plan", "user", "usr_bob", "bob", "pro")); put("ai_usage", ("usr_bob", "2026-01", 3, 5_000_000_000)); put("ai_spend", ("2026-01", 5_000_000_000, 1))
c.commit(); c.close()


def copy(file, db):
    r = subprocess.run([sys.executable, "-W", "ignore", str(HERE.parent / "tools" / "drawl_to_postgres.py"), str(file), "--psql", f"psql {db}"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def spoiled(name, change):
    shutil.copy(D / "old.db", D / name); k = sqlite3.connect(D / name); k.executescript(change); k.commit(); k.close(); return D / name


def shape(db):
    """Everything about the tables: columns and their kinds, defaults and sorting, keys and indexes."""
    return [cdp.sql(s, db=db) for s in (
        "SELECT table_name, ordinal_position, column_name, data_type, is_nullable, column_default, collation_name, is_identity, identity_generation FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2",
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2",
        "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2")]


db, app = cdp.new_db(), cdp.new_db()
before = (D / "old.db").read_bytes()
rc, out = copy(D / "old.db", db)
ok("the copy succeeds", rc == 0 and "SUCCESS" in out and out.count("  yes") == 14, out)
ok("and leaves the SQLite file as it was", (D / "old.db").read_bytes() == before)
ok("and prints none of the data", not any(x in out for x in ("amy", "example.com", "scrypt", "हिन्दी")))
cdp.mkusers(app, ())
a, b = shape(db), shape(app)
ok("its tables are the ones the app makes", a == b and len({r[0] for r in a[0]}) == 14, [x for p, q in zip(a, b) for x in set(map(str, p)) ^ set(map(str, q))])
rc, out = copy(D / "old.db", db); ok("it will not copy into a database already in use", rc != 0 and "already has Drawl's tables" in out, out)

empty = cdp.new_db()
for name, change, says in (
    ("a column it does not know", "ALTER TABLE users ADD COLUMN surprise TEXT", "surprise"),
    ("a table it does not know", "CREATE TABLE surprise (a)", "surprise"),
    ("an older file, whose accounts would lose the AI chat", "ALTER TABLE users DROP COLUMN can_use_ai", "older Drawl"),
    ("text PostgreSQL cannot store", "UPDATE whiteboards SET title = 'a' || char(0) || 'b'", "NUL"),
    ("a repeated value", "DROP TABLE stripe_events; CREATE TABLE stripe_events (id TEXT, received_at TEXT); INSERT INTO stripe_events VALUES ('x','t'),('x','t')", "nothing was copied"),
):
    rc, out = copy(spoiled("bad.db", change), empty)
    left = cdp.sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public'", db=empty)
    ok(f"stops at {name}, copying nothing", rc != 0 and "STOPPED" in out and says in out and left == [(0,)], (out, left))

# the app on the copied database
q = lambda s: cdp.sql(s, db=db)
with cdp.server(P, {**cdp.env(db, str(D / "data")), "BACKUP_KEEP": "0"}) as p:
    H = {u: {"Authorization": "Bearer " + cdp.login_token(f"http://127.0.0.1:{P}", u)} for u in ("amy", "bob", "cat")}
    ok("old passwords still work", len(H) == 3)
    get = lambda path, u="amy": requests.get(B + path, headers=H[u])
    w = get("/whiteboards/first").json(); s = get("/whiteboards/wb_1/snapshot").json()
    ok("an old board opens as it was", w["title"] == TEXT and w["metadata"] == {"a": 1} and s["seq"] == 300 and len(s["elements"]) == 300 and s["elements"][0]["data"]["text"] == "a\0b 🎨", w)
    ok("with its picture", get("/whiteboards/wb_1/images/img_1").content == PICTURE)
    said = lambda: [x["body"][0] for x in get("/whiteboards/wb_1/comments").json()[0]["comments"]]
    r = requests.post(B + "/whiteboards/wb_1/comments/cmt_m/replies", headers=H["bob"], json={"body": "last"})
    ok("comments keep their order, and new ones follow", r.status_code == 201 and said() == list("mzaqbl"), (r.text, said()))
    r = requests.post(B + "/whiteboards/wb_1/events", headers=H["bob"], json={"events": [{"type": "element.create", "payload": {"element_id": "new"}}]})
    ok("drawing goes on from the last event", r.status_code == 201 and r.json()["accepted"][0]["seq"] == 301, r.text)
    ok("everyone keeps what they may do", q("SELECT username, is_admin, can_use_ai, ai_blocked FROM users ORDER BY username") == [("amy", 1, 0, 0), ("bob", 0, 1, 0), ("cat", 0, 0, 1)] and get("/whiteboards/wb_1", "bob").json()["can_use_agent"] is True)
    r = requests.post(B + "/admin/boards/wb_2/restore", headers=H["amy"])
    ok("the admin log goes on after its last entry", r.status_code == 200 and q("SELECT id, action FROM admin_log ORDER BY id") == [(7, "user.plan"), (8, "board.restore")], r.text)
    ok("no errors in the server's log", "Traceback" not in p.said(), p.said()[-500:])
