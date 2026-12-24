# Working on Drawl (Whiteboard AI)

A collaborative whiteboard for people and AI agents, live at https://drawl.app.
FastAPI and PostgreSQL (psycopg) on the server, vanilla JavaScript in `frontend/`, every change to a board stored
as an event (see `SPEC.md`). `README.md` covers setup, configuration, the API and production in full.

This repository is **public**. Never put account ids, server addresses, keys or personal details in it.
Those live in each machine's private Claude notes (memory), not here.

## Rules

- **No Claude attribution.** Leave "Co-Authored-By: Claude" and "Generated with Claude Code" out of commits and pull requests.
- **Ask before every deploy** to drawl.app, every time. Approval for one deploy does not cover the next.
- **Never print or commit secrets**: `.env`, `settings.json` (AI keys set from Site admin), Google client JSON files,
  `~/.ssh/*.pem`, AWS credentials. Refer to settings by name only. Run `tools/scan_secrets.py` before every commit.
- **Stripe stays in test mode.** Don't create live prices or links, or put live keys anywhere, without asking.
  The owner pastes live keys themselves; never handle a live secret key.
- **AWS is a shared company account** with other production systems. Only create resources named `drawl`,
  never change or delete anything else, and confirm before creating anything.
- **DNS stays at Namecheap.** The owner edits DNS records there; don't propose moving to Route 53.
- New features should fit the event model: add event types rather than changing existing ones.

## Everyday commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # once
docker run -d --name drawl-pg -p 127.0.0.1:5432:5432 -e POSTGRES_USER=drawl -e POSTGRES_DB=drawl -e POSTGRES_PASSWORD=localtest postgres:17-alpine   # once: for running locally and for tests
.venv/bin/python -m uvicorn server.main:app --reload --port 8000      # run locally; settings in .env
python3 tests/run.py                  # every test set (API sets, and browser sets that need Chrome)
python3 tests/run.py billing planui   # just some sets; names are in tests/run.py
```

GitHub Actions runs the whole suite on every push (`.github/workflows/tests.yml`). After pushing, watch it:
`gh run watch $(gh run list --commit $(git rev-parse HEAD) --json databaseId --jq '.[0].databaseId') --exit-status`.

## Making a change

1. Work from an up-to-date `main` (a separate `git worktree` keeps the main checkout free).
2. Add or update tests in `tests/` with the change; UI changes get a browser check and a screenshot in `tests/output/`.
3. When changing `frontend/app.js` or `style.css`, bump the `?v=` number on both in `frontend/index.html`.
4. Update `README.md` when behaviour, settings or the API change.
5. `python3 tests/run.py`, then `git add -A && python tools/scan_secrets.py`, then commit (no attribution) and push to `main`.
6. Watch the GitHub run and fix anything it finds.

Database code:

- A request shares one `Db` (`db: Db = WithDb`). It holds one of ten connections from the first query until `commit()` or
  `release()`: call `release()` before waiting for anything slow.
- Changing a table means changing `SCHEMA` in `server/database.py` and in `tools/drawl_to_postgres.py`, and altering
  databases that already have it (`CREATE TABLE IF NOT EXISTS` does not).

## Deploying (only after the owner says yes)

`tools/deploy.sh` backs up the database, pulls `main` on the server, rebuilds and restarts, and checks that the
row counts are unchanged, the site is healthy, the served files match `main` and the redirects work.
It needs an SSH host alias `drawl` in `~/.ssh/config`:

```
Host drawl
    HostName drawl.app
    User ubuntu
    IdentityFile ~/.ssh/drawl.pem
```

The server's firewall only lets SSH in from approved addresses; a new machine or network needs adding first
(ask the owner). On the server the app lives in `~/whiteboard`, settings in `~/whiteboard/.env`, backups and
AI settings in the `board-data` Docker volume (`/data` in the container). The database is wherever `DATABASE_URL` says.
Restoring is described in README, "Backups".
