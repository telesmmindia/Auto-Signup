#!/usr/bin/env python3
"""
import_desktop_sessions.py -- load DragonSim desktop sessions into the account
controller bot's database, SWAPPING each account's shared mobile session for its
own desktop login so the controller stops colliding with the reseller/API that
still run the mobile copy.

Why
---
The controller (account_controller_bot.py) keeps one StringSession per account
connected in controller_accounts.db. When another service runs the SAME session
(same Telegram auth key) from another IP at the same moment, Telegram burns both
with AuthKeyDuplicatedError ("used under two different IP addresses"). The
desktop_from_mobile.py tool mints a SEPARATE desktop login for each account --
its own auth key, Telegram Desktop api_id 2040, a Windows fingerprint. Giving
the controller THAT login, and dropping the mobile one, means every service runs
a distinct login and they no longer collide.

What this does
--------------
  * reads each <phone>.session (DragonSim SQLite) + <phone>.json in --desktop-dir
  * turns the session into a StringSession by reading the dc/auth_key straight
    out of the file (the extra DragonSim columns are ignored, so standard
    5-column files work too) -- the original file is never modified
  * upserts a row in controller_accounts.db MATCHED BY TELEGRAM USER ID (then by
    phone): an existing account's session is replaced IN PLACE, keeping its id
    and its active/frozen flags, which is what drops the mobile session from the
    controller; an unknown account is inserted
  * stores the account's desktop api_id/app/device in the new per-account
    columns so the bot reconnects it under the identity it was authorized with
  * backs the DB up first, and warns about any account left with two rows

Usage
-----
    .venv/bin/python import_desktop_sessions.py --desktop-dir ./desktop_s \
        --db ./controller_accounts.db [--dry-run] [--verify] [--no-backup]

Run it with the controller STOPPED, then restart the controller so it reconnects
with the new sessions.
"""
import argparse
import glob
import json
import os
import shutil
import sqlite3
import sys
import time

from telethon.sessions import StringSession
from telethon.crypto import AuthKey

# The per-account identity columns the bot's init_db() also adds.
DEVICE_COL_TYPES = {
    "api_id": "INTEGER", "api_hash": "TEXT", "device_model": "TEXT",
    "system_version": "TEXT", "app_version": "TEXT", "lang_code": "TEXT",
    "system_lang_code": "TEXT",
}


