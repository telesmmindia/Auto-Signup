"""
Telegram account controller bot.

A single Telegram BOT (python-telegram-bot) through which you -- the master
admin -- log in your own Telegram USER accounts and drive the major things you
would otherwise do by hand in the Telegram app, on any of them:

  * add / remove / list your accounts   (log in by phone + code + 2FA)
  * send a message or a photo/file to any chat, user or channel
  * join / leave channels and groups (by @username or invite link)
  * change the account's name / bio / profile photo, forward a message,
    and show the account's own info
  * bump the VIEW count on a channel post
  * REACT to a post with an emoji

The view / react / join actions can run on the CURRENTLY SELECTED account, or on
EVERY logged-in account at once (`...all` commands) -- which is the point of a
multi-account controller.

This drives YOUR OWN accounts only. It stores each account as a Telethon
StringSession in a local SQLite file; nothing is sent anywhere except Telegram.

--------------------------------------------------------------------------------
SETUP
--------------------------------------------------------------------------------
1. A BOT token from @BotFather  -> TELEGRAM_BOT_TOKEN
2. Your Telegram numeric user id -> MASTER_ADMIN_ID   (ask @userinfobot)
3. API credentials from https://my.telegram.org -> API development tools
   (these log the USER accounts in; they are NOT the bot token):
       TELEGRAM_API_ID=1234567
       TELEGRAM_API_HASH=0123456789abcdef0123456789abcdef

   cp .env.controller.example .env.controller     # fill the four values in
   .venv/bin/python account_controller_bot.py --env .env.controller

--------------------------------------------------------------------------------
LOGGING AN ACCOUNT IN -- the one thing that trips people up
--------------------------------------------------------------------------------
When you /addaccount and Telegram texts you the login code, DO NOT type it as
"12345". Telegram watches for a login code sent inside a Telegram chat and
EXPIRES it the moment it sees one, so a plain code will always fail with "code
invalid". Send it with spaces or dashes between the digits instead:

       1 2 3 4 5        or       1-2-3-4-5

The bot strips those before signing in. (This is a real Telegram anti-theft
rule, not a bug here.)
--------------------------------------------------------------------------------
"""

import asyncio
import html
import json
import logging
import os
import random
import sqlite3
import sys
import tempfile
import time
from contextlib import asynccontextmanager

# --env <path> selects which env file to load -- same convention as the other
# bots in this repo. Parsed before anything imports settings.
_env_file = ".env.controller"
if "--env" in sys.argv:
    _env_file = sys.argv[sys.argv.index("--env") + 1]

from dotenv import load_dotenv

load_dotenv(_env_file, override=True)

from telegram import Update, BotCommand
from telegram.constants import ParseMode
from telegram.error import NetworkError, TimedOut, RetryAfter, Forbidden
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from telethon import TelegramClient, events, utils
from telethon.sessions import StringSession
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    FloodWaitError,
    PasswordHashInvalidError,
)
from telethon.tl.functions.account import UpdateProfileRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest
from telethon.tl.functions.messages import (
    ImportChatInviteRequest,
    CheckChatInviteRequest,
    GetMessagesViewsRequest,
    SendReactionRequest,
)
from telethon.tl.types import ReactionEmoji

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API_ID = int(os.environ.get("TELEGRAM_API_ID", "0") or "0")
API_HASH = os.environ.get("TELEGRAM_API_HASH", "").strip()
DB_PATH = os.environ.get("CONTROLLER_DB", "controller_accounts.db").strip()
# Fan-out commands (/viewall etc.) run this many accounts CONCURRENTLY per
# batch, then pause ALL_SPACING_SECS before the next batch. Bigger batch = the
# whole job finishes faster; the pause keeps Telegram's per-account rate limits
# happy. Because the account clients stay connected (see CLIENTS below), each
# action in a batch is just one request, so concurrency is cheap.
BATCH_SIZE = int(os.environ.get("CONTROLLER_BATCH_SIZE", "10") or "10")
ALL_SPACING_SECS = float(os.environ.get("CONTROLLER_ALL_SPACING_SECS", "2") or "2")
# How often the keepalive loop checks every account is still connected and
# reconnects any that dropped. Telethon also auto-reconnects on its own; this
# is the backstop that keeps accounts "actively polled" / online.
KEEPALIVE_SECS = float(os.environ.get("CONTROLLER_KEEPALIVE_SECS", "60") or "60")
# Initial connect is GRADUAL so a big roster doesn't open hundreds of logins
# from one IP in a burst (which Telegram flags): connect one account, wait
# CONNECT_SPACING_SECS, and pause CONNECT_BATCH_PAUSE_SECS every CONNECT_BATCH
# accounts. It runs in the background so the bot answers Telegram immediately.
CONNECT_BATCH = int(os.environ.get("CONTROLLER_CONNECT_BATCH", "10") or "10")
CONNECT_SPACING_SECS = float(os.environ.get("CONTROLLER_CONNECT_SPACING", "3") or "3")
CONNECT_BATCH_PAUSE_SECS = float(os.environ.get("CONTROLLER_CONNECT_BATCH_PAUSE", "45") or "45")
# How long a graceful shutdown is allowed to take before the process is forced
# out (see shutdown_watchdog). Generous enough for a real teardown of a big
# roster, short enough that a restart is never a wait.
SHUTDOWN_GRACE_SECS = float(os.environ.get("CONTROLLER_SHUTDOWN_GRACE", "45") or "45")
# How long the whole disconnect sweep in _post_shutdown may take.
DISCONNECT_TIMEOUT_SECS = float(os.environ.get("CONTROLLER_DISCONNECT_TIMEOUT", "20") or "20")

_master_raw = os.environ.get("MASTER_ADMIN_ID", "")
MASTER_IDS = {int(x) for x in _master_raw.replace(",", " ").split() if x.strip().isdigit()}

# Admins are added at RUNTIME by a master (/addadmin) and persisted here, so
# they survive a restart. Only a master can change this list; an admin may use
# every operational command but cannot manage admins or log accounts in/out.
ADMINS_FILE = os.environ.get("CONTROLLER_ADMINS_FILE", "controller_admins.json").strip()


def _load_admins():
    try:
        with open(ADMINS_FILE) as f:
            return {int(x) for x in json.load(f)}
    except Exception:
        return set()


def _save_admins(ids):
    tmp = ADMINS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sorted(ids), f)
    os.replace(tmp, ADMINS_FILE)


ADMIN_IDS = _load_admins()

# --------------------------------------------------------------------------- #
# Engagement settings -- the knobs for random views/reactions, speed variance,
# the reaction emoji set, and the auto-on-new-post switches. Persisted to JSON
# so they survive a restart and can be changed live from chat.
#   view_min/max, react_min/max : ABSOLUTE random count ranges (how many
#       accounts add a view / a reaction to a post each run).
#   delay_min/max : SPEED VARIANCE -- random seconds slept between drip batches.
#   react_emojis  : the pool each account randomly picks a reaction from.
#   auto_view/auto_react : fire automatically on every new post in a watched
#       channel (see /autowatch).
# --------------------------------------------------------------------------- #
SETTINGS_FILE = os.environ.get("CONTROLLER_SETTINGS_FILE", "controller_settings.json").strip()
# Telegram's reaction set uses the bare heart (U+2764), not the ❤️ emoji
# presentation (U+2764 U+FE0F) -- the latter is refused as an invalid reaction
# on some channels, so use the form that actually lands.
DEFAULT_EMOJIS = ["👍", "❤", "🔥", "🎉", "👏", "😁", "🥰"]
DEFAULT_SETTINGS = {
    "view_min": 100,
    "view_max": 300,
    "react_min": 30,
    "react_max": 80,
    "delay_min": 2.0,
    "delay_max": 8.0,
    "react_emojis": DEFAULT_EMOJIS,
    "auto_view": True,
    "auto_react": True,
}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except Exception:
        pass
    if not s.get("react_emojis"):
        s["react_emojis"] = list(DEFAULT_EMOJIS)
    return s


def save_settings(s):
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, ensure_ascii=False)
    os.replace(tmp, SETTINGS_FILE)


def update_settings(**kw):
    s = load_settings()
    s.update(kw)
    save_settings(s)
    return s


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("controller")
# Telethon is chatty at INFO; keep it to warnings.
logging.getLogger("telethon").setLevel(logging.WARNING)

# --------------------------------------------------------------------------- #
# Storage -- one SQLite table of accounts, each an encrypted-on-Telegram
# StringSession. "active" marks the account commands act on by default.
# --------------------------------------------------------------------------- #

def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _db() as conn:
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
        # Migration: "frozen" accounts are kept logged in but excluded from
        # every view/react/join fan-out (manual and auto). Added after the
        # table shipped, so old DB files auto-ALTER here.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        if "frozen" not in cols:
            conn.execute("ALTER TABLE accounts ADD COLUMN frozen INTEGER DEFAULT 0")
        # Migration: "revoked" marks a session Telegram no longer accepts --
        # logged out on the phone, or the authorization killed from another
        # device. That cannot heal: the account can only come back by being
        # re-added, so retrying it is pure waste. Until 2026-12-19 the
        # keepalive retried every such account every ~70s forever, and 10 of
        # them wrote ~65 MB of identical "is no longer authorized" warnings
        # into the log (INCIDENTS 2026-12-19). Both the keepalive and the
        # initial connect now skip a revoked row.
        #
        # This is NOT the same as "frozen". Frozen is a CHOICE (keep it logged
        # in, keep it out of fan-outs) and is reversible by /unfreeze; revoked
        # is a FACT about the session that we observed. Keep them separate --
        # merging them would make /unfreeze look like it could resurrect a dead
        # login.
        if "revoked" not in cols:
            conn.execute("ALTER TABLE accounts ADD COLUMN revoked INTEGER DEFAULT 0")
        # Per-account device/API identity. Sessions imported from the DragonSim
        # desktop generator (import_desktop_sessions.py) are authorized under
        # Telegram Desktop's api_id 2040 with a Windows fingerprint; reconnecting
        # them under the controller's own API_ID/device would show a different
        # app for the same authorization. These columns let each account come
        # back exactly as it was minted. NULL falls back to the global
        # API_ID/API_HASH and Telethon's default device -- i.e. every account
        # logged in here via /addaccount is unaffected.
        for _col, _type in (
            ("api_id", "INTEGER"), ("api_hash", "TEXT"),
            ("device_model", "TEXT"), ("system_version", "TEXT"),
            ("app_version", "TEXT"), ("lang_code", "TEXT"),
            ("system_lang_code", "TEXT"),
        ):
            if _col not in cols:
                conn.execute(f"ALTER TABLE accounts ADD COLUMN {_col} {_type}")
        # Channels watched for auto-views/auto-reactions. chat_id is the marked
        # peer id (-100...) that Telethon's NewMessage event reports, stored so
        # a new post can be matched without a lookup.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS autowatch (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_key    TEXT,
                chat_id     INTEGER UNIQUE,
                title       TEXT,
                notify_chat INTEGER,
                added_at    TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


