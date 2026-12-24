# Whiteboard AI

A collaborative drawing tool for humans and AI agents. Draw with a browser UI, interact via REST/WebSocket, or describe what to draw in plain English from the command line.

---

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Copy and fill in .env
cp .env.example .env

# 3. Start a PostgreSQL database for trying things out (needs Docker), as .env has it
docker run -d --name drawl-pg -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=drawl -e POSTGRES_DB=drawl -e POSTGRES_PASSWORD=localtest postgres:17-alpine

# 4. Create your account (add --claim-boards to take over boards made before accounts existed)
python -m server.admin create-user NAME

# 5. Start the server
uvicorn server.main:app --reload

# 6. Open the browser UI
open http://localhost:8000
```

For the AI drawing CLI:

```bash
# OpenAI (default)
python -m cli.draw "draw a red house with a blue door"

# Anthropic
python -m cli.draw --model claude-opus-4-7 "draw a red house with a blue door"
```

---

## Project Structure

```
whiteboard_ai/
├── server/                  # FastAPI backend
│   ├── main.py              # App entry point, static file serving
│   ├── config.py            # Env-var settings (loads .env)
│   ├── database.py          # PostgreSQL tables, connections and the one-server lock
│   ├── auth.py              # Accounts, passwords, sessions
│   ├── oidc.py              # Sign-in with Google and other providers
│   ├── admin.py             # Command line: accounts and backups
│   ├── backup.py            # Daily database backups
│   ├── settings.py          # AI settings changed from Site admin, kept in DATA_DIR
│   ├── plans.py             # Plans and their monthly AI chat limits
│   ├── security.py          # HTTPS enforcement and headers
│   ├── models.py            # Pydantic request / response models
│   ├── pubsub.py            # In-memory pub/sub for WebSocket broadcast
│   ├── locks.py             # Per-whiteboard asyncio.Lock for seq writes
│   ├── errors.py            # Typed HTTP error helpers
│   ├── db_helpers.py        # Shared whiteboard fetch + visibility check
│   └── routers/
│       ├── auth.py          # Sign in, sign out, password, tokens
│       ├── whiteboards.py   # CRUD: create, list, get, patch, delete
│       ├── events.py        # GET/POST events + GET snapshot
│       ├── billing.py       # Your plan and usage; Stripe's webhook
│       └── ws.py            # WebSocket (replay, broadcast, ping/pong)
├── frontend/                # Browser UI (vanilla HTML/CSS/JS, no build step)
│   ├── index.html
│   ├── style.css
│   └── app.js
├── cli/                     # AI drawing CLI
│   └── draw.py
├── tools/
│   ├── deploy.sh            # deploy main to the server and check it
│   ├── drawl_to_postgres.py # move the data of an older Drawl from SQLite
│   └── scan_secrets.py      # look for secrets in staged changes before committing
├── CLAUDE.md                # rules and how-tos for Claude Code sessions
├── SPEC.md                  # Full technical specification
├── requirements.txt
├── .env.example
└── .env                     # your local config (not committed)
```

---

## Configuration

Copy `.env.example` to `.env`:

```
SECRET_KEY=          # a long random value, see .env.example
DATABASE_URL=postgresql://drawl:localtest@127.0.0.1:5432/drawl

AI_ENABLED=false     # true turns on the chat panel

# AI drawing CLI — set whichever provider(s) you want to use
OPENAI_API_KEY=
ANTHROPIC_API_KEY=

# Optional overrides
# WB_MODEL=gpt-4o
# WB_URL=http://localhost:8000
# WB_USERNAME=
# WB_PASSWORD=
```

| Env var             | Default                 | Description                                  |
|---------------------|-------------------------|----------------------------------------------|
| `SECRET_KEY`        | random, per run         | JWT signing key. Set it so tokens survive a restart |
| `DATABASE_URL`      | — (required)            | The PostgreSQL database: `postgresql://USER:PASSWORD@HOST:5432/NAME`. Percent-encode special characters in the password; add `?sslmode=require` for a database reached over a network |
| `DATA_DIR`          | `data`                  | Folder for `settings.json` and backups       |
| `AI_ENABLED`        | `false`                 | Turns on the chat panel and its `/draw` endpoint |
| `OPENAI_API_KEY`    | —                       | Required when using OpenAI models            |
| `ANTHROPIC_API_KEY` | —                       | Required when using Anthropic models         |
| `WB_MODEL`          | `gpt-4o`                | Default model for the CLI                    |
| `WB_URL`            | `http://localhost:8000` | Whiteboard server URL (used by the CLI)      |
| `WB_USERNAME`, `WB_PASSWORD` | —              | Account used by the CLI; it asks if missing  |
| `ALLOW_SIGNUP`      | `false`                 | Lets anyone who can reach the server create an account |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | — | Turn on Google sign-in                |
| `OIDC_*`            | —                       | Another OpenID Connect provider, see below   |
| `ALLOWED_EMAIL_DOMAINS` | —                   | Domains whose people may join through a provider |
| `REQUIRE_HTTPS`     | `false`                 | Refuse plain http; set to `true` in production |
| `BACKUP_KEEP`       | `14`                    | Daily database backups to keep; 0 turns them off |
| `BACKUP_DIR`        | `backups` in `DATA_DIR` | Where they go                                |