def ensure_schema(conn):
    """Create the accounts table if missing and add the frozen + device columns,
    repeating the bot's own migration so this can run before or after the bot
    has been upgraded."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS accounts (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            label      TEXT,
            phone      TEXT,
            user_id    INTEGER,
            session    TEXT NOT NULL,
            active     INTEGER DEFAULT 0,
            added_at   TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
    if "frozen" not in cols:
        conn.execute("ALTER TABLE accounts ADD COLUMN frozen INTEGER DEFAULT 0")
    for col, coltype in DEVICE_COL_TYPES.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} {coltype}")


def session_to_string(session_path):
    """StringSession text for a DragonSim/standard .session file, or None if the
    file holds no usable authorization (empty husk / unauthorized)."""
    con = sqlite3.connect(session_path)
    try:
        row = con.execute(
            "SELECT dc_id, server_address, port, auth_key FROM sessions"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if not row:
        return None
    dc_id, server, port, auth_key = row
    if dc_id is None or not server or not auth_key:
        return None
    ss = StringSession()
    ss.set_dc(dc_id, server, port)
    ss.auth_key = AuthKey(data=bytes(auth_key))
    return ss.save()


def load_meta(json_path):
    try:
        with open(json_path) as f:
            return json.load(f)
    except Exception:
        return {}


def label_from(meta, phone):
    name = ((meta.get("first_name") or "") + " " +
            (meta.get("last_name") or "")).strip()
    if name:
        return name
    if meta.get("username"):
        return "@" + meta["username"]
    return phone


def find_existing(conn, user_id, candidates):
    """Row id of the account already in the DB -- by Telegram user id first
    (reliable), then by any phone spelling -- or None."""
    if user_id:
        r = conn.execute(
            "SELECT id FROM accounts WHERE user_id=?", (user_id,)
        ).fetchone()
        if r:
            return r[0]
    for cand in candidates:
        if not cand:
            continue
        r = conn.execute("SELECT id FROM accounts WHERE phone=?", (cand,)).fetchone()
        if r:
            return r[0]
    return None


def verify_session(string, meta):
    """Connect once under the account's own identity and confirm it is still
    authorized. Spends a real login, so it is off by default."""
    import asyncio
    from telethon import TelegramClient

    async def _check():
        client = TelegramClient(
            StringSession(string),
            int(meta.get("app_id") or 0) or None,
            meta.get("app_hash") or "",
            device_model=meta.get("device") or None,
            system_version=meta.get("sdk") or None,
            app_version=meta.get("app_version") or None,
            lang_code=meta.get("lang_code") or "en",
            system_lang_code=meta.get("system_lang_code") or "en",
        )
        try:
            await client.connect()
            return await client.is_user_authorized()
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    try:
        return asyncio.run(_check())
    except Exception as e:
        print(f"      verify error: {e!r}")
        return False


def dev_values(meta):
    return (
        meta.get("app_id"), meta.get("app_hash"), meta.get("device"),
        meta.get("sdk"), meta.get("app_version"), meta.get("lang_code"),
        meta.get("system_lang_code"),
    )


def main():
    ap = argparse.ArgumentParser(
        description="Import DragonSim desktop sessions into the controller DB."
    )
    ap.add_argument("--desktop-dir", default="./desktop_s",
                    help="folder of <phone>.session + <phone>.json (default ./desktop_s)")
    ap.add_argument("--db", default=os.environ.get("CONTROLLER_DB", "./controller_accounts.db"),
                    help="controller_accounts.db path")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would change, write nothing")
    ap.add_argument("--verify", action="store_true",
                    help="connect each session and skip dead ones (slow, spends a login)")
    ap.add_argument("--no-backup", action="store_true",
                    help="skip copying the DB to a .bak before writing")
    args = ap.parse_args()

    if not os.path.isdir(args.desktop_dir):
        sys.exit(f"desktop dir not found: {args.desktop_dir}")
    sessions = sorted(glob.glob(os.path.join(args.desktop_dir, "*.session")))
    if not sessions:
        sys.exit(f"no .session files in {args.desktop_dir}")
    print(f"Found {len(sessions)} desktop session file(s) in {args.desktop_dir}")
    if not os.path.exists(args.db):
        print(f"NOTE  {args.db} does not exist yet -- it will be created.")

    if not args.dry_run and not args.no_backup and os.path.exists(args.db):
        bak = f"{args.db}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(args.db, bak)
        print(f"Backed up DB -> {bak}")

    conn = sqlite3.connect(args.db)
    ensure_schema(conn)

    inserted = updated = skipped = 0
    for sess_path in sessions:
        phone_key = os.path.basename(sess_path)[: -len(".session")]
        meta = load_meta(os.path.join(args.desktop_dir, phone_key + ".json"))
        bare = str(meta.get("phone") or phone_key).lstrip("+")
        phone = "+" + bare
        user_id = meta.get("id")

        string = session_to_string(sess_path)
        if not string:
            print(f"[{phone_key}] SKIP -- no usable authorization in the .session")
            skipped += 1
            continue
        if args.verify and not verify_session(string, meta):
            print(f"[{phone_key}] SKIP -- session not authorized (verify)")
            skipped += 1
            continue

        label = label_from(meta, phone)
        dev = dev_values(meta)
        existing = find_existing(conn, user_id, {phone, bare, phone_key})

        if existing:
            if not args.dry_run:
                conn.execute(
                    "UPDATE accounts SET session=?, label=?, phone=?, user_id=?, "
                    "api_id=?, api_hash=?, device_model=?, system_version=?, "
                    "app_version=?, lang_code=?, system_lang_code=? WHERE id=?",
                    (string, label, phone, user_id, *dev, existing),
                )
            updated += 1
            print(f"[{phone_key}] UPDATE id={existing} <- desktop session ({label})")
        else:
            if not args.dry_run:
                conn.execute(
                    "INSERT INTO accounts (label, phone, user_id, session, active, "
                    "frozen, api_id, api_hash, device_model, system_version, "
                    "app_version, lang_code, system_lang_code) "
                    "VALUES (?,?,?,?,0,0,?,?,?,?,?,?,?)",
                    (label, phone, user_id, string, *dev),
                )
            inserted += 1
            print(f"[{phone_key}] INSERT new <- desktop session ({label})")

    if not args.dry_run:
        # Keep the bot's "first account is active" invariant.
        if not conn.execute("SELECT COUNT(*) FROM accounts WHERE active=1").fetchone()[0]:
            low = conn.execute("SELECT id FROM accounts ORDER BY id LIMIT 1").fetchone()
            if low:
                conn.execute("UPDATE accounts SET active=1 WHERE id=?", (low[0],))
        conn.commit()

    # Guard against the "still colliding because both copies are present" case:
    # any account that ended up with two rows means the swap did not merge and
    # the controller would run both logins.
    dups = conn.execute(
        "SELECT user_id, COUNT(*) c FROM accounts "
        "WHERE user_id IS NOT NULL GROUP BY user_id HAVING c > 1"
    ).fetchall()
    conn.close()

    print()
    print(f"{'DRY RUN -- nothing written. ' if args.dry_run else ''}"
          f"inserted {inserted}, updated {updated}, skipped {skipped}")
    if dups:
        print("\n⚠ WARNING: these Telegram user ids have MORE THAN ONE row -- "
              "the controller would run both logins and they can still collide. "
              "Remove the non-desktop duplicate (e.g. the bot's /removeaccount):")
        for uid, c in dups:
            print(f"   user_id {uid}: {c} rows")
    if not args.dry_run:
        print("\nNow restart the controller so it reconnects with the new sessions.")


if __name__ == "__main__":
    main()
