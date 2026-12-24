#!/bin/bash
# Deploy main to the production server and check it. Ask the owner before running this.
#
#   tools/deploy.sh                 # uses the SSH host alias "drawl" (see CLAUDE.md)
#   DEPLOY_HOST=other tools/deploy.sh
#   SITE=https://drawl.app tools/deploy.sh
#
# On the server: backs up the database, pulls main (fast-forward only), rebuilds and restarts
# the app, and compares row counts before and after. Here: checks health, that the served
# files match main, and the redirect domains. Stops at the first failing server step.
set -u
HOST=${DEPLOY_HOST:-drawl}
SITE=${SITE:-https://drawl.app}
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
S() { ssh -o ConnectTimeout=10 -o BatchMode=yes "$HOST" "$@"; }

git -C "$ROOT" fetch -q origin
echo "deploying $(git -C "$ROOT" log -1 --oneline origin/main)"

S 'set -e; cd ~/whiteboard
if ! docker compose exec -T app python -c "import psycopg"; then
  echo "This server still runs the SQLite version. Move its data first: see \"Moving from SQLite\" in the README"; exit 1
fi
COUNT="import os, psycopg; c=psycopg.connect(os.environ[\"DATABASE_URL\"]); print(\"; \".join(f\"{t} {c.execute(f\"select count(*) from {t}\").fetchone()[0]}\" for t in (\"whiteboards\",\"events\",\"users\",\"identities\",\"members\",\"comments\",\"images\")))"
echo "before: $(docker compose exec -T app python -c "$COUNT")"
docker compose exec -T app python -m server.admin backup
if [ -n "$(git status --short --untracked-files=no)" ]; then echo "the server has local changes; stopping"; git status --short; exit 1; fi
git pull -q --ff-only && echo "server now at $(git log -1 --oneline)"
docker compose up -d --build --wait --wait-timeout 120 2>&1 | tail -2
echo "after:  $(docker compose exec -T app python -c "$COUNT")"
docker compose ps --format "{{.Service}} {{.Status}}"
docker compose logs app --since 5m | grep -iE "traceback|error" | head -5 || true
echo "logs checked"' || { echo "DEPLOY FAILED on the server"; exit 1; }

fail=0
health=$(curl -s "$SITE/health"); echo "health: $health"; [ "$health" = '{"status":"ok"}' ] || fail=1
for f in app.js style.css; do
  if curl -s "$SITE/static/$f" | cmp -s - <(git -C "$ROOT" show "origin/main:frontend/$f"); then echo "served $f matches main"
  else echo "served $f DIFFERS from main"; fail=1; fi
done
want=$(git -C "$ROOT" show origin/main:frontend/index.html | grep -o '?v=[0-9]*' | sort -u)
got=$(curl -s "$SITE/" | grep -o '?v=[0-9]*' | sort -u)
echo "page version: $got (main has $want)"; [ "$got" = "$want" ] || fail=1
for d in https://drawlboard.com/ https://www.drawl.app/; do
  curl -s -o /dev/null -w "redirect $d -> %{redirect_url}\n" "$d"
done
[ $fail = 0 ] && echo "DEPLOY OK" || { echo "DEPLOY CHECKS FAILED"; exit 1; }