---

## Accounts and sharing

Everyone signs in. Create accounts on the command line, or set `ALLOW_SIGNUP=true` to let people sign up themselves.

```bash
python -m server.admin create-user NAME       # asks for a password
python -m server.admin reset-password NAME    # also signs them out everywhere
python -m server.admin claim-boards NAME      # take over boards that belong to no account
python -m server.admin list-users
python -m server.admin make-admin NAME        # a site admin; remove-admin NAME undoes it
python -m server.admin allow-ai NAME          # may use the AI chat; remove-ai NAME takes it away for good
```

### Site admins

A site admin manages every account and board from **Account → Site admin**:

- **People:** find anyone by username or sign-in email; make or remove admins; allow or stop someone using the AI chat; give someone a plan, until a date or with no end; turn an account off or on; sign someone out everywhere; delete an account, either handing its boards to you or deleting them with it.
- **Boards:** find any board by title or owner; open it with the owner's rights; give it to another owner (the previous owner can still edit it); delete it, and restore deleted boards.
- **Activity:** everything admins did, including opening a board only admin rights let them into.

Turning someone off or signing them out takes effect at once, even on boards they have open. You cannot remove your own admin rights or turn yourself off, so there is always an admin. Make the first one with `make-admin` on the server.

### Signing in with Google

