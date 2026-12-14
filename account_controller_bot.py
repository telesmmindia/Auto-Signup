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
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from telethon import TelegramClient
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
    with _db() as conn:
        return conn.execute("SELECT * FROM accounts WHERE active=1 LIMIT 1").fetchone()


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


# --------------------------------------------------------------------------- #
# Telethon client helpers
# --------------------------------------------------------------------------- #

def _new_client(session_str=""):
    """A Telethon client bound to the current running asyncio loop (the one
    python-telegram-bot runs handlers in). auto_reconnect keeps it online."""
    return TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        auto_reconnect=True, connection_retries=None, retry_delay=2,
    )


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
        client = _new_client(acc_row["session"])
        CLIENTS[acc_id] = client
    if not client.is_connected():
        await client.connect()
    if not await client.is_user_authorized():
        try:
            await client.disconnect()
        except Exception:
            pass
        CLIENTS.pop(acc_id, None)
        raise RuntimeError(
            f"account '{acc_row['label']}' is no longer authorized "
            f"(logged out or session revoked) -- remove and re-add it"
        )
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


async def connect_all_accounts():
    """Bring every stored account online GRADUALLY (see the CONNECT_* config):
    one at a time with a gap, pausing between batches, so a big roster does not
    open hundreds of logins from one IP in a burst. Runs as a background task."""
    global _initial_connect_done
    rows = list_accounts()
    total = len(rows)
    up = 0
    for i, r in enumerate(rows, 1):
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
            if not _initial_connect_done:
                continue  # let the gradual connector bring accounts up first
            for r in list_accounts():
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

<b>Accounts</b>
/addaccount – log in a new account (phone → code → 2FA)
/accounts – list your logged-in accounts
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
/view &lt;post link&gt; – add 1 view to a post
/react &lt;post link&gt; &lt;emoji&gt; – react to a post

<b>Act on ALL accounts at once</b>
/viewall &lt;post link&gt; – add a view from every account
/reactall &lt;post link&gt; &lt;emoji&gt; – react from every account
/joinall &lt;link&gt; – join from every account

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
    active = next((r for r in rows if r["active"]), None)
    lines = [
        "<b>Accounts</b>",
        f"total logged in: <b>{total}</b>",
        f"connected now: <b>{connected}/{total}</b>",
    ]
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
        dot = "🟢" if (c is not None and c.is_connected()) else "⚪"
        label = _esc(r["label"] or r["phone"] or "account")
        lines.append(f"{dot} <code>{r['id']}</code> · {label}{mark}")
    if total > SHOW:
        lines.append(f"\n…and {total - SHOW} more (🟢 = connected).")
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


@require_master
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

@require_master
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


@require_admin
async def cmd_view(update, context):
    if not context.args:
        await reply(
            update,
            "Usage: /view &lt;post link&gt; [count]\n"
            "• no count → 1 view from the active account\n"
            "• count → that many accounts each add a view (e.g. /view &lt;link&gt; 500)\n"
            "• /viewall &lt;link&gt; → every logged-in account",
        )
        return
    try:
        peer, msg_id = parse_post_link(context.args[0])
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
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
            "Usage: /react &lt;post link&gt; &lt;emoji&gt; [count]\n"
            "• no count → active account only\n"
            "• count → that many accounts each react (e.g. /react &lt;link&gt; 👍 500)",
        )
        return
    link, emoji = context.args[0], context.args[1]
    try:
        peer, msg_id = parse_post_link(link)
    except Exception as e:
        await reply(update, f"Bad link: {_esc(e)}")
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
    """All accounts, currently-connected ones first (so a capped request uses
    live sessions before it has to dial cold ones), then by id."""
    rows = list_accounts()
    conn_ids = {
        r["id"]
        for r in rows
        if CLIENTS.get(r["id"]) is not None and CLIENTS[r["id"]].is_connected()
    }
    ordered = sorted(rows, key=lambda r: (0 if r["id"] in conn_ids else 1, r["id"]))
    return ordered[:limit] if limit else ordered


async def _fan_out(update, action_name, per_account, rows=None):
    """Run per_account(client) over the given accounts (EVERY stored account by
    default), BATCH_SIZE accounts concurrently per batch, and report an
    ok/failed tally. per_account must be an async fn taking a client."""
    if rows is None:
        rows = list_accounts()
    if not rows:
        await reply(update, "No accounts logged in.")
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
        BotCommand("view", "add a view to a post"),
        BotCommand("react", "react to a post"),
        BotCommand("viewall", "view from all accounts"),
        BotCommand("reactall", "react from all accounts"),
        BotCommand("joinall", "join from all accounts"),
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
    log.info("startup: %d accounts to connect gradually (batch %d, %ss gap, %ss pause)",
             len(list_accounts()), CONNECT_BATCH, CONNECT_SPACING_SECS, CONNECT_BATCH_PAUSE_SECS)


async def _post_shutdown(app):
    for key in ("initial_connect_task", "keepalive_task"):
        task = app.bot_data.get(key)
        if task:
            task.cancel()
    for acc_id in list(CLIENTS.keys()):
        await drop_client(acc_id)
    log.info("all accounts disconnected.")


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
    # free text / media that isn't a command feeds the active conversation step
    app.add_handler(MessageHandler(~filters.COMMAND, on_message))

    log.info("Account controller bot starting (db=%s).", DB_PATH)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
