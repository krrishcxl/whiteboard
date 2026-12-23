"""Manage accounts and backups from the command line.

  python -m server.admin create-user NAME [--claim-boards]
  python -m server.admin reset-password NAME
  python -m server.admin claim-boards NAME
  python -m server.admin invite EMAIL          (lets them join through Google or your provider)
  python -m server.admin list-users
  python -m server.admin make-admin NAME       (may manage every account and board in the app)
  python -m server.admin remove-admin NAME
  python -m server.admin allow-ai NAME         (may use the AI chat, where a board allows it)
  python -m server.admin remove-ai NAME
  python -m server.admin backup
"""
import argparse
import asyncio
import getpass
import sys
from datetime import datetime, timezone

import aiosqlite

from .auth import create_user, find_user, set_password
from .backup import back_up
from .config import DATABASE_PATH
from .database import init_db
from .db_helpers import log_admin


def _ask_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        raise ValueError("The passwords do not match.")
    return password


async def _claim(user_id: str, db: aiosqlite.Connection) -> int:
    """Give a user the boards whose owner is not an account (made before accounts existed)."""
    cur = await db.execute(
        "UPDATE whiteboards SET owner_id = ? WHERE owner_id IS NULL OR owner_id NOT IN (SELECT id FROM users)",
        (user_id,),
    )
    await db.commit()
    return cur.rowcount


async def _run(args: argparse.Namespace) -> None:
    await init_db()
    if args.command == "backup":
        print(f"Saved {back_up()}")
        return
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        if args.command == "list-users":
            async with db.execute(
                "SELECT username, users.created_at, is_admin, disabled_at, COUNT(whiteboards.id) AS boards FROM users"
                " LEFT JOIN whiteboards ON owner_id = users.id AND deleted_at IS NULL GROUP BY users.id ORDER BY username"
            ) as cur:
                async for row in cur:
                    notes = " admin" * bool(row["is_admin"]) + " (turned off)" * bool(row["disabled_at"])
                    print(f"{row['username']:<32}  joined {row['created_at'][:10]}  {row['boards']} boards{notes}")
            return
        if args.command == "invite":
            email = args.email.strip().lower()
            if email.count("@") != 1 or email[0] == "@" or email[-1] == "@":
                raise ValueError("That is not an email address.")
            await db.execute(
                "INSERT OR IGNORE INTO invites (email, created_at) VALUES (?, ?)",
                (email, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()
            print(f"{email} can now sign in with Google or your other provider. No email was sent.")
            return
        if args.command == "create-user":
            user = await create_user(args.name, _ask_password(args.password_stdin), db)
            print(f"Created {user.username}.")
            if args.claim_boards:
                print(f"{user.username} now owns {await _claim(user.id, db)} existing boards.")
            return
        row = await find_user(args.name, db)
        if not row:
            raise ValueError(f"There is no user called {args.name}.")
        if args.command in ("allow-ai", "remove-ai"):
            allow = args.command == "allow-ai"
            await db.execute("UPDATE users SET can_use_ai = ?, ai_blocked = ? WHERE id = ?", (int(allow), int(not allow), row["id"]))
            await log_admin(db, None, "server console", "user.ai_on" if allow else "user.ai_off", "user", row["id"], row["username"])
            await db.commit()
            print(f"{row['username']} {'may now' if allow else 'may no longer'} use the AI chat.")
            return
        if args.command in ("make-admin", "remove-admin"):
            make = args.command == "make-admin"
            if not make:
                async with db.execute(
                    "SELECT COUNT(*) FROM users WHERE is_admin = 1 AND disabled_at IS NULL AND id != ?", (row["id"],)
                ) as cur:
                    if not (await cur.fetchone())[0]:
                        print(f"Note: no site admin is left. Make one with: python -m server.admin make-admin NAME")
            await db.execute("UPDATE users SET is_admin = ? WHERE id = ?", (int(make), row["id"]))
            await log_admin(db, None, "server console", "user.admin" if make else "user.unadmin", "user", row["id"], row["username"])
            await db.commit()
            print(f"{row['username']} is {'now' if make else 'no longer'} a site admin.")
            return
        if args.command == "reset-password":
            await set_password(row["id"], _ask_password(args.password_stdin), db)
            print(f"Password changed. {row['username']} has been signed out everywhere.")
        else:
            print(f"{row['username']} now owns {await _claim(row['id'], db)} more boards.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m server.admin", description="Manage accounts and backups.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("create-user", "reset-password", "claim-boards", "make-admin", "remove-admin", "allow-ai", "remove-ai"):
        cmd = sub.add_parser(name)
        cmd.add_argument("name")
        if name in ("create-user", "reset-password"):
            cmd.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
        if name == "create-user":
            cmd.add_argument("--claim-boards", action="store_true", help="also take over boards that have no account")
    sub.add_parser("invite").add_argument("email")
    sub.add_parser("list-users")
    sub.add_parser("backup")
    try:
        asyncio.run(_run(parser.parse_args()))
    except ValueError as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