1. In the [Google Cloud console](https://console.cloud.google.com/), set up the OAuth consent screen, then create an OAuth client ID of type **Web application**.
2. Add these authorized redirect URIs. They must match exactly:
   - `http://localhost:8000/api/v1/auth/oauth/google/callback` for your own computer
   - `https://YOUR-DOMAIN/api/v1/auth/oauth/google/callback` for production
3. Put the client ID and secret in `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, and restart the server.

Google does not accept plain http except on `localhost`, so a phone on your Wi-Fi needs the production address or a password.

Who can join this way:

- People you invite: `python -m server.admin invite EMAIL`
- Everyone at an organisation: `ALLOWED_EMAIL_DOMAINS=example.com`. For Google this means accounts run by that organisation's Google Workspace.
- Everyone, with `ALLOW_SIGNUP=true`

Someone who already has a password account can connect Google from the account button, and then use either.

**Other providers:** set `OIDC_NAME`, `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` for any OpenID Connect provider (Okta, Auth0, GitLab, Keycloak and so on). Its redirect URI ends in `/api/v1/auth/oauth/sso/callback`. Invites and domains need a provider that marks email addresses as verified.

### Sharing

New boards are private. The owner can open **Share** to change that:

| Setting              | Who can open and edit it                 | Listed for others |
|----------------------|------------------------------------------|-------------------|
| Private              | Only the owner                           | No                |
| Anyone with the link | Anyone with an account and the link      | No                |
| Listed for everyone  | Anyone with an account                   | Yes               |

Only the owner can change a board's title or sharing, or delete it.

### Email

When an owner adds someone to a board by name, that person gets an email with a link, at the address they sign in with. Accounts with only a password have no address, so they get none. Changing someone's role sends nothing, and each person gets at most one email a day about the same board. One person can send up to 50 a day.

Email is off until you choose how to send it in `.env`:

- **Amazon SES:** `MAIL_BACKEND=ses`, `MAIL_FROM=Drawl <noreply@your-domain>` and `AWS_REGION`. Verify the domain in SES first. The server needs permission for `ses:SendRawEmail` on that identity, best given by a role attached to the server (in Docker on EC2, set the instance's metadata hop limit to 2 so the container can use it).
- **Any other provider:** `MAIL_BACKEND=smtp` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_SECURITY` (`starttls`, `ssl` or `none`).

Links point to `https://DOMAIN`, or to `PUBLIC_URL` if set. A failed email is logged and does not stop the sharing.

### Plans and AI chats

Every account is on a plan, which sets how much of the AI chat it may use each calendar month (UTC). A chat is one message to the AI:

| Plan | AI chats a month | Tokens a month | Largest chat, tokens in / out |
|------|------------------|----------------|-------------------------------|
| Free | 30               | 150,000        | 8,000 / 4,000                 |
| Pro  | 100              | 1,500,000      | 16,000 / 16,000               |
| Team | 200              | 3,000,000      | 16,000 / 16,000               |

The chat stops for the month when either the chats or the tokens run out. To fit a chat, the oldest board elements and conversation are left out of what the AI sees. Site admins have no monthly limit. The account dialog shows the plan and what is used, and the chat shows how many chats are left. Limits are in `server/plans.py`.

**Who gets the AI chat:** an account gets it when it signs up, or connects, with Google or another provider that has verified its email. Accounts with only a password need a site admin to allow it, since making many of those is easy. Once an admin removes someone's AI chat, connecting Google does not bring it back; allowing it again does.

**Site-wide budget:** `AI_MONTHLY_BUDGET` (default `50`, in US dollars; `0` for none) is the most the whole site may spend on AI in a calendar month. Spending is worked out from the tokens used and the model's prices, `AI_PRICE_IN` and `AI_PRICE_OUT` in dollars per million tokens (defaults `2.5` and `10`, for `gpt-4o`); set them for your model. Once it is reached, the chat pauses for everyone except site admins until the next month. Admins see the month's spending in their account dialog. Set a spending limit at your AI provider too.

**Changing AI settings from the web page:** site admins have an **AI** tab under Site admin. It turns the chat on or off and sets the model, the OpenAI and Anthropic API keys, the monthly budget and the model's prices. These take the place of the same settings in `.env` without a restart, and the chat's visibility changes for people when they next load the page. A new key is tried with its provider before it is saved (`AI_KEY_CHECK=false` skips that). Keys are shown only by their last 4 characters and are never written to the database, the activity log or backups: they are kept in `settings.json` in `DATA_DIR` (`SETTINGS_PATH` to move it), readable only by the server, like `.env`. Clearing a key set there brings back the one in `.env`, if any.

A site admin can give anyone a plan, until a date or with no end, from the People tab. People can also upgrade themselves through Stripe:

1. In Stripe, create a Pro and a Team product, each with its prices, and a payment link for each price. Set each link to redirect to `https://YOUR-DOMAIN/?upgraded=pro` (or `=team`) after payment.
2. Add a webhook endpoint `https://YOUR-DOMAIN/api/v1/billing/stripe` for `checkout.session.completed` and `customer.subscription.created`, `.updated` and `.deleted`.
3. Make a restricted API key with read access to Subscriptions.
4. In `.env`, set `STRIPE_WEBHOOK_SECRET` (the endpoint's signing secret), `STRIPE_SECRET_KEY` (the restricted key), `STRIPE_PRO_PRODUCT` and `STRIPE_TEAM_PRODUCT` (the `prod_…` ids), and the links: `STRIPE_LINK_PRO_MONTHLY`, `STRIPE_LINK_PRO_YEARLY`, `STRIPE_LINK_TEAM_MONTHLY`, `STRIPE_LINK_TEAM_YEARLY`. Optionally set `STRIPE_PORTAL_URL` to Stripe's customer portal login link, so people can change or cancel. Restart the server.

The links carry the account's id, so Stripe's notification of the payment says whose plan to change. A paid plan lasts until the end of the paid period plus 3 days, and renewals extend it. When a subscription ends, the account returns to Free, unless an admin gave it a plan separately. Each change appears in the admin activity log. The prices on the upgrade buttons are in `PLAN_OFFERS` in `frontend/app.js`; keep them the same as in Stripe.

---

## Tests

```bash
python tests/run.py              # everything, about 5 minutes
python tests/run.py admin mail   # some sets
```

Each set makes its own PostgreSQL database, drops it afterwards, and drives a headless Chrome. So they need:

- a PostgreSQL server: the one from [Quick start](#quick-start), or set `TEST_DATABASE_URL` to one where the account may create databases;
- its client tools `psql` and `pg_dump`, at least as new as the server (`brew install libpq`, or `postgresql-client` on Linux);
- Chrome (or set `CHROME` to its path).

 Tests never read `.env`. Logs and screenshots go to `tests/output/`. The same tests run on GitHub for every push.

## Production

On a server with Docker, and a domain name pointing at it:

1. Copy `.env.example` to `.env`. Set `SECRET_KEY` and `DOMAIN`.
2. Choose the database, in `.env`:
   - **on this server:** set `COMPOSE_PROFILES=db`, a long random `POSTGRES_PASSWORD` of letters and digits, and `DATABASE_URL=postgresql://drawl:THAT-PASSWORD@db:5432/drawl`;
   - **in a container of its own,** here called `drawl-db`: put it on the app's Docker network (`docker network ls` shows it, usually `FOLDER_default`), use PostgreSQL 17 or older, and set `DATABASE_URL=postgresql://drawl:PASSWORD@drawl-db:5432/drawl`. Leave `COMPOSE_PROFILES` unset, and leave out `sslmode`, since the PostgreSQL image has no SSL set up;
   - **elsewhere, such as Amazon RDS:** set `DATABASE_URL` to it, ending in `?sslmode=require`. Let only this server reach it.
3. `docker compose up -d --build`
4. `docker compose exec app python -m server.admin create-user NAME`

Caddy gets and renews the https certificate; ports 80 and 443 must be open. To send other names here, such as `www` or a second domain, copy `caddy/redirect.caddy.example` to `caddy/redirect.caddy` and list them. Boards are in the database: the `pg-data` volume, if it is on this server. Backups and AI settings are in the `board-data` volume. Both survive updates; `docker compose down -v` deletes them.

**Without Docker:** set `REQUIRE_HTTPS=true`, run `uvicorn server.main:app --host 127.0.0.1 --port 8000`, and put an https proxy such as Caddy or nginx in front. It must pass on `Host` and `X-Forwarded-Proto`, and support WebSockets. For text in previews and API exports, install the fonts and `libfribidi0` listed in the `Dockerfile`; without them, some scripts show as boxes or with letters unjoined.

**One process:** live updates are kept in memory, so the server refuses to start a second process on the same database. It holds a lock in the database to know, which needs a direct connection: a pooler such as PgBouncer must be in session mode. Do not use `--workers`.

### Backups

The server saves the whole database with `pg_dump` daily and keeps 14 backups, in `/data/backups` with Docker. To make one now: `docker compose exec app python -m server.admin backup`.

To restore one, which replaces everything in the database:

```bash
docker compose stop app
docker compose run --rm app sh -c 'pg_restore --clean --if-exists --no-owner --single-transaction -d "$DATABASE_URL" /data/backups/FILE'
docker compose up -d
```

**These backups are on the same server, up to a day old, and are lost with it.** Have another kind as well:

- **Amazon RDS:** turn on automated backups. RDS can then restore to any moment in the days you keep, to within about 5 minutes of now.
- **PostgreSQL on this server:** copy the newest file somewhere else on a schedule, for example with `aws s3 cp` to a private bucket. At most the time since the last backup is lost. To lose less, archive PostgreSQL's write-ahead log with a tool such as [WAL-G](https://github.com/wal-g/wal-g) or [pgBackRest](https://pgbackrest.org).

Backups hold password hashes and private boards: keep them as private as the database. Try restoring one now and then.

### Moving from SQLite

Drawl used SQLite before. `tools/drawl_to_postgres.py` copies that data into an empty PostgreSQL database and then compares every value. It needs Python 3.8 and runs before the new version starts for the first time, since that creates the tables.

1. Stop the old version, then copy its data out: `docker compose stop && docker compose cp app:/data old-data`. Keep `old-data` safe.
2. Get the new version (`git pull`) and choose the database as in step 2 above. For one on this server, start only that: `docker compose up -d --wait db`.
3. Copy. It must end with `SUCCESS`:

   ```bash
   # a database on this server
   python3 tools/drawl_to_postgres.py old-data/whiteboard.db --psql "docker compose exec -T db psql -U drawl -d drawl"
   # a container of its own, called drawl-db
   python3 tools/drawl_to_postgres.py old-data/whiteboard.db --psql "docker exec -i drawl-db psql -U drawl -d drawl"
   # one elsewhere, with its password in PGPASSWORD
   PGSSLMODE=require python3 tools/drawl_to_postgres.py old-data/whiteboard.db --psql "docker run --rm -i -e PGPASSWORD -e PGSSLMODE postgres:17-alpine psql -h HOST -U drawl -d drawl"
   ```
4. Start the new version: `docker compose up -d --build --remove-orphans`.

To go back, return to the old version and its settings: its SQLite file is still in the `board-data` volume. It will not have anything drawn since.

---

## Browser UI

Open `http://localhost:8000` after starting the server.

### Tools

| Key | Tool |
|-----|------|
| `V` or `S` | Select: click, or drag a box around several; drag to move, drag a handle to resize |
| `H` / `Space+drag` | Hand: move the board |
| `P` | Pen |
| `M` | Marker (semi-transparent) |
| `E` | Eraser: rubs out the part of a pen line it touches; shapes, text and filled drawings are removed whole |
| `R` / `O` / `L` / `A` | Rectangle, ellipse, line, arrow |
| `I` | Image: choose files to add |
| `C` | Comment: click a spot |
| `T` | Text: click empty space to type, or existing text to edit it |

After a shape or text, the tool goes back to Select. Double-click a tool to keep it on.

The canvas has no edges. Scroll to move, pinch or `Ctrl`/`Cmd`+scroll to zoom. If nothing is in view, **Back to your drawing** appears.

### Sharing and roles

**Share**, shown to the owner, adds people by username or sign-in email and sets what everyone else can do.

| | Viewer | Commenter | Editor | Owner |
|---|---|---|---|---|
| See the board and its comments, export it | yes | yes | yes | yes |
| Comment and reply; edit or delete their own comments | | yes | yes | yes |
| Resolve a thread | | their own | yes | yes |
| Draw, change anything, add images | | | yes | yes |
| Delete or erase their own work | | | yes | yes |
| Delete or erase other people's work | | | | yes |
| Delete other people's comments | | | | yes |
| Use the agent | | | if the owner allows it | yes |
| Rename, share, manage people | | | | yes |

Using the agent also needs a site admin's leave for that person (**Allow AI chat** in Site admin). New accounts start without it; accounts made before this setting existed have it, and site admins always do.

Someone with a role of their own on a board that is also shared with everyone gets the better of the two. Changes apply at once, even to boards already open.

Nothing made by someone else can be deleted by an editor, but editors can change it, for example by moving it away. Every change stays in the event log with its author.

### Comments

Press `C` and click a spot, or open **All comments** beside the zoom buttons. Replies arrive live. Resolved threads leave the board but stay in the list. Nobody can change someone else's words. Comments are not part of exports, and the agent does not see them.

### Images

Paste an image, drop files on the board, or press `I` to choose some. PNG, JPEG, WebP and GIF (first frame) work, up to 20 MB each; others are converted if the browser can open them. The server keeps a copy of at most 2560 pixels on the longest side, without hidden data such as a photo's location. Each board can hold 200 MB.

Images are stored in the database, so access and backups cover them. They do make every backup larger: lower `BACKUP_KEEP` if space is short. The eraser leaves images alone; select one to delete it.

### Style

The style panel shows what suits the current tool or selection: colour, fill, size or text size, and opacity. Changing it restyles the selection and whatever you draw next. On small screens it opens from the colour dot in the toolbar.

### Saving

Changes save as you make them. If the server can't be reached, a notice appears and they are retried until saved. Keep the tab open while it shows.

### Export

**Export** in the top bar downloads the whole board as a PNG on a white background, including anything off screen. It renders at 2x size, or smaller for very large boards.

### Touch

One finger uses the current tool. Two fingers pan and pinch to zoom. Double-tap text to edit it. With a stylus, stray finger and palm touches are ignored while you draw.

### Keyboard shortcuts

Press `?` on a board for this list. Use `Cmd` instead of `Ctrl` on a Mac.

| Shortcut | Action |
|----------|--------|
| `Ctrl+Z` | Undo |
| `Ctrl+Y` / `Ctrl+Shift+Z` | Redo |
| `Ctrl+C` / `X` / `V` | Copy, cut, paste; works between boards, and pasted plain text becomes a text item |
| `Ctrl+D` | Duplicate |
| `Ctrl+A` | Select all |
| `Shift+click` | Add to or remove from the selection |
| `G` | Grid on or off. With it on, shapes, lines, text and moved or resized things snap to it; pen strokes stay free |
| `Shift` while drawing | Square, circle, or a line at 45° steps (on touch screens: the **Square** setting in the style panel) |
| `Alt`/`⌥` while drawing | Draw a shape from its centre |
| `Shift` while resizing | Keep proportions |
| Arrow keys | Nudge the selection; with `Shift`, 10 times further |
| `]` / `[` | Bring to front, send to back |
| `Enter` / double-click | Edit the selected text |
| `Delete` / `Backspace` | Delete the selection |
| `Esc` | Cancel a drag, or deselect |
| `Ctrl+0` | Fit the drawing to the screen |
| `Ctrl+` `+` / `-` | Zoom in, out |

### Undo / Redo

Undo and redo are infinite and track every change:

| Action | Undo | Redo |
|--------|------|------|
| Draw (pen, shape, text) | Removes the element | Restores it |
| Delete | Restores deleted elements | Deletes them again |
| Move | Moves back by the same amount | Moves forward again |
| Resize, restyle, reorder, edit text, erase, paste | Puts things back as they were | Applies the change again |

All undo/redo operations are synced to the server so other connected clients see the changes immediately.

### Chat

Off by default. Set `AI_ENABLED=true` in `.env` and restart the server to turn it on.

Chat with the AI artist in the panel on the right. Describe a drawing, then refine it: "make it bigger", "now add a tree", "what's on this board?". **Enter** sends, `Shift+Enter` adds a line, and one undo reverts everything a reply changed.

- **Desktop:** docked on the right. Drag its left edge to resize, or undock it and drag it by its header. **Chat** in the top bar shows or hides it.
- **Small screens:** opens as a bottom sheet, with the tools in a scrolling strip on top.

Conversations are saved per board in your browser, not on the server. Recent messages are sent to the AI with each request.

It uses the model in `WB_MODEL` (default `gpt-4o`) and the matching API key from `.env`. The server makes the AI call, so anyone who can reach the server can use your key. Unlike the CLI, it never runs generated code: the model returns drawing events, which the server validates.

### Board management

**Boards** shows your boards with previews, newest first, and the ones shared with you: those listed for everyone, and any you have opened from a link. Search by name, or paste a board's link to open it. **New** creates a board.

To rename a board you own, click its name in the top bar or the pencil on its card. Links keep working after a rename.

To delete a board you own, click the bin on its card, or **Delete board** in **Share**. It is gone for everyone, including anyone who has it open. A site admin can restore it.

The address of an open board is `/#<slug>`, so you can bookmark it or go back to it with the browser's Back button.

---

## AI Drawing CLI

The CLI accepts a plain-English drawing prompt, sends it to an AI model, which generates Python code that calls the whiteboard REST API, and then executes that code locally. Because it uses the same API as the browser, the canvas updates in real time via WebSocket while the CLI runs.

### Provider selection

The provider is inferred automatically from the model name:

| Model name | Provider | Key required |
|------------|----------|--------------|
| `gpt-4o`, `o4-mini`, … | OpenAI | `OPENAI_API_KEY` |
| `claude-opus-4-7`, … | Anthropic | `ANTHROPIC_API_KEY` |

### Single-shot

```bash
# Creates a new board automatically, uses gpt-4o by default
python -m cli.draw "draw a sunset over the ocean with a sailboat"

# Use an existing board
python -m cli.draw --board my-board "add a lighthouse on the right"

# Use a specific model
python -m cli.draw --model gpt-4o-mini "draw a star"
python -m cli.draw --model claude-opus-4-7 "draw a house"

# Print generated code before running
python -m cli.draw --verbose "draw a mountain"
```

### Interactive REPL

```bash
python -m cli.draw --board my-board
draw> draw a mountain range with snow
draw> add a pine forest in the foreground
draw> put a small cabin near the trees
draw> :verbose          # toggle generated code display
draw> :clear            # wipe the board
draw> :snapshot         # show current element list
draw> :url              # print the board URL
draw> :quit
```

### Options

```
--board  -b   Board ID or slug (creates a new board if omitted)
--url    -u   Server URL (default: $WB_URL or http://localhost:8000)
--model  -m   Model name (default: $WB_MODEL or gpt-4o)
--verbose -v  Print generated code before executing
```

### How it works

1. Fetches the current board snapshot so the model knows what's already drawn.
2. Calls the model with a detailed system prompt describing the whiteboard API schemas and coordinate system. The system prompt is prompt-cached (Anthropic) on repeated calls in the same REPL session.
3. Streams the response; shows a progress indicator while the model generates code.
4. `exec()`s the generated code in a sandboxed namespace with `requests`, `math`, `uuid`, `json`, `random`, and `colorsys` pre-imported, plus `API`, `BOARD_ID`, `TOKEN`, and `HEADERS` pre-defined.
5. The generated code posts `element.create` (or other) events to the server. Other clients see the changes instantly via WebSocket.

---

## REST API

Base URL: `http://localhost:8000/api/v1`

Scripts and agents sign in with an account and send the token with every request. Tokens last 30 days, or until the password changes. Browsers use a cookie instead.
```
Authorization: Bearer <token>
```

### Auth

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/auth/token` | Get a token for a `username` and `password` |

```bash
curl -X POST http://localhost:8000/api/v1/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"username": "my-agent", "password": "..."}'
```

### Whiteboards

| Method   | Path               | Description               |
|----------|--------------------|---------------------------|
| `POST`   | `/whiteboards`     | Create a whiteboard       |
| `GET`    | `/whiteboards`     | List boards; `scope`, `q`, `sort`, `page` |
| `GET`    | `/whiteboards/:id` | Get board (ID or slug)    |
| `PATCH`  | `/whiteboards/:id` | Update title, `visibility` or `link_role` (owner) |
| `GET`    | `/whiteboards/:id/members` | People with a role of their own (owner) |
| `PUT`    | `/whiteboards/:id/members` | Add or change one: `{"user": "kim", "role": "viewer" / "commenter" / "editor", "can_use_agent": false}` (owner) |
| `DELETE` | `/whiteboards/:id/members/:user_id` | Remove one (owner) |
| `GET`    | `/whiteboards/:id/comments` | Comment threads |
| `POST`   | `/whiteboards/:id/comments` | Start a thread: `{"body": "…", "x": 0, "y": 0}` |
| `POST`   | `/whiteboards/:id/comments/:thread_id/replies` | Reply: `{"body": "…"}` |
| `PATCH`  | `/whiteboards/:id/comments/:comment_id` | Edit your own: `{"body": "…"}` |
| `PUT`    | `/whiteboards/:id/comments/:thread_id/resolved` | `{"resolved": true}` or `false` |
| `DELETE` | `/whiteboards/:id/comments/:comment_id` | Delete your own or, as owner, anyone's |
| `DELETE` | `/whiteboards/:id` | Soft-delete a board       |

### Site admin

Site admins only. Every change is recorded in the log.

| Method   | Path | Description |
|----------|------|-------------|
| `GET`    | `/admin/users?q=` | Accounts, with sign-in emails and number of boards |
| `PATCH`  | `/admin/users/:id` | `{"is_admin": true}`, `{"can_use_ai": true}`, `{"disabled": true}` (also signs them out), `{"plan": "pro", "plan_until": "2027-06-30"}` (no date for no end) |
| `POST`   | `/admin/users/:id/sign-out` | End every session |
| `DELETE` | `/admin/users/:id?boards=transfer` | Delete an account; `transfer` gives you its boards, `delete` deletes them |
| `GET`    | `/admin/ai` | The AI chat's settings; keys only by their last 4 characters |
| `PUT`    | `/admin/ai` | Change any of `enabled`, `model`, `openai_key`, `anthropic_key` (`""` clears one set here), `budget`, `price_in`, `price_out` |
| `GET`    | `/admin/boards?q=&status=active` | Every board; `status=deleted` for deleted ones |
| `PATCH`  | `/admin/boards/:id` | Change the owner: `{"owner": "kim"}` (username or email) |
| `DELETE` | `/admin/boards/:id` | Delete a board |
| `POST`   | `/admin/boards/:id/restore` | Restore a deleted board |
| `GET`    | `/admin/log` | What admins did, newest first |

### Events & Snapshot

| Method | Path                        | Description                          |
|--------|-----------------------------|--------------------------------------|
| `GET`  | `/whiteboards/:id/snapshot` | Current canvas state (all elements)  |
| `GET`  | `/whiteboards/:id/events`   | Event log with filtering             |
| `POST` | `/whiteboards/:id/events`   | Append events (draw / modify canvas) |
| `POST` | `/whiteboards/:id/draw`     | Draw from a chat `prompt` using AI (only with `AI_ENABLED=true`). Counts one chat from the plan; `429` with `AI_LIMIT` when the month's allowance is used |
| `GET`  | `/billing`                  | Your plan, this month's AI chats and tokens, and where to upgrade |
| `POST` | `/billing/stripe`           | Stripe's webhook. Checked against `STRIPE_WEBHOOK_SECRET` |
| `POST` | `/whiteboards/:id/images`   | Store an image; the request body is the file itself |
| `GET`  | `/whiteboards/:id/images/:image_id` | A stored image |
| `GET`  | `/whiteboards/:id/export`   | Whole board as a PNG or SVG image; `max_side=480` for a preview |

**Event log query params:**

| Param       | Description                                     |
|-------------|-------------------------------------------------|
| `since_seq` | Return events with `seq > N` (AI agent polling) |
| `since`     | Return events with `ts >= ISO timestamp`        |
| `until_seq` | Upper bound (inclusive)                         |
| `until`     | Upper bound timestamp                           |
| `types`     | Comma-separated event type filter               |
| `client_id` | Filter by author                                |
| `limit`     | Max results (default 100, max 1000)             |
| `cursor`    | Opaque pagination cursor from previous response |

### Export

`POST /whiteboards/:id/images` returns `{"id": "img_…", "width": …, "height": …}`. To show the image, create an element with `"type": "image"` and `"data": {"image": "img_…", "x": 0, "y": 0, "w": 400, "h": 300}`. An image can only be used on the board it was added to.

`GET /whiteboards/:id/export` returns the image itself, on a white background and cropped to the drawing. An empty board gives a blank image.

| Param    | Description                                                                    |
|----------|--------------------------------------------------------------------------------|
| `format` | `png` (default) or `svg`                                                       |
| `scale`  | PNG pixels per board unit, 0.1 to 4 (default 1); reduced for very large boards |

Response headers let an agent turn a position in the image into board coordinates: `board_x = pixel_x / X-Board-Scale + X-Board-X`, and likewise for `y`. `X-Board-Seq` is the last event included.

### WebSocket

```
WS /whiteboards/:id/ws?token=<jwt>
```

**Handshake** (client → server after connect):
```json
{ "type": "subscribe", "since_seq": 42 }
```
Server replays missed events, then streams live.

**Server → client:**
```json
{ "type": "event",       "event": { "seq": 1, "type": "element.create", ... } }
{ "type": "cursor.move", "client_id": "...", "name": "...", "conn": "...", "x": 120.5, "y": 88.3 }
{ "type": "ping" }
```

**Client → server:**
```json
{ "type": "pong" }
{ "type": "events", "events": [ { "type": "element.create", "payload": {...} } ] }
{ "type": "cursor.move", "x": 120.5, "y": 88.3 }
```

---

## Element Schemas

### Stroke (freehand path)
```json
{
  "element_id": "el-abc123",
  "type": "stroke",
  "z_index": 1,
  "data": {
    "points":  [[0,0],[10,10],[20,5]],
    "color":   "#e03131",
    "width":   3,
    "opacity": 1.0,
    "tool":    "pen",
    "fill":    "#ffc9c9"   // optional: fills the polygon formed by the points
  }
}
```

### Shape
```json
{
  "element_id": "el-def456",
  "type": "shape",
  "z_index": 2,
  "data": {
    "kind":  "rect",
    "x": 100, "y": 100, "w": 200, "h": 120,
    "color": "#1971c2",
    "style": { "stroke": "#1971c2", "fill": "transparent", "width": 2 }
  }
}
```

Supported `kind` values: `rect`, `ellipse`, `line`, `arrow`.

### Text
```json
{
  "element_id": "el-ghi789",
  "type": "text",
  "z_index": 3,
  "data": {
    "x": 50, "y": 50,
    "content": "Hello World",
    "size":    18,
    "color":   "#1e1e1e",
    "font":    "sans-serif",
    "bold":    false,
    "italic":  false
  }
}
```

---

## Event Types

| Type                | Description                                   | Persisted |
|---------------------|-----------------------------------------------|-----------|
| `element.create`    | Add a new element                             | Yes       |
| `element.update`    | Partial patch of an existing element          | Yes       |
| `element.delete`    | Soft-delete one or more elements              | Yes       |
| `element.move`      | Translate elements by `dx`, `dy`              | Yes       |
| `element.reorder`   | Change `z_index` of elements                  | Yes       |
| `canvas.pan`        | Viewport hint (excluded from snapshot)        | Yes       |
| `canvas.resize`     | Viewport size hint (excluded from snapshot)   | Yes       |
| `whiteboard.update` | Metadata change (title, visibility)           | Yes       |
| `cursor.move`       | Real-time cursor broadcast — WebSocket only   | No        |

---

## AI Agent Workflow

Any HTTP client can draw programmatically using the same API:

```python
import requests

BASE  = "http://localhost:8000/api/v1"
TOKEN = requests.post(f"{BASE}/auth/token", json={"username": "my-agent", "password": "..."}).json()["token"]
HDR   = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}

# 1. Create or load a board
wb = requests.post(f"{BASE}/whiteboards",
                   headers=HDR, json={"title": "Agent Board", "visibility": "link-shared"}).json()
board_id = wb["id"]

# 2. Read current state
snap = requests.get(f"{BASE}/whiteboards/{board_id}/snapshot", headers=HDR).json()
last_seq = snap["seq"]

# 3. Draw
requests.post(f"{BASE}/whiteboards/{board_id}/events", headers=HDR, json={"events": [
    {
        "type": "element.create",
        "payload": {
            "element_id": "my-circle",
            "type": "shape",
            "z_index": 1,
            "data": {
                "kind": "ellipse", "x": 350, "y": 250, "w": 100, "h": 100,
                "color": "#2f9e44",
                "style": {"stroke": "#2f9e44", "fill": "#b2f2bb", "width": 2}
            }
        }
    }
]})

# 4. Export an image to look at the result
png = requests.get(f"{BASE}/whiteboards/{board_id}/export", headers=HDR)
open("board.png", "wb").write(png.content)

# 5. Poll for new changes
changes = requests.get(f"{BASE}/whiteboards/{board_id}/events",
                       headers=HDR, params={"since_seq": last_seq}).json()
```

---

## Tech Stack

| Layer    | Technology                              |
|----------|-----------------------------------------|
| Server   | Python 3.11+, FastAPI, uvicorn, Pillow  |
| Storage  | PostgreSQL via psycopg 3                |
| Auth     | JWT (PyJWT, HS256)                      |
| Frontend | Vanilla HTML / CSS / JS (no build step) |
| AI CLI   | OpenAI SDK + Anthropic SDK              |