def add_account(label, phone, user_id, session):
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO accounts (label, phone, user_id, session) VALUES (?,?,?,?)",
            (label, phone, user_id, session),
        )
        new_id = cur.lastrowid
        # First account added becomes active automatically.
        if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1:
            conn.execute("UPDATE accounts SET active=1 WHERE id=?", (new_id,))
        return new_id


def list_accounts():
    with _db() as conn:
        return conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()


def get_account(acc_id):
    with _db() as conn:
        return conn.execute("SELECT * FROM accounts WHERE id=?", (acc_id,)).fetchone()


def active_account():
    """The account that single-account commands (/me, /react, /send, …) act as.

    If NOTHING is marked active, pick one and mark it rather than refusing.
    Only the very first account ever added was auto-selected, and
    `remove_account()` promotes a successor -- but a bulk wipe done straight
    in the database bypasses both, which is what happened on 2026-12-20: 810
    accounts, not one of them active, so every single-account command answered
    "No active account." while the fan-outs worked fine (INCIDENTS 2026-12-20).
    Refusing was never useful there: any account would have done.

    Preference order, best first. A frozen account is deliberately out of the
    fan-out pool, so it is only taken when there is nothing better; a revoked
    one is last because the command will fail anyway -- but failing with "that
    session is no longer authorized" names the real problem, which a bare "no
    active account" does not.
    """
    with _db() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE active=1 LIMIT 1").fetchone()
        if row is not None:
            return row
        pick = None
        for where in ("revoked=0 AND frozen=0", "revoked=0", "frozen=0", "1=1"):
            try:
                pick = conn.execute(
                    f"SELECT * FROM accounts WHERE {where} ORDER BY id LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError:
                continue  # column missing on a DB read before init_db migrated
            if pick is not None:
                break
        if pick is None:
            return None  # genuinely no accounts at all
        conn.execute("UPDATE accounts SET active=0")
        conn.execute("UPDATE accounts SET active=1 WHERE id=?", (pick["id"],))
        log.info(
            "no account was active -- auto-selected %s (%s). /select changes it.",
            pick["id"], pick["label"],
        )
        return conn.execute(
            "SELECT * FROM accounts WHERE id=?", (pick["id"],)
        ).fetchone()


def set_active(acc_id):
    with _db() as conn:
        conn.execute("UPDATE accounts SET active=0")
        conn.execute("UPDATE accounts SET active=1 WHERE id=?", (acc_id,))


def remove_account(acc_id):
    with _db() as conn:
        was_active = conn.execute(
            "SELECT active FROM accounts WHERE id=?", (acc_id,)
        ).fetchone()
        conn.execute("DELETE FROM accounts WHERE id=?", (acc_id,))
        # If we removed the active one, promote the lowest remaining id.
        if was_active and was_active["active"]:
            nxt = conn.execute("SELECT id FROM accounts ORDER BY id LIMIT 1").fetchone()
            if nxt:
                conn.execute("UPDATE accounts SET active=1 WHERE id=?", (nxt["id"],))


def set_frozen(ids, frozen):
    """Freeze (exclude from fan-outs) or unfreeze the given account ids."""
    val = 1 if frozen else 0
    with _db() as conn:
        conn.executemany(
            "UPDATE accounts SET frozen=? WHERE id=?", [(val, i) for i in ids]
        )


def frozen_accounts():
    with _db() as conn:
        return conn.execute(
            "SELECT * FROM accounts WHERE frozen=1 ORDER BY id"
        ).fetchall()


def set_revoked(ids, revoked):
    """Mark the given account ids as revoked (dead session) or clear the mark.

    Clearing is what makes a false positive recoverable: `is_user_authorized()`
    returning False is a real answer from Telegram, not a network error (a
    network failure raises instead), but /revoked clear exists so nobody has to
    edit the database to give an account one more try."""
    val = 1 if revoked else 0
    with _db() as conn:
        conn.executemany(
            "UPDATE accounts SET revoked=? WHERE id=?", [(val, i) for i in ids]
        )


def revoked_accounts():
    with _db() as conn:
        return conn.execute(
            "SELECT * FROM accounts WHERE revoked=1 ORDER BY id"
        ).fetchall()


def _is_revoked(row):
    """True if this row is marked revoked. Tolerates a row read before the
    migration ran (sqlite3.Row raises IndexError on a missing column)."""
    try:
        return bool(row["revoked"])
    except (IndexError, KeyError):
        return False


# ---- auto-watch (channels monitored for auto-views/reactions) -------------- #

def add_watch(chat_key, chat_id, title, notify_chat):
    with _db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO autowatch (chat_key, chat_id, title, notify_chat) "
            "VALUES (?,?,?,?)",
            (chat_key, chat_id, title, notify_chat),
        )


def list_watches():
    with _db() as conn:
        return conn.execute("SELECT * FROM autowatch ORDER BY id").fetchall()


def remove_watch(chat_id):
    with _db() as conn:
        conn.execute("DELETE FROM autowatch WHERE chat_id=?", (chat_id,))


# --------------------------------------------------------------------------- #
# Telethon client helpers
# --------------------------------------------------------------------------- #

def _new_client(session_str="", *, api_id=None, api_hash=None,
                device_model=None, system_version=None, app_version=None,
                lang_code=None, system_lang_code=None):
    """A Telethon client bound to the current running asyncio loop (the one
    python-telegram-bot runs handlers in). auto_reconnect keeps it online.

    The api_*/device_* args let an imported desktop session reconnect under the
    exact identity it was authorized with (api_id 2040 + a Windows fingerprint
    for the DragonSim desktop sessions). Any left as None fall back to the
    global API_ID/API_HASH and Telethon's default device, so accounts logged in
    here via /addaccount are unchanged."""
    dev = {}
    if device_model:     dev["device_model"] = device_model
    if system_version:   dev["system_version"] = system_version
    if app_version:      dev["app_version"] = app_version
    if lang_code:        dev["lang_code"] = lang_code
    if system_lang_code: dev["system_lang_code"] = system_lang_code
    return TelegramClient(
        StringSession(session_str),
        int(api_id) if api_id else API_ID,
        api_hash or API_HASH,
        auto_reconnect=True, connection_retries=None, retry_delay=2,
        **dev,
    )


def _row_get(row, key, default=None):
    """Read a column that may be absent on a very old row or NULL on a new one."""
    try:
        v = row[key]
    except (IndexError, KeyError):
        return default
    return default if v is None else v


# --------------------------------------------------------------------------- #
# Live client pool. Every logged-in account is connected once and STAYS
# connected -- Telethon keeps the MTProto link open and receives updates, so
# the account shows as online/active and each action is a single request with
# no reconnect. CLIENTS maps account id -> connected TelegramClient.
# --------------------------------------------------------------------------- #
CLIENTS = {}


async def ensure_client(acc_row):
    """Return the pooled, connected, authorized client for this account,
    creating/connecting it on first use. Raises if the session is dead."""
    acc_id = acc_row["id"]
    client = CLIENTS.get(acc_id)
    if client is None:
        client = _new_client(
            acc_row["session"],
            api_id=_row_get(acc_row, "api_id"),
            api_hash=_row_get(acc_row, "api_hash"),
            device_model=_row_get(acc_row, "device_model"),
            system_version=_row_get(acc_row, "system_version"),
            app_version=_row_get(acc_row, "app_version"),
            lang_code=_row_get(acc_row, "lang_code"),
            system_lang_code=_row_get(acc_row, "system_lang_code"),
        )
        CLIENTS[acc_id] = client
    if not client.is_connected():
        await client.connect()
    if not await client.is_user_authorized():
        try:
            await client.disconnect()
        except Exception:
            pass
        CLIENTS.pop(acc_id, None)
        # Record the fact, so the keepalive and the initial connect stop
        # retrying a login that can never succeed again (INCIDENTS
        # 2026-12-19). Marking must not break the caller, so a DB failure here
        # is swallowed -- the raise below is what the caller is waiting for.
        try:
            set_revoked([acc_id], True)
        except Exception:
            log.warning("could not mark account %s revoked", acc_id)
        raise RuntimeError(
            f"account '{acc_row['label']}' is no longer authorized "
            f"(logged out or session revoked) -- remove and re-add it"
        )
    _attach_post_handler(client)
    return client


async def drop_client(acc_id):
    """Disconnect and forget a pooled client (used when an account is removed)."""
    client = CLIENTS.pop(acc_id, None)
    if client:
        try:
            await client.disconnect()
        except Exception:
            pass


@asynccontextmanager
async def account_client(acc_row):
    """Yield the pooled connected client for this account. It is NOT
    disconnected afterwards -- it stays live in the pool."""
    client = await ensure_client(acc_row)
    yield client


# True once the gradual initial connect has walked the whole roster. Until
# then the keepalive loop stays out of the way so it can't stampede the
# not-yet-connected accounts all at once.
_initial_connect_done = False

# True once python-telegram-bot has begun stopping. The background loops below
# read it so they stop opening NEW Telegram connections while the process is
# being torn down -- connecting an account during shutdown only creates one
# more client that then has to be disconnected.
_shutting_down = False


def _dump_pending_tasks():
    """Log what is still running. A hang that forces the watchdog's hand should
    leave behind the name of whatever was stuck, so the next one is diagnosed
    from the log instead of from guesswork."""
    try:
        tasks = [t for t in asyncio.all_tasks() if not t.done()]
    except Exception as e:  # no running loop
        log.warning("shutdown watchdog: could not list tasks: %s", e)
        return
    log.warning("shutdown watchdog: %d task(s) still pending", len(tasks))
    for t in tasks[:20]:
        try:
            stack = t.get_stack(limit=3)
            where = " <- ".join(
                f"{f.f_code.co_name}:{f.f_lineno}" for f in reversed(stack)
            ) or "no stack"
        except Exception:
            where = "stack unavailable"
        log.warning("  still running: %s -- %s", t.get_name(), where)


