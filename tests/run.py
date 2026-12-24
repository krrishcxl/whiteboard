"""Run the test sets: python tests/run.py [set ...]

They need a PostgreSQL server (TEST_DATABASE_URL; see Tests in the README). Each set makes its own
database there and drops it afterwards.

Each set starts its own server and headless Chrome. Sets run side by side, except `speed`,
which runs alone afterwards so its timings are fair. Output goes to tests/output/<set>.txt,
with screenshots beside it. Exits with 1 if any check fails or a set stops early.
"""
import os, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SETS = ("auth edit snap grid home delb touch roles mail talk admin aiperm image oidc saves api export fill flagon flagoff agent billing planui pg pgcopy speed").split()
OUT = Path(os.environ.get("TEST_OUTPUT") or HERE / "output")
PYTHON = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").exists() else sys.executable
# Never the settings in .env: no real keys, accounts or email
ENV = {**os.environ, "WB_SKIP_DOTENV": "1", "SECRET_KEY": "", "TEST_OUTPUT": str(OUT), "PYTHONDONTWRITEBYTECODE": "1"}


def run_set(name):
    t = time.time()
    with open(OUT / f"{name}.txt", "w") as log:
        code = subprocess.run([PYTHON, "-W", "ignore", str(HERE / f"{name}.py")], cwd=ROOT, env=ENV, stdout=log, stderr=subprocess.STDOUT, timeout=900).returncode
    text = (OUT / f"{name}.txt").read_text(errors="replace")
    passed, failed = len(re.findall(r"^PASS", text, re.M)), re.findall(r"^FAIL.*", text, re.M)
    crash = [l for l in text.splitlines() if re.match(r"^([A-Za-z_.]*(Error|Exception)|ERROR)\b", l)] if code else []
    return name, passed, failed, code, crash, time.time() - t


def main():
    chosen = sys.argv[1:] or list(SETS)
    unknown = [s for s in chosen if s not in SETS]
    if unknown:
        sys.exit(f"Unknown sets: {' '.join(unknown)}. Choose from: {' '.join(SETS)}")
    OUT.mkdir(parents=True, exist_ok=True)
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(ROOT / "frontend" / "app.js")], check=True)
    together = [s for s in chosen if s != "speed"]
    with ThreadPoolExecutor(int(os.environ.get("TEST_JOBS") or 5)) as pool:
        results = list(pool.map(run_set, together))
    if "speed" in chosen:
        results.append(run_set("speed"))
    bad = 0
    for name, passed, failed, code, crash, secs in results:
        ok = not failed and code == 0 and passed
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name:8} {passed:4} passed {len(failed):3} failed  {secs:5.0f}s")
        for line in failed + crash:
            print("       " + line[:300])
        if code and not crash:
            print(f"       stopped with exit code {code}: see {OUT / (name + '.txt')}")
    total = sum(r[1] for r in results)
    print(f"\n{total} checks passed" + (f", {bad} set{'s' if bad != 1 else ''} failed" if bad else ", all sets ok"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
