"""Runs the app and a headless Chrome for a test set, and drives the page over the DevTools protocol.

A test set calls run(test) with `async def test(c)`. The server gets its own new PostgreSQL database with the
accounts tester, agent, owner, other and aaa (password test-password-1), and the browser starts
signed in as tester. Everything temporary is deleted afterwards.
"""
import asyncio, atexit, base64, contextlib, json, os, secrets, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import websockets

ROOT = str(Path(__file__).resolve().parent.parent)
PYTHON = str(Path(ROOT, ".venv", "bin", "python")) if Path(ROOT, ".venv", "bin", "python").exists() else sys.executable
SP = os.environ.get("TEST_OUTPUT") or str(Path(ROOT, "tests", "output"))  # screenshots and downloads
os.makedirs(SP, exist_ok=True)
os.environ["WB_SKIP_DOTENV"] = "1"  # never the settings in .env
CTL = {"port": 8011}
PW = "test-password-1"
# A PostgreSQL server for tests, where this account may create databases. Only ever holds made-up data
PG = os.environ.get("TEST_DATABASE_URL") or "postgresql://drawl:localtest@127.0.0.1:5432/drawl"
if not shutil.which("pg_dump"):  # Homebrew installs the client tools but leaves them off the path
    os.environ["PATH"] += "".join(":" + p for p in ("/opt/homebrew/opt/libpq/bin", "/usr/local/opt/libpq/bin") if os.path.isdir(p))


def sql(query, *args, db=None):
    """Run SQL on this set's database and return the rows as tuples."""
    with psycopg.connect(db or CTL["db"], autocommit=True) as conn:
        cur = conn.execute(query, args or None)
        return cur.fetchall() if cur.description else []


def new_db(options=""):
    """Create an empty database, dropped when this process ends, and return its address."""
    name = "drawl_test_" + secrets.token_hex(6)
    try:
        sql(f"CREATE DATABASE {name} {options}", db=PG)
    except psycopg.OperationalError as exc:
        raise SystemExit(f"Error: the tests need PostgreSQL (see Tests in the README): {exc}")
    atexit.register(sql, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)", db=PG)
    return urlsplit(PG)._replace(path="/" + name).geturl()


def env(db=None, data=None):
    """The environment for a server or command on a database: this set's own, unless given."""
    return {**os.environ, "DATABASE_URL": db or CTL["db"], "DATA_DIR": data or CTL["data"]}


@contextlib.contextmanager
def server(port, environ, before=""):
    """Run the app without a browser. `before` is Python to run in its process first."""
    code = f"import uvicorn\n{before}\nuvicorn.run('server.main:app', host='127.0.0.1', port={port}, log_level='error')"
    with tempfile.TemporaryFile("w+") as log:
        p = subprocess.Popen([PYTHON, "-W", "ignore", "-c", code], cwd=ROOT, env={**environ, "PYTHONUNBUFFERED": "1"}, stdout=log, stderr=subprocess.STDOUT)
        def said():
            log.flush(); return os.pread(log.fileno(), 1 << 20, 0).decode(errors="replace")
        p.said = said
        try:
            answers(p, f"http://127.0.0.1:{port}", said)
            yield p
        finally:
            p.terminate()
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()


def use_port(port):
    """The port this set's server listens on. Each set has its own, so sets can run side by side.

    Keep them below 32768: Linux gives higher ones to outgoing connections, which then block the server.
    """
    CTL["port"] = int(port)


def chrome():
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium"):
        if os.path.exists(p):
            return p
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    raise SystemExit("Chrome not found. Install it or set CHROME to its path.")


def chrome_args(profile):
    args = [chrome(), "--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run"]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.append("--no-sandbox")  # Chrome refuses to run as root otherwise, as in some containers
    return args + ["about:blank"]


def mkusers(db, names=("tester", "agent", "owner", "other", "aaa")):
    """Create the tables and these accounts, in a database that no server has open yet or one that does."""
    code = ("import asyncio\nfrom server.database import init_db, standalone_db\nfrom server.auth import create_user\n"
            "async def m():\n async with standalone_db() as d:\n  await init_db(d)\n"
            "  for n in %r: await create_user(n,%r,d)\n  await d.execute('UPDATE users SET can_use_ai=1')\n  await d.commit()\n"
            "asyncio.run(m())") % (tuple(names), PW)
    subprocess.run([PYTHON, "-W", "ignore", "-c", code], cwd=ROOT, env=env(db, tempfile.gettempdir()), check=True, stdout=subprocess.DEVNULL)


