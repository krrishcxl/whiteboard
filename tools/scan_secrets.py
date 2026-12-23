"""Look for secrets in what is staged for commit. Run before every commit: the repository is public.

    python tools/scan_secrets.py            # checks `git diff --cached`
    SCAN_ENV=/path/to/.env python tools/scan_secrets.py

Flags any value of a KEY / SECRET / TOKEN / PASSWORD / CLIENT_ID setting in .env (and in
settings.json, the AI settings from Site admin) that appears in the staged lines, the usual
shapes of API keys and private keys, and the committer's own email address.
Exits 1 if anything is found, printing only the setting names or patterns, never the values.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip() or ".")
diff = subprocess.run(["git", "diff", "--cached"], capture_output=True, text=True, cwd=ROOT).stdout
added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))

found: list[str] = []
secretish = re.compile(r"KEY|SECRET|CLIENT_ID|TOKEN|PASSWORD", re.I)

env = Path(os.environ.get("SCAN_ENV") or ROOT / ".env")
if env.exists():
    for line in env.read_text().splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            value = value.strip().strip("\"' ")
            if secretish.search(name) and len(value) >= 8 and value in added:
                found.append(f".env {name}")

for path in (ROOT / "settings.json", ROOT / "data" / "settings.json"):
    if path.exists():
        try:
            for name, value in json.loads(path.read_text()).items():
                if isinstance(value, str) and secretish.search(name) and len(value) >= 8 and value in added:
                    found.append(f"settings.json {name}")
        except ValueError:
            pass

patterns = {
    "OpenAI or Stripe secret key": r"\b(sk|rk)_(live|test)_[A-Za-z0-9]{16,}|\bsk-[A-Za-z0-9_-]{16,}",
    "Stripe webhook secret": r"\bwhsec_[A-Za-z0-9]{24,}",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{16,}",
    "Google client secret": "GOC" + r"SPX-\S+",   # split so this file does not match itself
    "Google client id": r"\d{6,}-[a-z0-9]{20,}\.apps\.googleusercontent\.com",
    "GitHub token": r"\bgh[pousr]_\w{20,}",
    "AWS access key": r"\bAKIA[0-9A-Z]{16}\b",
    "private key": r"BEGIN [A-Z ]*PRIVATE KEY",
}
for name, pattern in patterns.items():
    if re.search(pattern, added):
        found.append(name)

email = subprocess.run(["git", "config", "user.email"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
if email and email.lower() in added.lower():
    found.append("your git email address")

print("scan:", ", ".join(found) if found else "clean")
sys.exit(bool(found))
