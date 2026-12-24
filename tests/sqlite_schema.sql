-- The tables of the last Drawl version that used SQLite, for testing tools/drawl_to_postgres.py

CREATE TABLE IF NOT EXISTS whiteboards (
    id          TEXT PRIMARY KEY,
    slug        TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    owner_id    TEXT,
    visibility  TEXT NOT NULL DEFAULT 'private',
    link_role   TEXT NOT NULL DEFAULT 'editor',  -- what people without a role of their own may do, unless private
    metadata    TEXT NOT NULL DEFAULT '{}',
    deleted_at  TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    username       TEXT UNIQUE NOT NULL,
    password_hash  TEXT NOT NULL,
    token_version  INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    is_admin       INTEGER NOT NULL DEFAULT 0,  -- may manage every account and board
    disabled_at    TEXT,                        -- turned off by an admin: cannot sign in
    can_use_ai     INTEGER NOT NULL DEFAULT 0,  -- may use the AI chat, where a board also allows it
    plan           TEXT NOT NULL DEFAULT 'free',  -- free, pro or team: see plans.py
    plan_until     TEXT,                        -- when a paid plan ends; none for no end
    plan_seats     INTEGER NOT NULL DEFAULT 1,  -- editors paid for, on the team plan
    stripe_customer      TEXT,                  -- who this account is at Stripe
    stripe_subscription  TEXT,                  -- the Stripe subscription behind the plan, if any
    ai_blocked     INTEGER NOT NULL DEFAULT 0   -- an admin removed the AI chat: linking Google does not bring it back
);

-- Tokens the whole site used, by month, for its AI budget
CREATE TABLE IF NOT EXISTS ai_spend (
    month       TEXT PRIMARY KEY,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0
);

-- AI chats and tokens each account used, by calendar month (UTC)
CREATE TABLE IF NOT EXISTS ai_usage (
    user_id  TEXT NOT NULL,
    month    TEXT NOT NULL,  -- 2026-12
    chats    INTEGER NOT NULL DEFAULT 0,
    tokens   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, month)
);

-- Stripe notifications already handled, since Stripe may send one more than once
CREATE TABLE IF NOT EXISTS stripe_events (
    id           TEXT PRIMARY KEY,
    received_at  TEXT NOT NULL
);

-- Emails sent to say a board was shared, so nobody gets a flood of them
CREATE TABLE IF NOT EXISTS share_notices (
    whiteboard_id  TEXT NOT NULL,
    user_id        TEXT NOT NULL,
    sender_id      TEXT NOT NULL,
    sent_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS share_notices_to ON share_notices (whiteboard_id, user_id, sent_at);
CREATE INDEX IF NOT EXISTS share_notices_from ON share_notices (sender_id, sent_at);

-- What site admins did, newest last. Names are kept so entries stay readable after deletions
CREATE TABLE IF NOT EXISTS admin_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    actor_id     TEXT,
    actor_name   TEXT NOT NULL,
    action       TEXT NOT NULL,
    target_type  TEXT NOT NULL,
    target_id    TEXT NOT NULL,
    target_name  TEXT NOT NULL,
    detail       TEXT NOT NULL DEFAULT ''
);

-- Accounts at Google or another provider that sign in as one of our users
CREATE TABLE IF NOT EXISTS identities (
    issuer      TEXT NOT NULL,
    subject     TEXT NOT NULL,
    user_id     TEXT NOT NULL REFERENCES users(id),
    email       TEXT,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (issuer, subject),
    UNIQUE (issuer, user_id)
);

-- Addresses that may create an account by signing in with a provider
CREATE TABLE IF NOT EXISTS invites (
    email       TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL
);

-- Other people's boards that someone has opened, so they can find them again
CREATE TABLE IF NOT EXISTS visits (
    user_id        TEXT NOT NULL,
    whiteboard_id  TEXT NOT NULL,
    visited_at     TEXT NOT NULL,
    PRIMARY KEY (user_id, whiteboard_id)
);

-- People the owner has given a role on a board
CREATE TABLE IF NOT EXISTS members (
    whiteboard_id  TEXT NOT NULL,
    user_id        TEXT NOT NULL REFERENCES users(id),
    role           TEXT NOT NULL,
    can_use_agent  INTEGER NOT NULL DEFAULT 0,
    added_at       TEXT NOT NULL,
    PRIMARY KEY (whiteboard_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_members_user ON members(user_id);

-- thread_id is the id of the thread's first comment, which also says where it is pinned
CREATE TABLE IF NOT EXISTS comments (
    id             TEXT PRIMARY KEY,
    whiteboard_id  TEXT NOT NULL,
    thread_id      TEXT NOT NULL,
    x              REAL NOT NULL,
    y              REAL NOT NULL,
    author_id      TEXT NOT NULL,
    body           TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    edited_at      TEXT,
    resolved_at    TEXT,
    deleted_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_comments_wb ON comments(whiteboard_id, created_at);
CREATE INDEX IF NOT EXISTS idx_comments_thread ON comments(thread_id);

CREATE TABLE IF NOT EXISTS events (
    id             TEXT PRIMARY KEY,
    whiteboard_id  TEXT NOT NULL,
    seq            INTEGER NOT NULL,
    ts             TEXT NOT NULL,
    client_id      TEXT NOT NULL,
    type           TEXT NOT NULL,
    payload        TEXT NOT NULL,
    UNIQUE(whiteboard_id, seq)
);

-- Pictures on boards. They never change, and stay so that deleting one can be undone
CREATE TABLE IF NOT EXISTS images (
    id             TEXT PRIMARY KEY,
    whiteboard_id  TEXT NOT NULL,
    media_type     TEXT NOT NULL,
    data           BLOB NOT NULL,
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_images_wb ON images(whiteboard_id);
CREATE INDEX IF NOT EXISTS idx_events_wb_seq ON events(whiteboard_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_wb_ts  ON events(whiteboard_id, ts);
CREATE INDEX IF NOT EXISTS idx_users_stripe ON users(stripe_customer);