def login_token(base, u="tester"):
    r = urllib.request.Request(base + "/api/v1/auth/token", json.dumps({"username": u, "password": PW}).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r))["token"]


def wait(f, n=30):
    t = time.time()
    while True:
        try:
            return f()
        except Exception:
            if time.time() - t > n:
                raise
            time.sleep(.1)


def answers(p, base, said=lambda: "its message is above"):
    """Wait until the server in process `p` answers. Stops at once if it has ended."""
    def ask():
        if p.poll() is not None:
            raise SystemExit(f"Error: the server stopped before it answered: {said().strip()[-500:]}")
        return urllib.request.urlopen(base + "/health", timeout=5)
    wait(ask)


class Page:
    """A browser tab, driven over the DevTools protocol."""

    def __init__(self, ws):
        self.ws, self.n, self.errs = ws, 0, []

    async def cmd(self, m, **p):
        self.n += 1
        me = self.n
        await self.ws.send(json.dumps({"id": me, "method": m, "params": p}))
        while True:
            r = json.loads(await asyncio.wait_for(self.ws.recv(), 30))
            if r.get("method") == "Runtime.exceptionThrown":
                self.errs.append(r["params"]["exceptionDetails"].get("exception", {}).get("description"))
            if r.get("id") == me:
                assert "error" not in r, (m, r)
                return r["result"]

    async def js(self, x):
        r = await self.cmd("Runtime.evaluate", expression=x, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in r, (x, r)
        return r["result"].get("value")

    async def until(self, x):
        for _ in range(200):
            if await self.js(x):
                return
            await asyncio.sleep(.05)
        raise AssertionError("timeout " + x)

    async def click(self, x, y):
        for t in ("mousePressed", "mouseReleased"):
            await self.cmd("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)

    async def drag(self, a, b):
        await self.cmd("Input.dispatchMouseEvent", type="mousePressed", x=a[0], y=a[1], button="left", clickCount=1)
        for k in range(1, 6):
            await self.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=a[0] + (b[0] - a[0]) * k / 5, y=a[1] + (b[1] - a[1]) * k / 5, button="left", buttons=1)
        await self.cmd("Input.dispatchMouseEvent", type="mouseReleased", x=b[0], y=b[1], button="left", clickCount=1)

    async def center(self, sel):
        return await self.js(f"(r=>[r.x+r.width/2,r.y+r.height/2])(document.querySelector('{sel}').getBoundingClientRect())")

    async def shot(self, name):
        with open(os.path.join(SP, name), "wb") as f:
            f.write(base64.b64decode((await self.cmd("Page.captureScreenshot"))["data"]))

    async def size(self, w, h, mobile):
        await self.cmd("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)


def run(test, host="127.0.0.1"):
    """Start the server and Chrome, run `await test(page)`, then stop both and delete their files."""
    tmp = tempfile.mkdtemp(prefix="wb-test-")
    port, db = CTL["port"], new_db()

    def start():
        CTL["p"] = subprocess.Popen(
            [PYTHON, "-W", "ignore", "-m", "uvicorn", "server.main:app", "--host", host, "--port", str(port), "--log-level", "error"],
            cwd=ROOT, env=env(), stdout=subprocess.DEVNULL)

    def stop():
        CTL["p"].terminate()
        CTL["p"].wait(15)

    CTL.update(start=start, stop=stop, db=db, data=os.path.join(tmp, "data"))
    mkusers(db)
    start()
    profile = os.path.join(tmp, "chrome")
    ch = subprocess.Popen(chrome_args(profile), stderr=subprocess.DEVNULL)

    async def main():
        answers(CTL["p"], f"http://{host}:{port}")
        dev = wait(lambda: open(profile + "/DevToolsActivePort").read().split()[0])
        tgt = wait(lambda: [t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{dev}/json")) if t["type"] == "page"][0])
        async with websockets.connect(tgt["webSocketDebuggerUrl"], max_size=None) as ws:
            c = Page(ws)
            await c.cmd("Runtime.enable")
            await c.cmd("Page.enable")
            if not CTL.get("nologin"):
                await c.cmd("Network.setCookie", name="wb_session", value=login_token(f"http://{host}:{port}"), url=f"http://{host}:{port}", httpOnly=True)
            await test(c)

    try:
        asyncio.run(main())
    finally:
        for p in (ch, CTL["p"]):
            p.terminate()
        for p in (ch, CTL["p"]):
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(tmp, ignore_errors=True)