async def shutdown_watchdog(app):
    """Force the process out if a graceful shutdown stalls.

    PTB's shutdown can hang in places no hook of ours can reach, because they
    ARE the thing that hangs:

      * ``Application.stop()`` waits for the update queue to drain, so a single
        handler that never returns keeps the process alive indefinitely --
        observed 2026-12-19 and 2026-12-21, where "Application is stopping"
        was the last word for ~3 minutes until a ``kill -9``.
      * ``post_shutdown`` can hang too -- 2026-12-18, where stop() finished and
        "all accounts disconnected." never printed.

    Neither is reachable from post_stop or post_shutdown (both run after the
    stalling step), so this watches ``Application.running`` instead, which goes
    False the moment stop() begins. The wrapper script restarts the bot
    afterwards, so a forced exit costs one extra restart and nothing else --
    which is exactly what the manual ``kill -9`` was already doing, only now it
    happens by itself and writes down why.
    """
    global _shutting_down
    # post_init runs BEFORE Application.start(), so `running` is still False
    # here on a perfectly healthy boot. Waiting for it to go True first is what
    # separates "has not started yet" from "has stopped" -- without this the
    # watchdog declares a shutdown the instant it is created, stops the initial
    # connect, and force-exits 45s later, over and over.
    while not app.running:
        await asyncio.sleep(0.1)
    while app.running:
        await asyncio.sleep(0.5)
    _shutting_down = True
    log.info("shutdown started -- allowing %ss to finish cleanly", SHUTDOWN_GRACE_SECS)
    deadline = time.monotonic() + SHUTDOWN_GRACE_SECS
    while time.monotonic() < deadline:
        await asyncio.sleep(0.5)
    log.warning(
        "shutdown watchdog: still alive %ss after the stop began -- exiting now",
        SHUTDOWN_GRACE_SECS,
    )
    try:
        log.warning(
            "shutdown watchdog: %d update(s) still queued", app.update_queue.qsize()
        )
    except Exception:
        pass
    _dump_pending_tasks()
    logging.shutdown()  # flush the log file before the hard exit
    os._exit(0)


async def connect_all_accounts():
    """Bring every stored account online GRADUALLY (see the CONNECT_* config):
    one at a time with a gap, pausing between batches, so a big roster does not
    open hundreds of logins from one IP in a burst. Runs as a background task."""
    global _initial_connect_done
    # A revoked session cannot be connected, so it is not part of the roster
    # this walks -- otherwise every startup spends a CONNECT_SPACING_SECS gap
    # per dead account before reaching a live one.
    rows = [r for r in list_accounts() if not _is_revoked(r)]
    skipped = len(list_accounts()) - len(rows)
    if skipped:
        log.info("initial connect: skipping %d revoked account(s) -- /revoked", skipped)
    total = len(rows)
    up = 0
    for i, r in enumerate(rows, 1):
        if _shutting_down:
            log.info("initial connect: stopping at %d/%d -- shutting down", i - 1, total)
            return
        try:
            await ensure_client(r)
            up += 1
        except Exception as e:
            log.warning("could not connect account %s (%s): %s", r["id"], r["label"], e)
        if i % CONNECT_BATCH == 0 and i < total:
            log.info("initial connect: %d/%d online, pausing %ss", up, total, CONNECT_BATCH_PAUSE_SECS)
            await asyncio.sleep(CONNECT_BATCH_PAUSE_SECS)
        elif i < total:
            await asyncio.sleep(CONNECT_SPACING_SECS)
    _initial_connect_done = True
    log.info("initial connect complete: %d/%d online", up, total)


async def keepalive_loop():
    """Backstop that keeps every account connected. Telethon auto-reconnects on
    its own; this recovers a hard drop. It waits until the gradual initial
    connect has finished, then reconnects dropped accounts a few at a time."""
    while True:
        try:
            await asyncio.sleep(KEEPALIVE_SECS)
            if _shutting_down:
                break
            if not _initial_connect_done:
                continue  # let the gradual connector bring accounts up first
            for r in list_accounts():
                if _shutting_down:
                    break  # don't open new connections during a teardown
                if _is_revoked(r):
                    continue  # dead session: retrying it can never succeed
                c = CLIENTS.get(r["id"])
                if c is None or not c.is_connected():
                    try:
                        await ensure_client(r)
                        log.info("keepalive reconnected account %s (%s)", r["id"], r["label"])
                        await asyncio.sleep(CONNECT_SPACING_SECS)  # don't reconnect in a burst
                    except Exception as e:
                        log.warning("keepalive: account %s failed: %s", r["id"], e)
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.warning("keepalive loop error: %s", e)


# --------------------------------------------------------------------------- #
# Auto-engagement: watch channels and fire views/reactions on every new post.
#
# Every pooled client gets ONE NewMessage handler (added in ensure_client). A
# broadcast channel only pushes updates to accounts that are MEMBERS, so the
# first member-account to see a post triggers the run; _seen_posts dedupes so
# the same post isn't engaged once per member. WATCHED_IDS is the fast-path
# filter -- the handler returns instantly for any chat we don't watch.
# --------------------------------------------------------------------------- #
WATCHED_IDS = set()          # chat_id (-100...) of every watched channel
WATCHES_BY_ID = {}           # chat_id -> watch row dict (title, notify_chat)
_seen_posts = set()          # (chat_id, msg_id) already engaged, to dedupe
# Set at startup so the background new-post handler can message chats.
BOT = None


def refresh_watches():
    """Reload the watched-channel set from the DB into memory."""
    global WATCHED_IDS, WATCHES_BY_ID
    rows = list_watches()
    WATCHES_BY_ID = {r["chat_id"]: dict(r) for r in rows}
    WATCHED_IDS = set(WATCHES_BY_ID.keys())


def _attach_post_handler(client):
    """Register the new-post handler on a client exactly once."""
    if getattr(client, "_ctrl_handler_added", False):
        return
    client.add_event_handler(_on_new_post, events.NewMessage())
    client._ctrl_handler_added = True


async def _on_new_post(event):
    """Fires on any pooled account for every incoming message. We only act on
    new posts in watched channels, deduped across the accounts that saw it."""
    try:
        cid = event.chat_id
        if cid is None or cid not in WATCHED_IDS:
            return
        key = (cid, event.id)
        if key in _seen_posts:
            return
        if len(_seen_posts) > 20000:
            _seen_posts.clear()
        _seen_posts.add(key)
        s = load_settings()
        if not (s["auto_view"] or s["auto_react"]):
            return
        watch = WATCHES_BY_ID.get(cid)
        log.info("auto: new post in %s (%s/%s)", (watch or {}).get("title", cid), cid, event.id)
        asyncio.create_task(
            engage_post(
                cid,
                event.id,
                do_view=s["auto_view"],
                do_react=s["auto_react"],
                notify_chat=(watch or {}).get("notify_chat"),
                label=(watch or {}).get("title") or str(cid),
                source="auto",
            )
        )
    except Exception as e:
        log.warning("auto new-post handler error: %s", e)


# --------------------------------------------------------------------------- #
# Link / target parsing
# --------------------------------------------------------------------------- #

def parse_target(text):
    """Turn user input into something client.get_entity understands:
    @username, a bare username, a t.me/username link, a numeric id, or 'me'."""
    text = text.strip()
    if text.lower() == "me":
        return "me"
    if text.startswith("https://t.me/") or text.startswith("t.me/") or text.startswith("http://t.me/"):
        tail = text.split("t.me/", 1)[1].strip("/")
        # invite links are handled elsewhere; here we only want a plain peer
        if tail.startswith("+") or tail.startswith("joinchat/"):
            return text  # let the caller route it to the invite path
        return tail.split("/")[0]
    if text.lstrip("-").isdigit():
        return int(text)
    return text  # @name or bare name -- get_entity accepts both


def parse_post_link(text):
    """Split a post link into (peer, message_id).

    Supports  https://t.me/<username>/<id>   (public)
    and       https://t.me/c/<internal>/<id> (private; peer is the -100.. id).
    Returns (peer, msg_id) or raises ValueError.
    """
    text = text.strip()
    if "t.me/" not in text:
        raise ValueError("that is not a t.me post link")
    tail = text.split("t.me/", 1)[1].strip("/")
    parts = tail.split("/")
    if parts[0] == "c" and len(parts) >= 3:
        # private channel: t.me/c/1234567/89  ->  peer -1001234567, msg 89
        internal = int(parts[1])
        msg_id = int(parts[2])
        return int(f"-100{internal}"), msg_id
    if len(parts) >= 2 and parts[1].isdigit():
        return parts[0], int(parts[1])   # public: username + msg id
    raise ValueError("could not read a message id from that link")


def is_invite_link(text):
    text = text.strip()
    return "t.me/+" in text or "t.me/joinchat/" in text or text.startswith("+")


def invite_hash(text):
    text = text.strip()
    if "joinchat/" in text:
        return text.split("joinchat/", 1)[1].strip("/")
    if "t.me/+" in text:
        return text.split("t.me/+", 1)[1].strip("/")
    if text.startswith("+"):
        return text[1:]
    return text


# --------------------------------------------------------------------------- #
# Access control
# --------------------------------------------------------------------------- #

def is_master(uid):
    return uid in MASTER_IDS


def is_admin(uid):
    # A master is always an admin too.
    return uid in MASTER_IDS or uid in ADMIN_IDS


def require_master(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else 0
        if not is_master(uid):
            await update.message.reply_text(
                f"Only the master admin can do that. Your Telegram id is {uid}."
            )
            return
        return await func(update, context)
    return wrapper


def require_admin(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else 0
        if not is_admin(uid):
            await update.message.reply_text(
                f"Not authorized. Your Telegram id is {uid} -- "
                f"ask the master admin to add you."
            )
            return
        return await func(update, context)
    return wrapper


# --------------------------------------------------------------------------- #
# Per-user conversation state (login flow + multi-step actions)
# --------------------------------------------------------------------------- #
# pending[uid] = {"flow": <name>, ...}  -- a tiny state machine, same manual
# pattern the other bots in this repo use.
pending = {}


def _esc(s):
    return html.escape(str(s))


async def reply(update, text):
    # Telegram caps a message at 4096 chars; split on line boundaries so a
    # long listing (e.g. hundreds of accounts) is sent as several messages
    # instead of silently failing.
    limit = 4000
    if len(text) <= limit:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
        return
    chunk = ""
    for line in text.split("\n"):
        if chunk and len(chunk) + len(line) + 1 > limit:
            await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)
            chunk = line
        else:
            chunk = (chunk + "\n" + line) if chunk else line
    if chunk:
        await update.message.reply_text(chunk, parse_mode=ParseMode.HTML)


# --------------------------------------------------------------------------- #
# Commands: help / accounts
# --------------------------------------------------------------------------- #

HELP = """<b>Telegram Account Controller</b>

<b>Accounts</b> (who's logged in)
/addaccount – log in a new account (phone → code → 2FA)
/accounts – list accounts (❄️ = frozen, shows usable pool)
/select &lt;n&gt; – choose the active account
/removeaccount &lt;n&gt; – delete an account's session
/me – show the active account's own info

<b>Act on the ACTIVE account</b>
/send – send a message or photo/file to a chat
/join &lt;link&gt; – join a channel/group
/leave &lt;target&gt; – leave a channel/group
/forward – forward a message between chats
/setname &lt;first&gt; [last] – change the name
/setbio &lt;text&gt; – change the bio/about
/setphoto – change the profile photo (send a photo next)

<b>Engagement</b> (one post, many accounts)
/view &lt;post link&gt; – all accounts (or a count, or <code>random</code>)
/react &lt;post link&gt; &lt;emoji&gt; – emoji, count, or <code>random</code>
/viewall &lt;post link&gt; – add a view from every account
/reactall &lt;post link&gt; &lt;emoji&gt; – react from every account
/joinall &lt;link&gt; – join from every account
/boost &lt;post link&gt; – random views + random reactions, speed-varied

<b>Auto on new posts</b> (fires on each new post)
/autowatch add|remove|list &lt;channel&gt; – watch channels
/autoview on|off – auto-view every new post
/autoreact on|off – auto-react every new post
<i>Tip: /joinall the channel FIRST – only member accounts
receive its new posts.</i>

<b>Settings</b> (the random knobs)
/settings – show the current knobs
/setviews &lt;min&gt; &lt;max&gt; – random views per run
/setreacts &lt;min&gt; &lt;max&gt; – random reactions per run
/setspeed &lt;min&gt; &lt;max&gt; – seconds between batches (speed variance)
/setemojis 👍 ❤ 🔥 … – the random-reaction emoji set
  (<code>/setemojis default</code> resets)

<b>Freeze / active accounts</b>
/freeze &lt;id&gt;|&lt;a&gt;-&lt;b&gt;|all – pull accounts out of the pool
/unfreeze &lt;id&gt;|all – put them back
/frozen – list frozen accounts
/revoked – list dead sessions (not retried) · /revoked clear to retry them
<i>Example: /freeze 3-9 freezes accounts 3 through 9.</i>

<b>Admin management</b> (master only)
/addadmin &lt;id&gt; – let a Telegram id use the bot
/removeadmin &lt;id&gt; – revoke access
/admins – list master + admins

/cancel – abort the current step
"""


async def cmd_start(update, context):
    uid = update.effective_user.id if update.effective_user else 0
    if is_admin(uid):
        await reply(update, HELP)
    else:
        await reply(
            update,
            "This is a private account-controller bot.\n"
            f"Your Telegram id is <code>{uid}</code>.\n"
            "Ask the master admin to grant you access.",
        )


@require_admin
async def cmd_help(update, context):
    await reply(update, HELP)


# --------------------------------------------------------------------------- #
# Admin management (master only)
# --------------------------------------------------------------------------- #

@require_master
async def cmd_addadmin(update, context):
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await reply(update, "Usage: /addadmin &lt;telegram user id&gt;")
        return
    new_id = int(context.args[0])
    if new_id in MASTER_IDS:
        await reply(update, "That id is already the master admin.")
        return
    ADMIN_IDS.add(new_id)
    _save_admins(ADMIN_IDS)
    await reply(
        update, f"✅ Added admin <code>{new_id}</code>. They can now use the bot."
    )


@require_master
async def cmd_removeadmin(update, context):
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await reply(update, "Usage: /removeadmin &lt;telegram user id&gt;")
        return
    rid = int(context.args[0])
    if rid in ADMIN_IDS:
        ADMIN_IDS.discard(rid)
        _save_admins(ADMIN_IDS)
        await reply(update, f"✅ Removed admin <code>{rid}</code>.")
    else:
        await reply(update, "That id is not an admin.")


@require_master
async def cmd_admins(update, context):
    master = ", ".join(f"<code>{m}</code>" for m in sorted(MASTER_IDS))
    lines = [f"<b>Master admin:</b> {master}", "", "<b>Admins:</b>"]
    if ADMIN_IDS:
        lines.extend(f"<code>{a}</code>" for a in sorted(ADMIN_IDS))
    else:
        lines.append("none yet — add with /addadmin &lt;id&gt;")
    await reply(update, "\n".join(lines))


@require_admin
async def cmd_cancel(update, context):
    uid = update.effective_user.id
    st = pending.pop(uid, None)
    # tear down a half-finished login client
    if st and st.get("client"):
        try:
            await st["client"].disconnect()
        except Exception:
            pass
    await reply(update, "Cancelled." if st else "Nothing to cancel.")


@require_admin
async def cmd_accounts(update, context):
    rows = list_accounts()
    if not rows:
        await reply(update, "No accounts yet. Use /addaccount to log one in.")
        return
    total = len(rows)
    connected = sum(
        1 for c in CLIENTS.values() if c is not None and c.is_connected()
    )
    frozen_n = sum(1 for r in rows if r["frozen"])
    revoked_n = sum(1 for r in rows if _is_revoked(r))
    active = next((r for r in rows if r["active"]), None)
    lines = [
        "<b>Accounts</b>",
        f"total logged in: <b>{total}</b>",
        f"connected now: <b>{connected}/{total}</b>",
        f"usable pool: <b>{total - frozen_n}</b>" + (f" · ❄️ {frozen_n} frozen" if frozen_n else ""),
    ]
    if revoked_n:
        lines.append(f"💀 {revoked_n} revoked (dead session, not retried) — /revoked")
    if not _initial_connect_done:
        lines.append("<i>(still connecting the rest in the background…)</i>")
    if active:
        lines.append(
            f"active: <code>{active['id']}</code> · "
            f"{_esc(active['label'] or active['phone'] or '')}"
        )
    lines.append("")
    SHOW = 25
    for r in rows[:SHOW]:
        mark = " ✅" if r["active"] else ""
        c = CLIENTS.get(r["id"])
        dot = ("💀" if _is_revoked(r) else "❄️" if r["frozen"]
               else ("🟢" if (c is not None and c.is_connected()) else "⚪"))
        label = _esc(r["label"] or r["phone"] or "account")
        lines.append(f"{dot} <code>{r['id']}</code> · {label}{mark}")
    if total > SHOW:
        lines.append(f"\n…and {total - SHOW} more (🟢 connected · ❄️ frozen).")
    lines.append("Use /select &lt;n&gt; to switch the active account.")
    await reply(update, "\n".join(lines))


@require_admin
async def cmd_select(update, context):
    if not context.args or not context.args[0].isdigit():
        await reply(update, "Usage: /select &lt;account number&gt; (see /accounts)")
        return
    acc = get_account(int(context.args[0]))
    if not acc:
        await reply(update, "No account with that number.")
        return
    set_active(acc["id"])
    await reply(update, f"Active account is now <b>{_esc(acc['label'] or acc['phone'])}</b>.")


@require_admin
async def cmd_removeaccount(update, context):
    if not context.args or not context.args[0].isdigit():
        await reply(update, "Usage: /removeaccount &lt;account number&gt;")
        return
    acc = get_account(int(context.args[0]))
    if not acc:
        await reply(update, "No account with that number.")
        return
    await drop_client(acc["id"])
    remove_account(acc["id"])
    await reply(update, f"Removed <b>{_esc(acc['label'] or acc['phone'])}</b> and deleted its session.")


# --------------------------------------------------------------------------- #
# Login flow
# --------------------------------------------------------------------------- #

@require_admin
async def cmd_addaccount(update, context):
    uid = update.effective_user.id
    pending[uid] = {"flow": "login", "step": "phone"}
    await reply(
        update,
        "Send the account's phone number in full international format, "
        "e.g. <code>+919876543210</code>.\n\n/cancel to abort.",
    )


async def _login_phone(update, st, text):
    phone = text.strip().replace(" ", "")
    client = _new_client("")
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
    except FloodWaitError as e:
        await client.disconnect()
        pending.pop(update.effective_user.id, None)
        await reply(update, f"Telegram asked us to wait {e.seconds}s before sending a code. Try later.")
        return
    except Exception as e:
        await client.disconnect()
        pending.pop(update.effective_user.id, None)
        await reply(update, f"Could not send a code: {_esc(e)}")
        return
    st.update(client=client, phone=phone, hash=sent.phone_code_hash, step="code")
    await reply(
        update,
        "Code sent. ⚠️ Telegram EXPIRES a login code the instant it sees it "
        "typed plainly in a chat, so send it with spaces or dashes:\n\n"
        "<code>1 2 3 4 5</code>   or   <code>1-2-3-4-5</code>",
    )


async def _login_code(update, st, text):
    code = "".join(ch for ch in text if ch.isdigit())
    client = st["client"]
    try:
        await client.sign_in(phone=st["phone"], code=code, phone_code_hash=st["hash"])
    except SessionPasswordNeededError:
        st["step"] = "password"
        await reply(update, "This account has two-step verification. Send its password:")
        return
    except (PhoneCodeInvalidError, PhoneCodeExpiredError):
        await reply(
            update,
            "That code was invalid or expired. If you typed it as plain digits, "
            "Telegram killed it — /addaccount again and send it as <code>1 2 3 4 5</code>.",
        )
        await client.disconnect()
        pending.pop(update.effective_user.id, None)
        return
    except Exception as e:
        await reply(update, f"Sign-in failed: {_esc(e)}")
        await client.disconnect()
        pending.pop(update.effective_user.id, None)
        return
    await _login_finish(update, st)


async def _login_password(update, st, text):
    client = st["client"]
    try:
        await client.sign_in(password=text.strip())
    except PasswordHashInvalidError:
        await reply(update, "Wrong password. Send it again, or /cancel.")
        return
    except Exception as e:
        await reply(update, f"2FA sign-in failed: {_esc(e)}")
        await client.disconnect()
        pending.pop(update.effective_user.id, None)
        return
    await _login_finish(update, st)


async def _login_finish(update, st):
    client = st["client"]
    me = await client.get_me()
    label = (me.first_name or "") + ((" " + me.last_name) if me.last_name else "")
    label = label.strip() or (("@" + me.username) if me.username else st["phone"])
    session_str = client.session.save()
    acc_id = add_account(label, st["phone"], me.id, session_str)
    # Keep this freshly-authorized client live in the pool -- no reconnect needed.
    CLIENTS[acc_id] = client
    _attach_post_handler(client)
    pending.pop(update.effective_user.id, None)
    await reply(
        update,
        f"✅ Logged in <b>{_esc(label)}</b> as account <code>{acc_id}</code>.\n"
        f"See /accounts. It's active if it's your first one — /select to switch.",
    )


# --------------------------------------------------------------------------- #
# /send flow  (target -> content, where content may be text or media)
# --------------------------------------------------------------------------- #

@require_admin
async def cmd_send(update, context):
    if not active_account():
        await reply(update, "No active account. /addaccount first, or /select one.")
        return
    uid = update.effective_user.id
    pending[uid] = {"flow": "send", "step": "target"}
    await reply(
        update,
        "Who should the message go to? Send a @username, a t.me link, a numeric "
        "id, or <code>me</code> (saved messages).\n\n/cancel to abort.",
    )


async def _send_target(update, st, text):
    st["target"] = parse_target(text)
    st["step"] = "content"
    await reply(
        update,
        "Now send the message to deliver — plain text, or a photo/file "
        "(its caption is kept). /cancel to abort.",
    )


async def _download_incoming(update, context):
    """If the operator's message carries a photo/document, download it and
    return (path, caption). Otherwise (None, text)."""
    msg = update.message
    if msg.photo:
        f = await msg.photo[-1].get_file()
        path = os.path.join(tempfile.gettempdir(), f"ctrl_{int(time.time()*1000)}.jpg")
        await f.download_to_drive(path)
        return path, (msg.caption or "")
    if msg.document:
        f = await msg.document.get_file()
        name = msg.document.file_name or f"ctrl_{int(time.time()*1000)}"
        path = os.path.join(tempfile.gettempdir(), name)
        await f.download_to_drive(path)
        return path, (msg.caption or "")
    return None, (msg.text or "")


async def _send_content(update, context, st):
    path, body = await _download_incoming(update, context)
    acc = active_account()
    try:
        async with account_client(acc) as client:
            if path:
                await client.send_file(st["target"], path, caption=body or None)
            else:
                if not body:
                    await reply(update, "Nothing to send. Send text or a photo/file.")
                    return
                await client.send_message(st["target"], body)
    except FloodWaitError as e:
        await reply(update, f"Telegram flood wait: {e.seconds}s. Try later.")
        return
    except Exception as e:
        await reply(update, f"Send failed: {_esc(e)}")
        return
    finally:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
    pending.pop(update.effective_user.id, None)
    await reply(update, "✅ Sent.")


# --------------------------------------------------------------------------- #
# /forward flow
# --------------------------------------------------------------------------- #

@require_admin
async def cmd_forward(update, context):
    if not active_account():
        await reply(update, "No active account. /addaccount first.")
        return
    uid = update.effective_user.id
    pending[uid] = {"flow": "forward", "step": "src"}
    await reply(update, "Forward FROM where? Send the source chat (@username / link / id).")


async def _forward_step(update, st, text):
    if st["step"] == "src":
        st["src"] = parse_target(text)
        st["step"] = "msgid"
        await reply(update, "Message id to forward? (the number at the end of the post link)")
        return
    if st["step"] == "msgid":
        if not text.strip().lstrip("-").isdigit():
            await reply(update, "Send the numeric message id.")
            return
        st["msgid"] = int(text.strip())
        st["step"] = "dst"
        await reply(update, "Forward TO where? Send the destination chat.")
        return
    if st["step"] == "dst":
        st["dst"] = parse_target(text)
        acc = active_account()
        try:
            async with account_client(acc) as client:
                await client.forward_messages(st["dst"], st["msgid"], st["src"])
        except Exception as e:
            await reply(update, f"Forward failed: {_esc(e)}")
            pending.pop(update.effective_user.id, None)
            return
        pending.pop(update.effective_user.id, None)
        await reply(update, "✅ Forwarded.")


# --------------------------------------------------------------------------- #
# Profile actions
# --------------------------------------------------------------------------- #

@require_admin
async def cmd_me(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    try:
        async with account_client(acc) as client:
            me = await client.get_me()
    except Exception as e:
        await reply(update, f"Could not read the account: {_esc(e)}")
        return
    uname = ("@" + me.username) if me.username else "(none)"
    await reply(
        update,
        f"<b>Active account</b>\n"
        f"Name: {_esc((me.first_name or '') + ' ' + (me.last_name or ''))}\n"
        f"Username: {_esc(uname)}\n"
        f"Phone: {_esc(me.phone or acc['phone'] or '')}\n"
        f"User id: <code>{me.id}</code>",
    )


@require_admin
async def cmd_setname(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    if not context.args:
        await reply(update, "Usage: /setname &lt;first&gt; [last]")
        return
    first = context.args[0]
    last = " ".join(context.args[1:]) if len(context.args) > 1 else ""
    try:
        async with account_client(acc) as client:
            await client(UpdateProfileRequest(first_name=first, last_name=last))
    except Exception as e:
        await reply(update, f"Failed: {_esc(e)}")
        return
    await reply(update, f"✅ Name set to <b>{_esc((first + ' ' + last).strip())}</b>.")


@require_admin
async def cmd_setbio(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    bio = " ".join(context.args)
    if not bio:
        await reply(update, "Usage: /setbio &lt;text&gt;")
        return
    try:
        async with account_client(acc) as client:
            await client(UpdateProfileRequest(about=bio))
    except Exception as e:
        await reply(update, f"Failed: {_esc(e)}")
        return
    await reply(update, "✅ Bio updated.")


@require_admin
async def cmd_setphoto(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    pending[update.effective_user.id] = {"flow": "setphoto"}
    await reply(update, "Send the photo to use as the profile picture. /cancel to abort.")


async def _setphoto_content(update, context, st):
    msg = update.message
    if not msg.photo and not (msg.document and (msg.document.mime_type or "").startswith("image")):
        await reply(update, "That wasn't a photo. Send an image, or /cancel.")
        return
    path, _ = await _download_incoming(update, context)
    acc = active_account()
    try:
        async with account_client(acc) as client:
            uploaded = await client.upload_file(path)
            await client(UploadProfilePhotoRequest(file=uploaded))
    except Exception as e:
        await reply(update, f"Failed: {_esc(e)}")
        return
    finally:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
    pending.pop(update.effective_user.id, None)
    await reply(update, "✅ Profile photo updated.")


# --------------------------------------------------------------------------- #
# Join / leave
# --------------------------------------------------------------------------- #

async def _join_with(client, link):
    """Join a channel/group with one client. link may be @username, a public
    t.me link, or a private invite (t.me/+hash)."""
    if is_invite_link(link):
        h = invite_hash(link)
        try:
            await client(ImportChatInviteRequest(h))
            return "joined"
        except Exception as e:
            if "already" in str(e).lower():
                return "already in"
            raise
    target = parse_target(link)
    entity = await client.get_entity(target)
    await client(JoinChannelRequest(entity))
    return "joined"


@require_admin
async def cmd_join(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    if not context.args:
        await reply(update, "Usage: /join &lt;@username or invite link&gt;")
        return
    link = context.args[0]
    try:
        async with account_client(acc) as client:
            res = await _join_with(client, link)
    except Exception as e:
        await reply(update, f"Join failed: {_esc(e)}")
        return
    await reply(update, f"✅ {res.capitalize()}.")


@require_admin
async def cmd_leave(update, context):
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    if not context.args:
        await reply(update, "Usage: /leave &lt;@username / link / id&gt;")
        return
    try:
        async with account_client(acc) as client:
            entity = await client.get_entity(parse_target(context.args[0]))
            try:
                await client(LeaveChannelRequest(entity))
            except Exception:
                # groups that aren't channels: delete the dialog instead
                await client.delete_dialog(entity)
    except Exception as e:
        await reply(update, f"Leave failed: {_esc(e)}")
        return
    await reply(update, "✅ Left.")


# --------------------------------------------------------------------------- #
# View / react  (single active account, or all)
# --------------------------------------------------------------------------- #

async def _view_with(client, peer, msg_id):
    await client(GetMessagesViewsRequest(peer=peer, id=[msg_id], increment=True))


async def _react_with(client, peer, msg_id, emoji):
    await client(
        SendReactionRequest(
            peer=peer, msg_id=msg_id, reaction=[ReactionEmoji(emoticon=emoji)]
        )
    )


# --------------------------------------------------------------------------- #
# Engagement engine -- random count, random reactions, speed-variance drip.
# Shared by the manual /boost (and /view ... random, /react ... random) and by
# the automatic on-new-post path. FROZEN accounts are never used.
# --------------------------------------------------------------------------- #

def _pool(include_frozen=False, limit=None):
    """Usable accounts: non-frozen by default, connected ones first, then by id."""
    rows = [r for r in list_accounts() if include_frozen or not r["frozen"]]
    conn_ids = {
        r["id"]
        for r in rows
        if CLIENTS.get(r["id"]) is not None and CLIENTS[r["id"]].is_connected()
    }
    ordered = sorted(rows, key=lambda r: (0 if r["id"] in conn_ids else 1, r["id"]))
    return ordered[:limit] if limit else ordered


async def _notify(update, notify_chat, text):
    """Report to the operator (manual run) or the watch's chat (auto run)."""
    if update is not None:
        await reply(update, text)
        return
    if notify_chat and BOT is not None:
        try:
            await BOT.send_message(notify_chat, text, parse_mode=ParseMode.HTML)
            return
        except Exception as e:
            log.warning("could not notify %s: %s", notify_chat, e)
    log.info("engage: %s", text.replace("<b>", "").replace("</b>", ""))


async def _run_job(peer, msg_id, job):
    r = job["row"]
    try:
        client = await ensure_client(r)
        ent = await client.get_entity(peer)
        if job["view"]:
            await _view_with(client, ent, msg_id)
        if job["react"]:
            await _react_with(client, ent, msg_id, job["react"])
        return (True, r["label"], None)
    except FloodWaitError as e:
        return (False, _esc(r["label"]), f"flood wait {e.seconds}s")
    except Exception as e:
        return (False, _esc(r["label"]), str(e))


async def _drip(peer, msg_id, joblist, delay_min, delay_max):
    """Run the jobs BATCH_SIZE at a time, sleeping a RANDOM delay_min..delay_max
    seconds between batches (the speed variance)."""
    ok, fails = 0, []
    for i in range(0, len(joblist), BATCH_SIZE):
        batch = joblist[i : i + BATCH_SIZE]
        results = await asyncio.gather(*(_run_job(peer, msg_id, j) for j in batch))
        for success, label, err in results:
            if success:
                ok += 1
            else:
                fails.append(f"{label}: {_esc(err)}")
        if i + BATCH_SIZE < len(joblist):
            await asyncio.sleep(random.uniform(delay_min, delay_max))
    return ok, fails


async def engage_post(peer, msg_id, *, do_view, do_react, update=None,
                      notify_chat=None, label="", source="manual"):
    """Add a RANDOM number of views and/or reactions to one post, from a random
    subset of the non-frozen pool, dripped out with speed variance. Each
    reacting account picks a random emoji from the configured set."""
    s = load_settings()
    pool = _pool()
    if not pool:
        await _notify(update, notify_chat, "No usable accounts (all frozen or none logged in).")
        return

    def rand_count(lo, hi):
        lo = max(0, int(lo))
        hi = max(lo, int(hi))
        return min(random.randint(lo, hi), len(pool))

    jobs = {}
    n_view = n_react = 0
    if do_view:
        n_view = rand_count(s["view_min"], s["view_max"])
        for r in random.sample(pool, n_view):
            jobs.setdefault(r["id"], {"row": r, "view": False, "react": None})["view"] = True
    if do_react:
        emojis = s["react_emojis"] or DEFAULT_EMOJIS
        n_react = rand_count(s["react_min"], s["react_max"])
        for r in random.sample(pool, n_react):
            jobs.setdefault(r["id"], {"row": r, "view": False, "react": None})["react"] = random.choice(emojis)

    joblist = list(jobs.values())
    if not joblist:
        await _notify(update, notify_chat, "Nothing to do — view/react counts are 0.")
        return
    random.shuffle(joblist)

    tag = _esc(label) if label else "post"
    if source == "auto":
        await _notify(
            update, notify_chat,
            f"🤖 New post in <b>{tag}</b> — adding ~{n_view} views"
            + (f" + ~{n_react} reactions" if do_react else "") + ", dripping…",
        )
    else:
        await _notify(
            update, notify_chat,
            f"⚡ Boosting <b>{tag}</b>: {n_view} views"
            + (f" + {n_react} reactions" if do_react else "")
            + f" across {len(joblist)} account(s), "
            + f"{s['delay_min']:g}–{s['delay_max']:g}s between batches…",
        )

    ok, fails = await _drip(peer, msg_id, joblist, s["delay_min"], s["delay_max"])

    done = [f"✅ <b>{tag}</b>: {ok}/{len(joblist)} landed ({n_view} views"
            + (f", {n_react} reactions" if do_react else "") + ")."]
    if fails:
        done.append(f"<b>{len(fails)} failed</b> (first few):")
        done.extend(fails[:10])
    await _notify(update, notify_chat, "\n".join(done))


@require_admin
async def cmd_view(update, context):
    if not context.args:
        await reply(
            update,
            "Usage: /view &lt;post link&gt; [count | random]\n"
            "• no count → 1 view from the active account\n"
            "• count → that many accounts each add a view (e.g. /view &lt;link&gt; 500)\n"
            "• random → a random number of views with speed variance (see /settings)\n"
            "• /viewall &lt;link&gt; → every logged-in account",
        )
        return
    try:
        peer, msg_id = parse_post_link(context.args[0])
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
        return

    # random -> engagement engine (random count + speed variance).
    if len(context.args) >= 2 and context.args[1].lower() == "random":
        await engage_post(peer, msg_id, do_view=True, do_react=False,
                          update=update, label=context.args[0])
        return

    count = None
    if len(context.args) >= 2 and context.args[1].isdigit():
        count = int(context.args[1])

    # Count given -> fan the view out over that many accounts.
    if count and count > 1:
        rows = _accounts_connected_first(count)
        if len(rows) < count:
            await reply(
                update,
                f"Only {len(rows)} account(s) logged in; adding views from those.",
            )

        async def per(client):
            ent = await client.get_entity(peer)
            await _view_with(client, ent, msg_id)

        await _fan_out(update, "view", per, rows=rows)
        return

    # No count -> single active account.
    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    try:
        async with account_client(acc) as client:
            ent = await client.get_entity(peer)
            await _view_with(client, ent, msg_id)
    except Exception as e:
        await reply(update, f"View failed: {_esc(e)}")
        return
    await reply(
        update,
        "✅ View added (1 account). Add a number to use more, "
        "e.g. <code>/view &lt;link&gt; 500</code>.",
    )


@require_admin
async def cmd_react(update, context):
    if len(context.args) < 2:
        await reply(
            update,
            "Usage: /react &lt;post link&gt; &lt;emoji | random&gt; [count]\n"
            "• no count → active account only\n"
            "• count → that many accounts each react (e.g. /react &lt;link&gt; 👍 500)\n"
            "• random → random count, each account a random emoji (see /settings)",
        )
        return
    link, emoji = context.args[0], context.args[1]
    try:
        peer, msg_id = parse_post_link(link)
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
        return

    # random -> engagement engine (random count + random emoji per account).
    if emoji.lower() == "random":
        await engage_post(peer, msg_id, do_view=False, do_react=True,
                          update=update, label=link)
        return

    count = None
    if len(context.args) >= 3 and context.args[2].isdigit():
        count = int(context.args[2])

    if count and count > 1:
        rows = _accounts_connected_first(count)
        if len(rows) < count:
            await reply(
                update,
                f"Only {len(rows)} account(s) logged in; reacting from those.",
            )

        async def per(client):
            ent = await client.get_entity(peer)
            await _react_with(client, ent, msg_id, emoji)

        await _fan_out(update, f"react {emoji}", per, rows=rows)
        return

    acc = active_account()
    if not acc:
        await reply(update, "No active account.")
        return
    try:
        async with account_client(acc) as client:
            ent = await client.get_entity(peer)
            await _react_with(client, ent, msg_id, emoji)
    except Exception as e:
        await reply(update, f"React failed: {_esc(e)}")
        return
    await reply(update, f"✅ Reacted {emoji} (1 account).")


def _accounts_connected_first(limit=None):
    """Non-frozen accounts, currently-connected ones first (so a capped request
    uses live sessions before it has to dial cold ones), then by id."""
    return _pool(limit=limit)


async def _fan_out(update, action_name, per_account, rows=None):
    """Run per_account(client) over the given accounts (every NON-FROZEN stored
    account by default), BATCH_SIZE accounts concurrently per batch, and report
    an ok/failed tally. per_account must be an async fn taking a client."""
    if rows is None:
        rows = _pool()
    if not rows:
        await reply(update, "No usable accounts (all frozen or none logged in).")
        return
    await reply(
        update,
        f"Running <b>{action_name}</b> on {len(rows)} account(s), "
        f"{BATCH_SIZE} at a time…",
    )

    async def run_one(r):
        try:
            client = await ensure_client(r)
            await per_account(client)
            return (True, r, None)
        except FloodWaitError as e:
            return (False, r, f"flood wait {e.seconds}s")
        except Exception as e:
            return (False, r, str(e))

    ok, fails = 0, []
    for i in range(0, len(rows), BATCH_SIZE):
        batch = rows[i : i + BATCH_SIZE]
        results = await asyncio.gather(*(run_one(r) for r in batch))
        for success, r, err in results:
            if success:
                ok += 1
            else:
                fails.append(f"{_esc(r['label'])}: {_esc(err)}")
        if i + BATCH_SIZE < len(rows):
            await asyncio.sleep(ALL_SPACING_SECS)
    msg = [f"✅ {action_name}: {ok}/{len(rows)} succeeded."]
    if fails:
        msg.append("\n<b>Failed:</b>")
        msg.extend(fails[:20])
    await reply(update, "\n".join(msg))


@require_admin
async def cmd_viewall(update, context):
    if not context.args:
        await reply(update, "Usage: /viewall &lt;post link&gt;")
        return
    try:
        peer, msg_id = parse_post_link(context.args[0])
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
        return

    async def per(client):
        ent = await client.get_entity(peer)
        await _view_with(client, ent, msg_id)

    await _fan_out(update, "view", per)


@require_admin
async def cmd_reactall(update, context):
    if len(context.args) < 2:
        await reply(update, "Usage: /reactall &lt;post link&gt; &lt;emoji&gt;")
        return
    try:
        peer, msg_id = parse_post_link(context.args[0])
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
        return
    emoji = context.args[1]

    async def per(client):
        ent = await client.get_entity(peer)
        await _react_with(client, ent, msg_id, emoji)

    await _fan_out(update, f"react {emoji}", per)


@require_admin
async def cmd_joinall(update, context):
    if not context.args:
        await reply(update, "Usage: /joinall &lt;@username or invite link&gt;")
        return
    link = context.args[0]

    async def per(client):
        await _join_with(client, link)

    await _fan_out(update, "join", per)


# --------------------------------------------------------------------------- #
# /boost -- the manual combo: random views + random reactions, speed-varied.
# --------------------------------------------------------------------------- #

@require_admin
async def cmd_boost(update, context):
    if not context.args:
        await reply(
            update,
            "Usage: /boost &lt;post link&gt;\n"
            "Adds a RANDOM number of views + RANDOM reactions from the pool, "
            "dripped out with speed variance. Tune it all with /settings.",
        )
        return
    try:
        peer, msg_id = parse_post_link(context.args[0])
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
        return
    await engage_post(peer, msg_id, do_view=True, do_react=True,
                      update=update, label=context.args[0])


# --------------------------------------------------------------------------- #
# Freeze / unfreeze accounts (exclude from / return to the pool)
# --------------------------------------------------------------------------- #

def _parse_ids(args):
    """Parse '3', '3-9' (inclusive range), space-separated, into a set of ids."""
    ids = set()
    for a in args:
        a = a.strip()
        if "-" in a:
            lo, hi = a.split("-", 1)
            if lo.isdigit() and hi.isdigit():
                ids.update(range(int(lo), int(hi) + 1))
        elif a.isdigit():
            ids.add(int(a))
    return ids


@require_admin
async def cmd_freeze(update, context):
    if not context.args:
        await reply(
            update,
            "Usage: /freeze &lt;id&gt; [id ...] | &lt;a&gt;-&lt;b&gt; | all\n"
            "Frozen accounts stay logged in but are SKIPPED by every "
            "view/react/join (manual and auto).",
        )
        return
    existing = {r["id"] for r in list_accounts()}
    if context.args[0].lower() == "all":
        ids = set(existing)
    else:
        ids = _parse_ids(context.args) & existing
    if not ids:
        await reply(update, "No valid account ids. See /accounts.")
        return
    set_frozen(ids, True)
    await reply(
        update,
        f"❄️ Froze {len(ids)} account(s). Excluded from all views/reactions/joins "
        f"until /unfreeze. {len(existing) - len(frozen_accounts())} left in the pool.",
    )


@require_admin
async def cmd_unfreeze(update, context):
    if not context.args:
        await reply(update, "Usage: /unfreeze &lt;id&gt; [id ...] | &lt;a&gt;-&lt;b&gt; | all")
        return
    if context.args[0].lower() == "all":
        ids = {r["id"] for r in frozen_accounts()}
    else:
        ids = _parse_ids(context.args) & {r["id"] for r in list_accounts()}
    if not ids:
        await reply(update, "No matching accounts to unfreeze.")
        return
    set_frozen(ids, False)
    await reply(update, f"✅ Unfroze {len(ids)} account(s) — back in the pool.")


@require_admin
async def cmd_frozen(update, context):
    rows = frozen_accounts()
    if not rows:
        await reply(update, "No frozen accounts — the whole roster is in the pool.")
        return
    lines = [f"<b>Frozen accounts ({len(rows)})</b> — skipped by every fan-out:"]
    for r in rows[:50]:
        lines.append(f"❄️ <code>{r['id']}</code> · {_esc(r['label'] or r['phone'] or '')}")
    if len(rows) > 50:
        lines.append(f"…and {len(rows) - 50} more.")
    lines.append("\n/unfreeze &lt;id&gt; | all to restore.")
    await reply(update, "\n".join(lines))


async def cmd_revoked(update, context):
    """List accounts whose session Telegram has stopped accepting, or clear the
    mark so they get one more try.

    They are deliberately NOT deleted: the row still holds the label, phone and
    user id, which is what you need to re-add the account. /removeaccount is
    still the way to delete one."""
    args = context.args or []
    if args and args[0].lower() == "clear":
        rows = revoked_accounts()
        if not rows:
            await reply(update, "Nothing is marked revoked.")
            return
        set_revoked([r["id"] for r in rows], False)
        await reply(
            update,
            f"Cleared the revoked mark on <b>{len(rows)}</b> account(s). The "
            f"keepalive will try them again within a minute or so — any whose "
            f"session is still dead will be re-marked on the first attempt.",
        )
        return
    rows = revoked_accounts()
    if not rows:
        await reply(
            update,
            "No revoked accounts — every session is still accepted by Telegram.",
        )
        return
    lines = [
        f"<b>Revoked accounts ({len(rows)})</b> — Telegram no longer accepts "
        f"these sessions (logged out, or the authorization was killed). They "
        f"are skipped by the keepalive and the startup connect, so they no "
        f"longer retry forever:"
    ]
    for r in rows[:50]:
        lines.append(f"💀 <code>{r['id']}</code> · {_esc(r['label'] or r['phone'] or '')}")
    if len(rows) > 50:
        lines.append(f"…and {len(rows) - 50} more.")
    lines.append(
        "\nThey cannot be repaired — log the account in again with /addaccount, "
        "or drop the row with /removeaccount &lt;id&gt;."
        "\n/revoked clear gives them one more attempt."
    )
    await reply(update, "\n".join(lines))


# --------------------------------------------------------------------------- #
# Engagement settings commands
# --------------------------------------------------------------------------- #

def _two_nums(args, cast):
    if len(args) < 2:
        return None
    try:
        a, b = cast(args[0]), cast(args[1])
    except Exception:
        return None
    if a > b:
        a, b = b, a
    return a, b


def _onoff(args):
    if not args:
        return None
    v = args[0].lower()
    if v in ("on", "1", "yes", "true", "enable"):
        return True
    if v in ("off", "0", "no", "false", "disable"):
        return False
    return None


@require_admin
async def cmd_settings(update, context):
    s = load_settings()
    pool_n = len(_pool())
    frozen_n = len(frozen_accounts())
    await reply(
        update,
        "<b>Engagement settings</b>\n"
        f"Views per run: <b>{s['view_min']}–{s['view_max']}</b>  (/setviews min max)\n"
        f"Reactions per run: <b>{s['react_min']}–{s['react_max']}</b>  (/setreacts min max)\n"
        f"Speed variance: <b>{s['delay_min']:g}–{s['delay_max']:g}s</b> between batches of "
        f"{BATCH_SIZE}  (/setspeed min max)\n"
        f"Reaction emojis: {' '.join(s['react_emojis'])}  (/setemojis …)\n"
        f"Auto-view on new posts: <b>{'ON' if s['auto_view'] else 'OFF'}</b>  (/autoview on|off)\n"
        f"Auto-react on new posts: <b>{'ON' if s['auto_react'] else 'OFF'}</b>  (/autoreact on|off)\n"
        f"\nPool: <b>{pool_n}</b> usable, {frozen_n} frozen. Watched channels: "
        f"{len(list_watches())} (/autowatch).",
    )


@require_admin
async def cmd_setviews(update, context):
    v = _two_nums(context.args, int)
    if v is None or v[0] < 0:
        await reply(update, "Usage: /setviews &lt;min&gt; &lt;max&gt;  (e.g. /setviews 100 300)")
        return
    update_settings(view_min=v[0], view_max=v[1])
    await reply(update, f"✅ Views per run → {v[0]}–{v[1]} accounts.")


@require_admin
async def cmd_setreacts(update, context):
    v = _two_nums(context.args, int)
    if v is None or v[0] < 0:
        await reply(update, "Usage: /setreacts &lt;min&gt; &lt;max&gt;  (e.g. /setreacts 30 80)")
        return
    update_settings(react_min=v[0], react_max=v[1])
    await reply(update, f"✅ Reactions per run → {v[0]}–{v[1]} accounts.")


@require_admin
async def cmd_setspeed(update, context):
    v = _two_nums(context.args, float)
    if v is None or v[0] < 0:
        await reply(
            update,
            "Usage: /setspeed &lt;min&gt; &lt;max&gt; seconds between batches "
            "(e.g. /setspeed 2 8). Higher = more spread out / organic.",
        )
        return
    update_settings(delay_min=v[0], delay_max=v[1])
    await reply(update, f"✅ Speed variance → {v[0]:g}–{v[1]:g}s between batches.")


@require_admin
async def cmd_setemojis(update, context):
    if not context.args:
        s = load_settings()
        await reply(
            update,
            f"Current reaction set: {' '.join(s['react_emojis'])}\n"
            "Usage: /setemojis 👍 ❤️ 🔥 😁  (separate each with a SPACE)\n"
            "/setemojis default to reset.",
        )
        return
    if context.args[0].lower() == "default":
        update_settings(react_emojis=list(DEFAULT_EMOJIS))
        await reply(update, f"✅ Reset reaction set to {' '.join(DEFAULT_EMOJIS)}.")
        return
    emojis = [a for a in context.args if a.strip()]
    update_settings(react_emojis=emojis)
    await reply(update, f"✅ Reaction set → {' '.join(emojis)}")


@require_admin
async def cmd_autoview(update, context):
    v = _onoff(context.args)
    if v is None:
        s = load_settings()
        await reply(update, f"Auto-view is <b>{'ON' if s['auto_view'] else 'OFF'}</b>. Usage: /autoview on|off")
        return
    update_settings(auto_view=v)
    await reply(update, f"✅ Auto-view on new posts: <b>{'ON' if v else 'OFF'}</b>.")


@require_admin
async def cmd_autoreact(update, context):
    v = _onoff(context.args)
    if v is None:
        s = load_settings()
        await reply(update, f"Auto-react is <b>{'ON' if s['auto_react'] else 'OFF'}</b>. Usage: /autoreact on|off")
        return
    update_settings(auto_react=v)
    await reply(update, f"✅ Auto-react on new posts: <b>{'ON' if v else 'OFF'}</b>.")


# --------------------------------------------------------------------------- #
# /autowatch -- channels monitored for auto-views/reactions on every new post
# --------------------------------------------------------------------------- #

async def _any_client():
    """Any connected client, for resolving a channel. Falls back to connecting
    the first stored account if none are up yet."""
    for r in _pool(include_frozen=True):
        c = CLIENTS.get(r["id"])
        if c and c.is_connected():
            return c
    rows = list_accounts()
    if rows:
        try:
            return await ensure_client(rows[0])
        except Exception:
            return None
    return None


@require_admin
async def cmd_autowatch(update, context):
    args = context.args
    action = args[0].lower() if args else "list"

    if action == "list":
        rows = list_watches()
        if not rows:
            await reply(
                update,
                "No channels watched yet.\n"
                "/autowatch add &lt;@channel or link&gt; — new posts there then get "
                "auto views + reactions (toggle with /autoview, /autoreact; "
                "tune with /settings).",
            )
            return
        s = load_settings()
        lines = [
            f"<b>Watched channels ({len(rows)})</b> — "
            f"auto-view {'ON' if s['auto_view'] else 'OFF'}, "
            f"auto-react {'ON' if s['auto_react'] else 'OFF'}:"
        ]
        for r in rows:
            lines.append(f"• <b>{_esc(r['title'] or r['chat_key'])}</b> (<code>{r['chat_id']}</code>)")
        lines.append("\n/autowatch remove &lt;@channel&gt; to stop.")
        await reply(update, "\n".join(lines))
        return

    if action == "add":
        if len(args) < 2:
            await reply(update, "Usage: /autowatch add &lt;@channel or t.me link&gt;")
            return
        target = args[1]
        client = await _any_client()
        if client is None:
            await reply(update, "No connected account to resolve the channel. Log one in first.")
            return
        try:
            ent = await client.get_entity(parse_target(target))
            cid = utils.get_peer_id(ent)
            title = getattr(ent, "title", None) or getattr(ent, "username", None) or str(cid)
        except Exception as e:
            await reply(update, f"Could not resolve that channel: {_esc(e)}")
            return
        add_watch(target, cid, title, update.effective_chat.id)
        refresh_watches()
        await reply(
            update,
            f"👁️ Now watching <b>{_esc(title)}</b>. New posts will auto-engage.\n"
            f"⚠️ Make sure some accounts have JOINED it "
            f"(e.g. <code>/joinall {_esc(target)}</code>) — the bot only sees posts "
            f"through member accounts.",
        )
        return

    if action == "remove":
        if len(args) < 2:
            await reply(update, "Usage: /autowatch remove &lt;@channel or link&gt;")
            return
        target = args[1]
        rows = list_watches()
        match = next((r for r in rows if r["chat_key"] == target or r["title"] == target), None)
        if match is None:
            client = await _any_client()
            if client:
                try:
                    cid = utils.get_peer_id(await client.get_entity(parse_target(target)))
                    match = next((r for r in rows if r["chat_id"] == cid), None)
                except Exception:
                    pass
        if match is None:
            await reply(update, "No watched channel matches that. See /autowatch list.")
            return
        remove_watch(match["chat_id"])
        refresh_watches()
        await reply(update, f"✅ Stopped watching <b>{_esc(match['title'] or match['chat_key'])}</b>.")
        return

    await reply(update, "Usage: /autowatch [list | add &lt;channel&gt; | remove &lt;channel&gt;]")


# --------------------------------------------------------------------------- #
# Free-text router -- feeds the active conversation step
# --------------------------------------------------------------------------- #

@require_admin
async def on_message(update, context):
    uid = update.effective_user.id
    st = pending.get(uid)
    if not st:
        return  # not mid-flow; ignore stray text
    flow = st["flow"]
    text = update.message.text or update.message.caption or ""

    if flow == "login":
        if st["step"] == "phone":
            await _login_phone(update, st, text)
        elif st["step"] == "code":
            await _login_code(update, st, text)
        elif st["step"] == "password":
            await _login_password(update, st, text)
    elif flow == "send":
        if st["step"] == "target":
            await _send_target(update, st, text)
        elif st["step"] == "content":
            await _send_content(update, context, st)
    elif flow == "forward":
        await _forward_step(update, st, text)
    elif flow == "setphoto":
        await _setphoto_content(update, context, st)


# --------------------------------------------------------------------------- #
# Startup
# --------------------------------------------------------------------------- #

async def _post_init(app):
    global BOT
    BOT = app.bot
    refresh_watches()
    cmds = [
        BotCommand("addaccount", "log in a new account"),
        BotCommand("accounts", "list your accounts"),
        BotCommand("select", "choose the active account"),
        BotCommand("removeaccount", "delete an account"),
        BotCommand("me", "active account info"),
        BotCommand("send", "send a message/photo"),
        BotCommand("join", "join a channel/group"),
        BotCommand("leave", "leave a channel/group"),
        BotCommand("forward", "forward a message"),
        BotCommand("setname", "change the name"),
        BotCommand("setbio", "change the bio"),
        BotCommand("setphoto", "change the photo"),
        BotCommand("view", "add view(s) to a post"),
        BotCommand("react", "react to a post"),
        BotCommand("viewall", "view from all accounts"),
        BotCommand("reactall", "react from all accounts"),
        BotCommand("joinall", "join from all accounts"),
        BotCommand("boost", "random views + reactions"),
        BotCommand("settings", "show engagement settings"),
        BotCommand("setviews", "set random views range"),
        BotCommand("setreacts", "set random reactions range"),
        BotCommand("setspeed", "set speed variance"),
        BotCommand("setemojis", "set reaction emoji set"),
        BotCommand("autowatch", "watch channels for new posts"),
        BotCommand("autoview", "auto-view new posts on|off"),
        BotCommand("autoreact", "auto-react new posts on|off"),
        BotCommand("freeze", "pull accounts out of the pool"),
        BotCommand("unfreeze", "return accounts to the pool"),
        BotCommand("frozen", "list frozen accounts"),
        BotCommand("revoked", "list dead sessions (not retried)"),
        BotCommand("addadmin", "grant access (master)"),
        BotCommand("removeadmin", "revoke access (master)"),
        BotCommand("admins", "list admins (master)"),
        BotCommand("cancel", "abort current step"),
        BotCommand("help", "show help"),
    ]
    await app.bot.set_my_commands(cmds)
    # Bring accounts online GRADUALLY in the background (so the bot answers
    # Telegram at once), and start the keepalive backstop.
    app.bot_data["initial_connect_task"] = asyncio.create_task(connect_all_accounts())
    app.bot_data["keepalive_task"] = asyncio.create_task(keepalive_loop())
    app.bot_data["shutdown_watchdog_task"] = asyncio.create_task(shutdown_watchdog(app))
    log.info("startup: %d accounts to connect gradually (batch %d, %ss gap, %ss pause)",
             len(list_accounts()), CONNECT_BATCH, CONNECT_SPACING_SECS, CONNECT_BATCH_PAUSE_SECS)


async def _post_shutdown(app):
    """Disconnect every pooled client, under a deadline.

    This used to disconnect them ONE AT A TIME, which on a roster of several
    hundred is slow at best -- and on 2026-12-18 it hung outright: stop() had
    finished and "all accounts disconnected." never printed, because a single
    client's disconnect never returned and every other account was queued
    behind it. They are independent, so they go together now, and the whole
    sweep is bounded: the process is exiting either way, and an account that
    will not hang up is not worth staying alive for.
    """
    global _shutting_down
    _shutting_down = True
    for key in ("initial_connect_task", "keepalive_task"):
        task = app.bot_data.get(key)
        if task:
            task.cancel()
    acc_ids = list(CLIENTS.keys())
    started = time.monotonic()
    try:
        await asyncio.wait_for(
            asyncio.gather(*(drop_client(i) for i in acc_ids), return_exceptions=True),
            timeout=DISCONNECT_TIMEOUT_SECS,
        )
        log.info("all accounts disconnected (%d in %.1fs).", len(acc_ids), time.monotonic() - started)
    except asyncio.TimeoutError:
        # drop_client() removes an account from CLIENTS before it awaits the
        # disconnect, so the pool is no measure of who is still hanging on --
        # report what was asked rather than a number that reads as zero.
        log.warning(
            "disconnect sweep gave up after %ss -- %d account(s) had been asked "
            "to hang up; exiting anyway",
            DISCONNECT_TIMEOUT_SECS, len(acc_ids),
        )
    # Cancelled LAST, so the watchdog is still armed while the sweep above runs
    # -- that sweep is one of the places shutdown has actually hung.
    wd = app.bot_data.get("shutdown_watchdog_task")
    if wd:
        wd.cancel()


async def on_error(update, context):
    """Catch anything a handler raises, so a failure is logged with its
    traceback and the person who typed the command is told.

    Until 2026-12-19 no error handler was registered at all, so every failure
    printed `No error handlers are registered, logging exception.` and the
    chat got **silence** -- a command that blew up looked exactly like a
    command the bot had ignored. That is how the 18:57 network fault read on
    the day the bot went quiet (INCIDENTS 2026-12-19).

    Two rules matter here:

    * **This must never raise.** An error handler that fails is reported by
      another error handler; everything below is wrapped.
    * **A transport fault is not a bug and gets no chat message.** A
      NetworkError/TimedOut is Telegram's connection dropping -- the reply
      would very likely fail the same way, and PTB retries the call itself.
      Log it at WARNING and stop. Only a real exception earns a chat line.
    """
    err = context.error
    try:
        if isinstance(err, (NetworkError, TimedOut)):
            # Transport, not logic. Noisy if it hits a burst of updates, so no
            # traceback and no chat message -- the retry loop handles it.
            log.warning("network error while handling an update: %r", err)
            return
        if isinstance(err, RetryAfter):
            log.warning("Telegram rate limit: retry after %ss", getattr(err, "retry_after", "?"))
            return
        log.error("unhandled exception while handling an update", exc_info=err)
    except Exception:  # pragma: no cover -- logging must not take the bot down
        pass

    # Tell whoever typed it. Best effort: if this send fails too, swallow it,
    # or we are back to an error inside the error handler.
    try:
        if isinstance(update, Update) and update.effective_message is not None:
            if isinstance(err, Forbidden):
                return  # blocked us / left the chat -- nowhere to reply
            name = type(err).__name__ if err else "error"
            detail = _esc(str(err))[:300] if err else ""
            await update.effective_message.reply_text(
                f"⚠️ That command failed: <b>{_esc(name)}</b>"
                + (f"\n<code>{detail}</code>" if detail else "")
                + "\n\nThe full traceback is in the bot log. Nothing was "
                  "retried automatically — send the command again if it "
                  "should have worked.",
                parse_mode=ParseMode.HTML,
            )
    except Exception as e:
        log.warning("could not report the error to the chat: %r", e)


def main():
    if not BOT_TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN is not set (check your --env file).")
    if not API_ID or not API_HASH:
        sys.exit("TELEGRAM_API_ID / TELEGRAM_API_HASH not set (from my.telegram.org).")
    if not MASTER_IDS:
        sys.exit("MASTER_ADMIN_ID is not set.")
    init_db()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("addadmin", cmd_addadmin))
    app.add_handler(CommandHandler("removeadmin", cmd_removeadmin))
    app.add_handler(CommandHandler("admins", cmd_admins))
    app.add_handler(CommandHandler("addaccount", cmd_addaccount))
    app.add_handler(CommandHandler("accounts", cmd_accounts))
    app.add_handler(CommandHandler("select", cmd_select))
    app.add_handler(CommandHandler("removeaccount", cmd_removeaccount))
    app.add_handler(CommandHandler("me", cmd_me))
    app.add_handler(CommandHandler("send", cmd_send))
    app.add_handler(CommandHandler("join", cmd_join))
    app.add_handler(CommandHandler("leave", cmd_leave))
    app.add_handler(CommandHandler("forward", cmd_forward))
    app.add_handler(CommandHandler("setname", cmd_setname))
    app.add_handler(CommandHandler("setbio", cmd_setbio))
    app.add_handler(CommandHandler("setphoto", cmd_setphoto))
    app.add_handler(CommandHandler("view", cmd_view))
    app.add_handler(CommandHandler("react", cmd_react))
    app.add_handler(CommandHandler("viewall", cmd_viewall))
    app.add_handler(CommandHandler("reactall", cmd_reactall))
    app.add_handler(CommandHandler("joinall", cmd_joinall))
    app.add_handler(CommandHandler("boost", cmd_boost))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(CommandHandler("setviews", cmd_setviews))
    app.add_handler(CommandHandler("setreacts", cmd_setreacts))
    app.add_handler(CommandHandler("setspeed", cmd_setspeed))
    app.add_handler(CommandHandler("setemojis", cmd_setemojis))
    app.add_handler(CommandHandler("autowatch", cmd_autowatch))
    app.add_handler(CommandHandler("autoview", cmd_autoview))
    app.add_handler(CommandHandler("autoreact", cmd_autoreact))
    app.add_handler(CommandHandler("freeze", cmd_freeze))
    app.add_handler(CommandHandler("unfreeze", cmd_unfreeze))
    app.add_handler(CommandHandler("frozen", cmd_frozen))
    app.add_handler(CommandHandler("revoked", cmd_revoked))
    # free text / media that isn't a command feeds the active conversation step
    app.add_handler(MessageHandler(~filters.COMMAND, on_message))

    # Registered LAST so it covers every handler above. Without it PTB logs
    # "No error handlers are registered" and the chat gets nothing at all.
    app.add_error_handler(on_error)

    log.info("Account controller bot starting (db=%s).", DB_PATH)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
