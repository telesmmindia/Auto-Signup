"""
Telegram bot wrapper for the QA signup driver.

Two roles:
    master admin -> one or more, set via MASTER_ADMIN_ID in .env (comma- or
                    space-separated for several). Can do everything:
                    create/remove admins, set the GLOBAL proxy
                    and site URL (applies to every admin's signups), and
                    view/export all stored account data.
    admin        -> authorized by the master admin (/addadmin). Can run
                    /newacc, /cancel, and the /setphone family (see below) --
                    no proxy/URL/admin/data commands.
Anyone else gets an "unauthorized" reply showing their own Telegram user ID
so they can ask the master admin to add them. Telegram's native "/" command
menu is scoped per user (BotCommandScopeChat) so each role only ever *sees*
the commands it can actually run -- a random user's menu is empty.

Flow (continuous -- keeps going until /done or /cancel):
    /newacc  -> bot generates a random test identity, asks for a phone number
    (you send the phone number)
    -> bot fills + submits the signup form, asks for the OTP sent by SMS
    (you send the OTP)
    -> on success: just "Signup successful! (#id)" (no photo) plus the
       details as a one-row CSV file; on failure: the result screenshot,
       captioned with the details, plus that same CSV
    -> a NEW signup starts automatically right away (fresh identity, same
       "Send the phone number" prompt) -- only /newacc once per session,
       not once per account
    /done    -> stop after the signup currently in progress finishes (does
                not abort it; /cancel does that instead)

Master-only commands:
    /stats            -> counts of signups by status and by btag
    /stats <btag>     -> status breakdown for just that btag
    /list [N] [filters] -> most recent N stored accounts (default 10);
                         takes the same filter words as /export
    /photo <id>       -> resend a stored account's screenshot with its
                         details as the caption (id from /list)
    /export [filters] -> export as CSV; defaults to SUCCESSFUL signups
                         only. Filters combine in any order:
                           all | failed | phone_taken   -> status
                           today | yesterday | 7d |
                           2026-12-09 | 2026-12-01..2026-12-09  -> day(s)
                           btag=211079                  -> one link
                           site=cricmatch               -> one site
                           50                           -> row limit
                           https://example.com          -> exact site URL
                         e.g. /export btag=211079 today, /export all 7d.
                         /export help prints this list (master only)
    /setpassword <pw> -> fixed password for every future signup;
                         /setpassword --random reverts to a random one
    /password         -> show the current password mode
    /fast on|off      -> toggle HTTP-fast signup mode (no browser at all,
                         cricmatch247 only, ~10-20x faster; falls back to the
                         browser automatically for sites that don't support
                         it -- see CLAUDE.md)
    /fast             -> show the current fast-mode state
    /freenumber on|off -> toggle freeing the signup phone number: right after
                         a signup's OTP is verified, swap the account onto a
                         random throwaway number (cricmatch247 only), so the
                         real phone number just used can be reused for the
                         next signup -- see CLAUDE.md
    /freenumber       -> show the current free-number-mode state
    /setproxy <proxy> -> set the GLOBAL proxy for every admin's signups
                         (host:port, host:port:username:password, or a URL)
    /proxy            -> show the global proxy
    /clearproxy       -> clear the global proxy (direct connection)
    /testproxy [proxy] -> open the proxy in a browser context and report the
                         exit IP; tests the global proxy if none is given
    /proxycap [n|off] -> cap EACH proxy at n signup attempts per hour. Signups
      go to the least-used proxy under its cap, so a burst spreads across the
      pool instead of hammering one address. Counted from accounts.db, so a
      restart does not forget the hour. accounts.db records which proxy made
      each account (host:port, in the `proxy` column).
    /proxypool [p1 p2 ...|off] -> backup proxies for signups: when the site
                         blocks the current one, it rests and the next signup
                         uses the next proxy (shows the pool if no args)
    /seturl <url>     -> set the GLOBAL site URL for every admin's signups
    /url              -> show the global site URL
    /clearurl         -> reset to the default site URL
    /btag <code>      -> set just the btag query param on the global site
                         URL, keeping its scheme/host/path
    /btag             -> show the current btag
    /addadmin <id>    -> authorize a new admin
    /removeadmin <id> -> revoke an admin
    /admins           -> list current admins

Everyone (master + admins):
    /cancel           -> abandon an in-progress signup (also stops looping)
    /setphone <n> [n2] [n3] ... -> rotate through these real phone number(s)
                         for every future signup instead of asking each time
                         -- /newacc then skips straight to asking for the
                         OTP; pairs with free-number mode (on by default),
                         which frees a number again right after the signup
                         that used it, so it's ready by the time rotation
                         comes back around. /setphone --random reverts to
                         asking for a phone number each time (the default).
                         The MASTER's pool is the shared/default one, which
                         any admin inherits until they set their own -- a
                         plain ADMIN's /setphone instead creates their own
                         pool, EXCLUSIVE to them (never touches the master's
                         pool or another admin's)
    /addphone <number> / /delphone <number> -> add/remove one number from
                         the caller's own pool without replacing the rest
    /phone            -> show the pool that applies to the caller (their own
                         exclusive one if set, else the inherited shared one)

Setup:
    cp .env.example .env
    # edit .env: TELEGRAM_BOT_TOKEN from @BotFather, and MASTER_ADMIN_ID
    # (your own Telegram user ID -- message @userinfobot to get it)
    .venv/bin/python telegram_bot.py

One Chromium instance is launched when the bot starts and reused for every
signup -- each /newacc just opens a fresh, isolated browser context (like an
incognito window) instead of paying Chromium's ~1-3s process-launch cost on
every conversation. All Playwright calls run on one dedicated worker thread
(required by Playwright's sync API), so concurrent /newacc flows from
different chats are serialized rather than run in parallel; fine for a
personal QA bot, but worth knowing if several people use it at once.

Running one bot per site:
    This same script can run as two independent processes, one per site, so
    signups for different sites don't serialize on the same worker thread and
    each site gets its own bot identity/token in Telegram. Point each process
    at its own env file with --env, e.g.:

        cp .env.example .env.cricmatch
        cp .env.example .env.spin24star
        # edit each: a DIFFERENT TELEGRAM_BOT_TOKEN (from a second @BotFather
        # bot), BOT_SITE_URL for that site, and distinct ADMINS_FILE /
        # SETTINGS_FILE paths so the two processes never write the same file
        .venv/bin/python telegram_bot.py --env .env.cricmatch
        .venv/bin/python telegram_bot.py --env .env.spin24star   # separate terminal/tmux pane

    MASTER_ADMIN_ID can be the same value in both files (one operator running
    both bots); admin_ids are still separate files per instance, just seed
    them with the same IDs via /addadmin on each bot if you want the same
    people able to run both. accounts.db is shared (its url/referral_code
    columns already distinguish rows by site), so /list, /stats, and /export
    give you combined history across both bots by default.
"""
import asyncio
import functools
import html
import json
import logging
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, Error as PWError
from telegram import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, Update
from telegram.error import NetworkError, TimedOut
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

import db
from sites import profile_for, canonical_url
import mines
from main import (
    SHOTS_DIR, SITE_URL, _ANTI_THROTTLE_ARGS,
    capsolver_key, change_account_password_via_login, check_phone_taken,
    http_change_account_password,
    extract_referral_code, submit_otp, otp_outcome_message, register_block_message,
    fill_register_form, free_account_number, free_phone_number,
    gen_account, gen_password, otp_digit_count,
    http_fetch_csrf, http_free_phone_number, http_is_error, http_is_phone_taken,
    http_message_of, http_register_call, http_session_for, http_verify_signup_otp,
    is_waf_captcha, maybe_bridge_proxy,
    ensure_tracking_cookie, ensure_waf_cleared, new_site_context,
    open_signup_form, open_signup_modal,
    normalize_phone, parse_proxy, post_load_settle, read_result,
    seed_waf_token, signup_entry_url, signup_entry_wait,
    run_paired_hedge, save_screenshot, stop_bridge,
    submit_register, test_baccarat, wait_for_register_outcome,
)
from sites.games import BACCARAT, STOCKMARKET

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)
# httpx logs every Telegram API round-trip (getUpdates/sendMessage) at INFO,
# which buries the bot's own activity lines; keep only its warnings/errors.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# --env <path> selects which env file to load, so the same script can run as
# two (or more) independent bot processes -- one per site -- each with its own
# token/admins/settings. Defaults to ".env" for the single-bot case.
_env_file = ".env"
if "--env" in sys.argv:
    _idx = sys.argv.index("--env")
    if _idx + 1 < len(sys.argv):
        _env_file = sys.argv[_idx + 1]
# override=True: main.py (imported above) already ran its own bare
# load_dotenv() as an import-time side effect, which would otherwise win over
# an explicit --env file for any key both files define (dotenv's default is
# override=False, i.e. first load wins).
load_dotenv(_env_file, override=True)
# main.py read these into module constants at IMPORT time -- before the line
# above -- so a per-bot value in the --env file was silently ignored and every
# bot ran on main's defaults (found 2026-11-20: khelofun/spin24star/starexch
# set a 15-20s OTP wait and 8 login checks, the logs showed 60s and "1/2").
# main reads them as globals at call time, so re-binding them here is enough.
import main as _main_mod
for _k in ("HTTP_OTP_TIMEOUT_SECS", "HTTP_OTP_CONFIRM_LOGIN_TRIES",
           "HTTP_OTP_CONFIRM_LOGIN_GAP_SECS", "HTTP_PAGE_TIMEOUT_SECS",
           "HEDGE_MAX_BET_CLICKS"):
    if os.environ.get(_k, "").strip():
        setattr(_main_mod, _k, int(os.environ[_k]))
if os.environ.get("WAF_TOKEN_TTL_SECS", "").strip():
    _main_mod._WAF_TOKEN_TTL_SECS = int(os.environ["WAF_TOKEN_TTL_SECS"])
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
# The fixed top-level role(s). Set via .env, not changeable from the bot
# itself -- a compromised admin session should never be able to promote itself
# to master. MASTER_ADMIN_ID accepts one id or several, comma- or
# space-separated (multiple master admins); a single id behaves as before.
MASTER_ADMIN_IDS = set(
    os.environ.get("MASTER_ADMIN_ID", "").replace(",", " ").split()
)
# This instance's home site -- falls back to main.SITE_URL if unset, so a
# single-bot setup with a plain ".env" behaves exactly as before. Every
# fallback that used to read the bare SITE_URL import now reads this instead,
# so /clearurl and the default context.goto() target THIS bot's own site, not
# necessarily main.py's cricmatch247 default.
BOT_SITE_URL = os.environ.get("BOT_SITE_URL") or SITE_URL
# Which command set this instance exposes, so signup and casino/gameplay can
# run as SEPARATE bots (each with its own token) instead of one bot doing
# both. "signup" = signup flow + account data + settings; "gameplay" = the
# casino commands (/testbaccarat, /pair, /run, ...); "all" (the default)
# keeps the old everything-in-one-bot behavior. Unregistered commands simply
# don't exist on that instance -- Telegram replies nothing for them -- and
# the "/" menus only show what the instance actually has.
BOT_MODE = (os.environ.get("BOT_MODE") or "all").strip().lower()
if BOT_MODE not in ("all", "signup", "gameplay", "stockmarket", "password",
                    "mines"):
    raise SystemExit(
        f"BOT_MODE must be 'signup', 'gameplay', 'stockmarket', 'password', "
        f"'mines', or 'all' (got {BOT_MODE!r})")
SIGNUP_ENABLED = BOT_MODE in ("all", "signup")
# "gameplay" = the original Evolution Baccarat hedge; "stockmarket" = the same
# pair/run commands driving Evolution Stock Market Live (UP vs DOWN) instead.
# They are separate modes rather than a flag on /run because the game is fixed
# per instance, exactly like BOT_SITE_URL fixes the site -- so /run needs no
# extra argument and run_cmd stays a single implementation.
GAMEPLAY_ENABLED = BOT_MODE in ("all", "gameplay")
STOCKMARKET_ENABLED = BOT_MODE == "stockmarket"
HEDGE_ENABLED = GAMEPLAY_ENABLED or STOCKMARKET_ENABLED
RUN_GAME = STOCKMARKET if STOCKMARKET_ENABLED else BACCARAT
# Exclusive mode, like "stockmarket" -- deliberately NOT part of "all", so a
# plain single-bot `.env` setup never accidentally exposes a command that
# mutates a real account's login credential.
PASSWORD_ENABLED = BOT_MODE == "password"
# Exclusive mode, like "stockmarket" and "password", and for a sharper reason
# than either: Mines is not a hedge. It is ONE account wagering against
# itself, so it shares no command, no store and no engine with /pair -- the
# pair commands would be meaningless here, and /run means something different
# enough that having both on one instance would be a footgun. The engine is
# mines.py (Spribe's client), not main.py's Evolution one.
MINES_ENABLED = BOT_MODE == "mines"
# How many signups this bot instance can run at once. Each slot is its own
# Chromium process + dedicated worker thread (see the worker-pool comment
# below) -- raising this increases real request concurrency against the
# target site, so it should track how many *distinct* proxies/IPs are
# actually available, not just "more is faster". Defaults to 1 (old
# single-worker behavior) if unset.
BOT_CONCURRENCY = max(1, int(os.environ.get("BOT_CONCURRENCY", "1")))

# Pause before a continuous-mode loop (see /newacc) auto-restarts the NEXT
# round, but only when a fixed phone pool is set (/setphone) -- see
# _auto_restart() below. That round's own register call fires automatically,
# with no human typing a phone number to pace it, so back-to-back rounds can
# both re-hit a number the site hasn't finished processing the free-number
# swap for yet ("already in use") and trip WAF/rate-limit blocks on the
# register endpoint itself. Added 2026-07-25 after live testing (see
# CLAUDE.md) still occasionally hit "already in use" even with generous
# free-number retry budgets -- this buys the site extra settle time on top of
# that. Env-overridable for tuning without a code change.
ROUND_COOLDOWN_SECS = float(os.environ.get("ROUND_COOLDOWN_SECS", "12"))

# How long a proxy the site has firewall-blocked (main.is_edge_block: a bare
# 403 on the register POST) is rested before signups use it again. The block
# lifted on its own in ~5 minutes in the 2026-10-04 spin24star logs; 10
# leaves margin, and every attempt made INTO a block seems to extend it.
PROXY_BLOCK_REST_SECS = float(os.environ.get("PROXY_BLOCK_REST_SECS", "600"))
# Attempts ONE proxy may make per hour. 0 = no cap, which is the behaviour
# every instance had before 2026-11-13; the live signup bots set a real
# number in their settings file (/proxycap shows and changes it).
PROXY_HOURLY_CAP_DEFAULT = int(os.environ.get("PROXY_HOURLY_CAP", "0") or 0)
# How often a lane re-checks for a free proxy, and how long it waits in total
# before giving the round back to the operator.
PROXY_WAIT_POLL_SECS = float(os.environ.get("PROXY_WAIT_POLL_SECS", "60"))
PROXY_WAIT_CEILING_SECS = float(os.environ.get("PROXY_WAIT_CEILING_SECS", "3900"))

# Shared across handlers; all handler coroutines run on the same asyncio event
# loop thread, so one sqlite3 connection is safe to reuse.
conn = db.get_connection()

# chat_id -> {sub_id: Session}, for signups currently in progress. A chat can
# run several signups at once (see /newacc <n>) -- each gets its own sub_id
# (1, 2, 3, ...) so replies can be routed to the right one via a leading
# "<sub_id> " prefix. When only one sub_id is active in a chat, the prefix is
# optional (a bare phone/OTP routes to that one session).
sessions = {}
# (chat_id, sub_id) pairs currently in continuous mode: that lane
# auto-restarts a fresh signup after each one finishes, until /done or
# /cancel removes it from this set.
looping_chats = set()
# chat_ids awaiting "<username> <current_password> [new_password]" after
# /cp -- see cp_cmd()/handle_cp_message() below.
pending_changepassword = set()
# Hard ceiling on /newacc <n> so a fat-fingered count can't spawn an
# unreasonable number of Chromium contexts at once.
MAX_PARALLEL_NEWACC = 10

# Paired-hedge run state. Each /run now drives two fully independent,
# temporary browsers of its own (see run_paired_hedge in main.py) rather than
# sharing slot 0 -- so several /run calls for DIFFERENT pairs can execute
# truly in parallel, each on its own worker thread in _run_executor, without
# fighting over a browser or a thread. _active_runs maps pair_id (str) ->
# that run's threading.Event, set by /stoprun to ask it to stop after the
# current round. A pair already present in _active_runs refuses a second
# concurrent /run for the SAME pair -- betting the same two accounts from two
# contexts at once would corrupt both runs' hedge and isn't a "more
# parallelism" case, it's a conflict.
_active_runs = {}  # pair_id (str) -> threading.Event
# Hard ceiling on how many /run calls can be in flight at once. Real limits in
# practice come from proxy/IP diversity and box resources (2 browsers per
# run), so this just guards against an accidental pile-up; raise via env if
# you have the proxies/hardware for more.
MAX_CONCURRENT_RUNS = max(1, int(os.environ.get("MAX_CONCURRENT_RUNS", "3")))
_run_executor = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_RUNS)

# --- Spreading hedge runs over several exit IPs -------------------------
#
# A /run logs in TWICE (one account per side) through ONE address, and these
# sites block LOGINS per exit IP, not per account. With a single proxy every
# concurrent run piles onto the same address: on 2026-11-29 and again
# 2026-11-30 four spin24star pairs started together put 8 logins plus retries
# through one IP and the site cut it off for new logins -- while the pairs
# ALREADY seated kept hedging happily, which is the tell that it is the login
# door and not the accounts. (The same pair had finished a clean 50/50 run
# three minutes earlier.) See INCIDENTS.md 2026-11-30.
#
# So each run is given its own address. HEDGE_PROXY_FILE is one proxy per
# line in proxies.residential.txt's format; it is RE-READ on every /run (the
# way Mines re-reads its pool) so adding an IP needs no restart. Unset, the
# behaviour is exactly what it was: every run uses /setproxy's proxy.
#
# HEDGE_RUNS_PER_PROXY (default 1) is the real safety rule, not the file
# itself: "one pair's worth of logins per address at a time" is the measured
# limit, so with N addresses at most N runs start. A /run beyond that is
# REFUSED with a clear message rather than queued -- queueing would hold a
# slot open and the operator cannot see why nothing is happening. Raising
# MAX_CONCURRENT_RUNS above the number of addresses no longer silently
# recreates the outage; it just means the extra runs are turned away.
HEDGE_PROXY_FILE = (os.environ.get("HEDGE_PROXY_FILE") or "").strip()
HEDGE_RUNS_PER_PROXY = max(1, int(os.environ.get("HEDGE_RUNS_PER_PROXY", "1")))


def _load_hedge_proxies():
    """The hedge proxy pool, in file order, re-read from disk on every call.

    Blank lines and # comments are skipped. Returns [] when no file is
    configured or it cannot be read -- callers then fall back to the single
    /setproxy address, i.e. the pre-2026-11-30 behaviour."""
    if not HEDGE_PROXY_FILE:
        return []
    try:
        with open(HEDGE_PROXY_FILE) as fh:
            lines = [ln.strip() for ln in fh]
    except OSError as e:
        logger.warning("Could not read HEDGE_PROXY_FILE %s (%s) -- "
                       "falling back to the single /setproxy address.",
                       HEDGE_PROXY_FILE, e)
        return []
    return [ln for ln in lines if ln and not ln.startswith("#")]


def _pick_hedge_proxies():
    """Pick ONE address per SIDE for a new run: (banker, player, reason).

    A /run is two logins seconds apart, and these sites count logins per exit
    IP -- so one address per run was already at the measured limit before any
    retry, and the operator's symptom (2026-12-19) was exactly that: with both
    IDs on one address, one side seats and the other does not. One address per
    ID halves the per-IP login rate for a run and makes a seat failure point
    at a single address.

    With fewer than two addresses in the pool (or no pool at all) both sides
    share one, which is the pre-2026-12-19 behaviour byte for byte. Note the
    cap therefore bites twice as early: N addresses now carry N/2 concurrent
    runs, not N. That is the point -- the old count was lending each run two
    logins' worth of one address.

    Returns (banker_proxy, player_proxy, None) on success and
    (None, None, reason) when the pool cannot feed another run."""
    pool = _load_hedge_proxies()
    if len(pool) < 2:
        one, why = _pick_hedge_proxy()
        return (None, None, why) if why else (one, one, None)
    in_use = {}
    for rec in _active_runs.values():
        for raw in rec.get("proxies") or ([rec["proxy"]] if rec.get("proxy") else []):
            in_use[raw] = in_use.get(raw, 0) + 1
    free = [p for p in pool if in_use.get(p, 0) < HEDGE_RUNS_PER_PROXY]
    if len(free) < 2:
        return None, None, (
            f"only {len(free)} of {len(pool)} proxy address(es) are free and a "
            f"run needs 2 (one per ID), at {HEDGE_RUNS_PER_PROXY} run(s) each")
    free.sort(key=lambda p: (in_use.get(p, 0), pool.index(p)))
    return free[0], free[1], None


def _pick_hedge_proxy():
    """Pick the least-busy address for a new run, or None if all are at cap.

    "Busy" is counted from _active_runs, which is the live truth about what is
    logged in right now -- not a timer and not a file, so a run that ends
    early frees its address immediately. Ties go to file order, so the pool
    can be ordered least-loaded-first the way proxies.residential.txt is.

    Returns (proxy, None) on success and (None, reason) when every address
    already carries HEDGE_RUNS_PER_PROXY runs. With no pool configured it
    returns the /setproxy address unconditionally -- the old behaviour, where
    the operator is the one rationing the IP."""
    pool = _load_hedge_proxies()
    if not pool:
        return global_settings.get("proxy"), None
    in_use = {}
    for rec in _active_runs.values():
        for raw in rec.get("proxies") or ([rec["proxy"]] if rec.get("proxy") else []):
            in_use[raw] = in_use.get(raw, 0) + 1
    free = [p for p in pool if in_use.get(p, 0) < HEDGE_RUNS_PER_PROXY]
    if not free:
        return None, (
            f"all {len(pool)} proxy address(es) are already carrying "
            f"{HEDGE_RUNS_PER_PROXY} run(s) each")
    free.sort(key=lambda p: (in_use.get(p, 0), pool.index(p)))
    return free[0], None


# Telegram user IDs (str) the master admin has authorized, persisted across
# restarts. Gitignored -- this is access-control state, not project content.
# Overridable via ADMINS_FILE in .env so two bot processes running out of the
# same directory (one per site) don't clobber each other's admin list on
# every write -- each instance gets its own file, even if seeded with the
# same IDs to keep admin access "shared" in practice.
ADMINS_FILE = Path(os.environ.get("ADMINS_FILE", "admins.json"))
# Proxy/URL are GLOBAL PER BOT INSTANCE (master-controlled, apply to every
# admin's signups on this bot), not per-chat -- {"proxy": "...", "url": "..."}.
# Overridable via SETTINGS_FILE for the same reason as ADMINS_FILE above.
SETTINGS_FILE = Path(os.environ.get("SETTINGS_FILE", "bot_settings.json"))
# Account "pairs" for hedge betting (see /pair, /run). Overridable per bot
# instance for the same reason as ADMINS_FILE/SETTINGS_FILE above. Stores
# plaintext passwords, so it is gitignored.
PAIRS_FILE = Path(os.environ.get("PAIRS_FILE", "pairs.json"))
# Per-run hedge history so a pair's past runs can be reviewed later via /runs.
# Holds account usernames + balances (no passwords), so it's gitignored like
# pairs.json all the same; give each bot instance its own via PAIR_RUNS_FILE.
PAIR_RUNS_FILE = Path(os.environ.get("PAIR_RUNS_FILE", "pair_runs.json"))
# Mines keeps its own two files for the same reason every other instance does:
# two processes sharing one of these would clobber it, since they are read at
# import and rewritten wholesale. Accounts here are SINGLE (plaintext
# passwords, like pairs.json), not pairs.
MINES_ACCOUNTS_FILE = Path(os.environ.get("MINES_ACCOUNTS_FILE",
                                          "mines_accounts.json"))
MINES_RUNS_FILE = Path(os.environ.get("MINES_RUNS_FILE", "mines_runs.json"))
# Per-admin EXCLUSIVE phone pools (see /setphone) -- {"<user_id>": {"phones":
# [...], "phone_idx": N}}, one entry per non-master admin who has set their
# own pool. Deliberately separate from global_settings["phones"] (the
# master's pool, which non-overriding admins still inherit -- see
# _resolve_phone_store()) so one admin's /setphone can never clobber another
# admin's or the master's. Overridable per bot instance for the same reason
# as ADMINS_FILE/SETTINGS_FILE above.
ADMIN_PHONES_FILE = Path(os.environ.get("ADMIN_PHONES_FILE", "admin_phones.json"))


def _load_json(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return default
    return default


def _save_json(path, data):
    path.write_text(json.dumps(data))


admin_ids = set(_load_json(ADMINS_FILE, []))
global_settings = _load_json(SETTINGS_FILE, {})
# Migrate the old single-number /setphone value ("phone") into the new
# rotating pool ("phones", a list) the first time a settings file with the
# old key loads -- see _next_fixed_phone() below.
if "phone" in global_settings and "phones" not in global_settings:
    _legacy_phone = global_settings.pop("phone")
    global_settings["phones"] = [_legacy_phone] if _legacy_phone else []
    _save_json(SETTINGS_FILE, global_settings)
# {"next_id": int, "pairs": {"<id>": {"banker": {"username","password"},
#  "player": {"username","password"}, "created_at": iso}}}. acc1 -> banker,
# acc2 -> player (fixed, so a pair always bets the same side per account).
pairs = _load_json(PAIRS_FILE, {"next_id": 1, "pairs": {}})
# {"next_id": int, "runs": [ {run record, one per /run, see run_cmd} ]}.
pair_runs = _load_json(PAIR_RUNS_FILE, {"next_id": 1, "runs": []})
mines_accounts = _load_json(MINES_ACCOUNTS_FILE, {"next_id": 1, "accounts": {}})
mines_runs = _load_json(MINES_RUNS_FILE, {"next_id": 1, "runs": []})
admin_phones = _load_json(ADMIN_PHONES_FILE, {})


def save_admin_ids():
    _save_json(ADMINS_FILE, sorted(admin_ids))


# raw proxy string -> time.time() it may be used again. In memory only: a
# restart forgets the rests, which costs at most one more blocked attempt.
_proxy_rest_until = {}


def _signup_proxy_candidates():
    """The global proxy first, then the /proxypool backups, deduplicated."""
    out = []
    for raw in [global_settings.get("proxy")] + list(global_settings.get("proxy_pool") or []):
        if raw and raw not in out:
            out.append(raw)
    return out


def _proxy_resting(raw):
    return _proxy_rest_until.get(raw, 0) > time.time()


def _proxy_label(raw):
    """How a proxy is RECORDED in accounts.db and COUNTED for the hourly cap:
    "host:port", with no credentials.

    Not the raw string, for two separate reasons. It lands in the `proxy`
    column and therefore in every /export CSV, and the raw string carries the
    proxy PASSWORD -- a file that gets shared around should not. And host:port
    is what actually identifies one of the fixed residential IPs: each has its
    own port AND its own credentials, so host alone is not unique while the
    pair always is.

    Rows written before 2026-11-13 hold the full string; _proxy_usage_last_hour()
    labels what it reads the same way, so old and new rows count alike.
    """
    try:
        conf = parse_proxy(raw)
    except ValueError:
        return (raw or "").strip()
    if not conf:
        return ""
    server = conf.get("server") or ""
    return urlsplit(server).netloc or server


def _proxy_hourly_cap():
    """Attempts one proxy may make per hour, 0 = no cap (the old behaviour)."""
    try:
        return max(0, int(global_settings.get("proxy_hourly_cap",
                                              PROXY_HOURLY_CAP_DEFAULT)))
    except (TypeError, ValueError):
        return 0


def _proxy_usage_last_hour():
    """{label: [attempts, oldest_epoch]} for THIS site over the last hour.

    Counted out of accounts.db rather than held in memory on purpose: a
    restart would otherwise forget the hour and send a just-used IP straight
    back out, and the table is the real record of what each address has
    already done.

    ATTEMPTS, not successes -- a refused signup was still a request the site
    saw from that address, and the per-IP limit counts requests. A row is
    inserted before each attempt, so every one of them is here.

    Never raises: a counting failure must not be able to stop signups, so it
    degrades to "nothing used yet" rather than to a dead bot.
    """
    host = (urlsplit(global_settings.get("url") or BOT_SITE_URL or "").hostname
            or "").lower()
    out = {}
    try:
        rows = conn.execute(
            "SELECT proxy, url, created_at FROM accounts "
            "WHERE created_at >= datetime('now','localtime','-1 hour')"
        ).fetchall()
    except Exception as e:                                  # pragma: no cover
        logger.warning("could not count proxy usage (cap not applied): %s", e)
        return {}
    for raw, url, created in rows:
        # accounts.db is shared by every site's bot, so filter to ours -- the
        # per-IP limit is per SITE, and an address spent on cricmatch is not
        # spent on khelofun.
        if host and host not in (url or "").lower():
            continue
        label = _proxy_label(raw)
        if not label:
            continue
        try:
            when = datetime.strptime(created, "%Y-%m-%d %H:%M:%S").timestamp()
        except (TypeError, ValueError):
            when = time.time()
        rec = out.setdefault(label, [0, when])
        rec[0] += 1
        rec[1] = min(rec[1], when)
    return out


_static_mix_counter = 0


def _static_mix():
    """1-in-N NEW signups go out on a STATIC /proxypool IP instead of the
    rotating main proxy (/setproxy); the rest stay on the main. 0/unset = off,
    i.e. the pre-2026-12-09 behaviour where every signup uses the main.

    Only meaningful when the main proxy is a ROTATING gateway and the pool
    holds FIXED IPs: it lets a few signups ride free fixed IPs so the metered
    rotating proxy carries the bulk. The fixed IPs are still rate-limited and
    rested like any other, so the mix only "slips a turn" when they are spent.
    """
    try:
        return max(0, int(global_settings.get("static_mix", 0)))
    except (TypeError, ValueError):
        return 0


def _pick_from_pool(pool):
    """The least-used, non-resting, under-cap proxy from `pool` (ties by pool
    order), or None if every one is spent -- the same choice _pick_signup_proxy()
    makes, restricted to a given list. The static side of a static mix.

    Usage is read even when no cap is set: spreading the static turns ACROSS the
    fixed IPs is the whole reason to have several, and a row is inserted before
    each attempt, so the previous static pick is already counted here. (The main
    picker only consults usage under a cap, where spreading is the cap's job.)"""
    cap = _proxy_hourly_cap()
    usage = _proxy_usage_last_hour()
    free = [r for r in pool
            if not _proxy_resting(r)
            and (not cap or usage.get(_proxy_label(r), [0])[0] < cap)]
    if not free:
        return None
    return min(free, key=lambda r: (usage.get(_proxy_label(r), [0])[0],
                                    pool.index(r)))


def _pick_signup_proxy(new_signup=False):
    """The proxy a NEW signup should use: of the candidates that are neither
    resting after a block nor at their hourly cap, the one that has made the
    FEWEST attempts in the last hour (ties broken by pool order).

    Pass `new_signup=True` exactly once per signup actually starting: it
    advances the static-mix turn counter. Availability checks (the wait loop,
    a block re-pick, a status read) pass it False so they don't spin the ratio.

    Least-used rather than first-free is what actually spreads a burst. The
    limits these sites enforce are "a few attempts within about three minutes
    from one address, then refused", so consecutive signups have to land on
    different addresses. Taking the first free candidate every time sent them
    all to the same one until it was blocked, which is what this replaces.

    Returns None when every candidate is capped -- _signup_proxy_wait_secs()
    says how long until one frees. With no cap set (0) the result is
    byte-for-byte the old behaviour: the first non-resting candidate, or the
    one whose rest ends soonest.
    """
    mix = _static_mix()
    main = global_settings.get("proxy")
    pool = [p for p in (global_settings.get("proxy_pool") or []) if p]
    if mix and main and pool:
        # Static-mix mode. The rotating `main` is the workhorse and is NEVER
        # capped -- a rotating gateway hands out a fresh IP per connection, so
        # counting it as one address (the /proxycap path below) would be wrong.
        # The pool IPs are fixed, so they take only 1-in-`mix` signups and are
        # rate-limited and rested exactly like any fixed IP.
        if new_signup:
            global _static_mix_counter
            _static_mix_counter += 1
            if _static_mix_counter % mix == 0:
                static = _pick_from_pool(pool)
                if static is not None:
                    return static
                # no fixed IP free this turn -> slip it, use the rotating main.
        if not _proxy_resting(main):
            return main
        # main itself resting (a rare edge block on the gateway) -> any free
        # fixed IP, else None so the caller waits, same as the capped path.
        return _pick_from_pool(pool)
    cands = _signup_proxy_candidates()
    if not cands:
        return None
    cap = _proxy_hourly_cap()
    usage = _proxy_usage_last_hour() if cap else {}
    free = [r for r in cands
            if not _proxy_resting(r)
            and (not cap or usage.get(_proxy_label(r), [0])[0] < cap)]
    if free:
        return min(free, key=lambda r: (usage.get(_proxy_label(r), [0])[0],
                                        cands.index(r)))
    if cap:
        # Every address is spent or resting. Returning one anyway would burn a
        # phone number on an attempt we already know the site will refuse.
        return None
    return min(cands, key=lambda r: _proxy_rest_until.get(r, 0))


def _signup_proxy_wait_secs():
    """Seconds until some proxy frees up, for when _pick_signup_proxy() has
    none. A capped proxy frees one hour after its OLDEST attempt still inside
    the window; a resting one frees at its own deadline. Returns the sooner,
    clamped so a caller always makes progress eventually."""
    cands = _signup_proxy_candidates()
    if not cands:
        return 0
    cap = _proxy_hourly_cap()
    usage = _proxy_usage_last_hour() if cap else {}
    now = time.time()
    waits = []
    for raw in cands:
        rest = max(0.0, _proxy_rest_until.get(raw, 0) - now)
        used, oldest = usage.get(_proxy_label(raw), [0, now])
        cap_wait = max(0.0, (oldest + 3600) - now) if cap and used >= cap else 0.0
        waits.append(max(rest, cap_wait))
    return int(min(waits)) if waits else 0


def _rest_blocked_proxy(raw):
    """Record that the site blocked `raw`. Returns the proxy the next signup
    will use instead, or None if there is no other one available right now.

    A ROTATING proxy is never rested: its next connection is already a new IP,
    so resting it only pushed signups onto the fixed /proxypool IPs (or, with
    an empty pool, changed nothing). Returns None -- keep using it."""
    if _is_rotating_proxy(raw):
        return None
    if raw:
        _proxy_rest_until[raw] = time.time() + PROXY_BLOCK_REST_SECS
    nxt = _pick_signup_proxy()
    return nxt if nxt and nxt != raw and not _proxy_resting(nxt) else None


def save_settings():
    _save_json(SETTINGS_FILE, global_settings)


def save_admin_phones():
    _save_json(ADMIN_PHONES_FILE, admin_phones)


def save_mines_accounts():
    _save_json(MINES_ACCOUNTS_FILE, mines_accounts)


def save_mines_runs():
    _save_json(MINES_RUNS_FILE, mines_runs)


def save_pairs():
    _save_json(PAIRS_FILE, pairs)


def save_pair_runs():
    _save_json(PAIR_RUNS_FILE, pair_runs)


def is_master(user_id):
    return str(user_id) in MASTER_ADMIN_IDS


def is_admin(user_id):
    return is_master(user_id) or str(user_id) in admin_ids


def require_role(check):
    """Decorator gating a handler to users satisfying `check(user_id)`. On
    denial, replies with the user's own Telegram ID so they can hand it to
    the master admin for /addadmin."""
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(update, context):
            # Telegram delivers some updates with no user attached (channel
            # posts, my_chat_member changes, etc.) -- ignore those rather than
            # crashing on update.effective_user.id being None.
            if update.effective_user is None:
                return
            user_id = update.effective_user.id
            if not check(user_id):
                await update.message.reply_text(
                    "You are not authorized to use this bot.\n"
                    f"Your Telegram user ID: {user_id}\n"
                    "Share this with the master admin to request access."
                )
                return
            return await func(update, context)
        return wrapper
    return decorator


# Native "/" command menu, scoped per user via BotCommandScopeChat -- everyone
# else gets the empty BotCommandScopeDefault set in post_init(), so a random
# user sees no suggested commands at all (they can still type one manually
# and get the require_role() rejection above).
ADMIN_COMMANDS = []
if SIGNUP_ENABLED:
    ADMIN_COMMANDS += [
        BotCommand("newacc", "Start continuous test signups"),
        BotCommand("done", "Stop continuous signups after the current one"),
        BotCommand("cancel", "Abandon an in-progress signup"),
        BotCommand("setphone", "Rotate through these numbers every signup, or --random"),
        BotCommand("addphone", "Add one number to your phone pool"),
        BotCommand("delphone", "Remove one number from your phone pool"),
        BotCommand("phone", "Show the current phone pool/mode"),
        BotCommand("userstats", "Daily signups per user (yours, or everyone's for the master)"),
    ]
ADMIN_COMMANDS.append(BotCommand("start", "Show available commands"))
MASTER_COMMANDS = list(ADMIN_COMMANDS)
if SIGNUP_ENABLED:
    MASTER_COMMANDS += [
        BotCommand("list", "Recent stored accounts"),
        BotCommand("photo", "Resend a stored account's screenshot"),
        BotCommand("export", "CSV export — by day, link or status"),
        BotCommand("stats", "Counts of signups by status and btag"),
        BotCommand("setpassword", "Set a fixed password for all signups, or --random"),
        BotCommand("password", "Show the current password mode"),
        BotCommand("fast", "Toggle HTTP-fast signup mode (no browser, cricmatch only)"),
        BotCommand("freenumber", "Toggle freeing the signup phone number after each account"),
        BotCommand("freenum", "Log into an account and free up its phone number"),
        BotCommand("stopall", "Stop EVERY admin's signups now and block new ones"),
        BotCommand("resume", "Allow signups again after /stopall"),
    ]
if GAMEPLAY_ENABLED:
    MASTER_COMMANDS.append(
        BotCommand("testbaccarat", "Login + place a real Baccarat bet (smoke test)"))
if HEDGE_ENABLED:
    MASTER_COMMANDS += [
        BotCommand("pair", "Create an account pair for hedge betting"),
        BotCommand("pairs", "List stored account pairs"),
        BotCommand("delpair", "Delete a stored pair"),
        BotCommand("run", f"Run a paired hedge: acc1 {RUN_GAME.side_a_label} "
                          f"vs acc2 {RUN_GAME.side_b_label}"),
        BotCommand("stoprun", "Stop the active hedge run"),
        BotCommand("runs", "List past hedge runs (optionally by pair id)"),
        BotCommand("runlog", "Per-round detail of one past run"),
    ]
if MINES_ENABLED:
    MASTER_COMMANDS += [
        BotCommand("addacc", "Store an account to wager with"),
        BotCommand("accs", "List stored accounts"),
        BotCommand("delacc", "Remove a stored account"),
        BotCommand("run", "Wager N rounds without revealing a tile"),
        BotCommand("stoprun", "Stop a run after the current round"),
        BotCommand("runs", "Recent runs"),
        BotCommand("runlog", "Per-round detail of one past run"),
    ]
if PASSWORD_ENABLED:
    MASTER_COMMANDS.append(
        BotCommand("cp", "Change an existing account's password"))
# Proxy commands apply to both modes (hedge runs route through the global
# proxy too); URL/btag only affect signups (gameplay always uses BOT_SITE_URL).
MASTER_COMMANDS += [
    BotCommand("setproxy", "Set the global proxy"),
    BotCommand("proxy", "Show the global proxy"),
    BotCommand("clearproxy", "Clear the global proxy"),
    BotCommand("testproxy", "Check a proxy actually works"),
]
if SIGNUP_ENABLED:
    MASTER_COMMANDS += [
        BotCommand("seturl", "Set the global site URL for all signups"),
        BotCommand("url", "Show the global site URL"),
        BotCommand("clearurl", "Reset to the default site URL"),
        BotCommand("btag", "Set/show just the btag on the global site URL"),
        BotCommand("proxypool", "Backup proxies used when the site blocks the main one"),
        BotCommand("proxycap", "Cap each proxy at N signups per hour"),
    ]
MASTER_COMMANDS += [
    BotCommand("addadmin", "Authorize a new admin"),
    BotCommand("removeadmin", "Revoke an admin"),
    BotCommand("admins", "List current admins"),
]


async def post_init(application):
    """Runs once at startup, before polling begins: empties the default
    command menu, then gives the master and every already-authorized admin
    their role-appropriate menu."""
    bot = application.bot
    try:
        await bot.set_my_commands([], scope=BotCommandScopeDefault())
    except Exception as e:
        logger.warning(f"Could not clear default command menu: {e}")
    for uid in MASTER_ADMIN_IDS:
        try:
            await bot.set_my_commands(MASTER_COMMANDS,
                                      scope=BotCommandScopeChat(chat_id=int(uid)))
        except Exception as e:
            logger.warning(f"Could not set master command menu for {uid}: {e}")
    for uid in admin_ids:
        try:
            await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=int(uid)))
        except Exception as e:
            logger.warning(f"Could not set command menu for admin {uid}: {e}")


def mask_proxy_display(proxy_str):
    """Host:port (+username) for display, without echoing the password back."""
    try:
        conf = parse_proxy(proxy_str)
    except ValueError:
        return proxy_str
    if not conf:
        return "(none)"
    text = conf["server"]
    if conf.get("username"):
        text += f" (user: {conf['username']}, password hidden)"
    return text


def _proxy_host(raw):
    """Just the host of a proxy -- enough to tell pool entries apart in chat."""
    try:
        conf = parse_proxy(raw)
        return urlsplit(conf["server"]).hostname or conf["server"]
    except Exception:
        return "?"


# Proxies that hand out a NEW exit IP per connection. A refusal through one of
# these cannot be "this IP is blocked" -- the next attempt is already a
# different IP -- so the chat must not tell the operator to swap proxies
# (khelofun 2026-12-23: every new number refused from every exit, while chat
# said "blocking signups from this proxy"). Entries are "host" or "host:port";
# DataImpulse's sticky ports (10000+) are deliberately not listed.
ROTATING_PROXY_HOSTS = [h.strip().lower() for h in os.getenv(
    "ROTATING_PROXY_HOSTS", "gw.dataimpulse.com:823,thehub.proxy-cheap.com").split(",")
    if h.strip()]


def _is_rotating_proxy(raw):
    if not raw:
        return False
    try:
        parts = urlsplit(parse_proxy(raw)["server"])
        host, port = (parts.hostname or "").lower(), parts.port
    except Exception:
        return False
    return any(h == host or h == f"{host}:{port}" for h in ROTATING_PROXY_HOSTS)


def build_caption(row_dict):
    """Account details formatted as a Telegram photo caption (1024-char cap)."""
    lines = [f"#{row_dict['id']} [{row_dict['status']}]" if row_dict.get("id") else f"[{row_dict['status']}]"]
    lines.append(f"Username: {row_dict['username']}")
    lines.append(f"Email: {row_dict['email']}")
    lines.append(f"Password: {row_dict['password']}")
    lines.append(f"Phone: {row_dict.get('phone', '')}")
    if row_dict.get("proxy"):
        lines.append(f"Proxy: {mask_proxy_display(row_dict['proxy'])}")
    if row_dict.get("url"):
        lines.append(f"URL: {row_dict['url']}")
    if row_dict.get("notes"):
        lines.append(f"Notes: {row_dict['notes']}")
    return "\n".join(lines)[:1024]


async def send_result_photo(update, shot_path, caption):
    """Send the screenshot as a photo with account details as the caption,
    falling back to plain text if the file is missing."""
    if shot_path and Path(shot_path).exists():
        with open(shot_path, "rb") as f:
            await update.message.reply_photo(photo=f, caption=caption)
    else:
        await update.message.reply_text(caption)


async def send_csv(update, filename, row_id=None, limit=None, status=None, url=None,
                   caption=None, since=None, until=None, referral_code=None, site=None):
    """Export account row(s) to a CSV file and send it as a document, then
    clean up the temp file. Signup details are delivered this way (a real
    file) rather than as a text message."""
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        count = db.export_csv(conn, tmp_path, row_id=row_id, limit=limit, status=status,
                              url=url, since=since, until=until,
                              referral_code=referral_code, site=site)
        if count == 0:
            await update.message.reply_text(
                "No accounts match that filter."
                + (f" ({caption})" if caption else ""))
            return
        with open(tmp_path, "rb") as f:
            await update.message.reply_document(document=f, filename=filename, caption=caption)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


# BOT_CONCURRENCY independent (executor, Chromium) slots rather than one
# shared browser. Playwright's sync API is thread-affine -- every call for a
# given browser/context/page must run on the OS thread that created it -- so
# "N-way parallel" means N separate ThreadPoolExecutor(max_workers=1) pools,
# each pinned to its own Chromium process, NOT one bigger pool sharing a
# single browser. A Session picks one slot index (round-robin, see
# _next_slot()) in begin_signup() and must route every Playwright call for
# its lifetime through that same slot's executor/browser -- mixing slots for
# the same session would violate the thread-affinity requirement.
_pw_executors = [ThreadPoolExecutor(max_workers=1) for _ in range(BOT_CONCURRENCY)]
_playwrights = [None] * BOT_CONCURRENCY
_browsers = [None] * BOT_CONCURRENCY
_slot_counter = 0


def _next_slot():
    global _slot_counter
    slot = _slot_counter % BOT_CONCURRENCY
    _slot_counter += 1
    return slot


class Session:
    def __init__(self):
        self.context = None
        self.page = None
        self.acct = None
        self.row_id = None
        self.stage = None  # "await_phone" | "await_otp"
        self.proxy = None  # raw proxy string, or None for a direct connection
        self.bridge_proc = None  # local pproxy process, if the proxy needed one
        self.site_url = None  # site URL for this signup (falls back to BOT_SITE_URL)
        self.slot = 0  # index into _pw_executors/_browsers, fixed for this session's life
        self.sub_id = 1  # this chat's lane number, for routing replies when >1 lane is active
        # HTTP-fast mode (global_settings["fast"], see /fast) -- set once in
        # begin_signup() based on whether this signup's site supports it.
        # When True, handle_message() routes through _blocking_http_register()/
        # _blocking_http_verify_otp() instead of the Playwright path, and
        # context/page/slot above are never touched. http_session/http_csrf
        # carry state between the register call and the OTP-verify call (the
        # requests.Session's cookies + the CSRF token), same idea as
        # context/page for the browser path.
        self.use_fast = False
        self.http_session = None
        self.http_csrf = None
        # The register call's own JSON, kept for the OTP step on sites whose
        # confirm call must quote the phone number the server echoed back.
        self.http_register_json = {}
        # Free-number mode (global_settings["free_number"], see /freenumber) --
        # set once in begin_signup(), same lifecycle as use_fast above. When
        # True, a successful OTP verify is immediately followed by a call that
        # swaps the account onto a random throwaway phone number, freeing the
        # real one just used for the next signup.
        self.free_number = False
        # Who started this signup -- stored in accounts.db so /userstats can
        # show each admin's daily output. Set in begin_signup().
        self.created_by_id = None
        self.created_by_name = None


def _user_label(user):
    """'@handle' if the Telegram user has one, else their display name, else
    the bare id -- what /userstats and /list show for a creator."""
    if user is None:
        return None
    if user.username:
        return f"@{user.username}"
    return user.full_name or str(user.id)


def _valid_phone(text):
    return text.isdigit() and 7 <= len(text) <= 15


def _blocking_ensure_browser(slot):
    """Launch this slot's Chromium instance once; reused by every session
    routed to this slot. Must run on _pw_executors[slot]'s worker thread."""
    # A Chromium that crashed (or was killed) after days of uptime stays in
    # _browsers, and every later signup failed instantly on new_context()
    # with "Target page, context or browser has been closed" until the whole
    # bot was restarted. Relaunch instead of handing back a dead browser.
    if _browsers[slot] is not None and not _browsers[slot].is_connected():
        logger.warning("Chromium for slot %d is gone -- relaunching", slot)
        _blocking_shutdown_browser(slot)
    if _browsers[slot] is None:
        _playwrights[slot] = sync_playwright().start()
        # Same anti-throttling args tournament seats use: this browser also
        # holds live tables open (/testbaccarat, and the Banker side of /run,
        # which reuses this browser rather than launching its own). Without
        # them Chromium stops animating a backgrounded page, so the betting
        # window's circle-timer never draws and the run waits forever on a
        # page that is otherwise perfectly healthy -- see _ANTI_THROTTLE_ARGS
        # in main.py for the measurements.
        _browsers[slot] = _playwrights[slot].chromium.launch(
            headless=True, args=_ANTI_THROTTLE_ARGS)
    return _browsers[slot]


def _blocking_shutdown_browser(slot):
    try:
        if _browsers[slot]:
            _browsers[slot].close()
    except Exception:
        pass
    try:
        if _playwrights[slot]:
            _playwrights[slot].stop()
    except Exception:
        pass
    _browsers[slot] = None
    _playwrights[slot] = None


def _blocking_close_context(session):
    """Must run on session.slot's worker thread -- Playwright's sync API
    requires teardown to happen on the same thread the object was created on."""
    try:
        if session.context:
            session.context.close()
    except Exception:
        pass
    session.context = None
    _stop_otp_keepalive(session)
    session.page = None
    session.http_session = None
    session.http_csrf = None
    session.http_register_json = {}
    stop_bridge(session.bridge_proc)
    session.bridge_proc = None


async def close_browser(session):
    """Tear down just this session's browser context (keeping its slot's
    Chromium process running) so a retry (e.g. 'phone already taken') is fast."""
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(_pw_executors[session.slot], _blocking_close_context, session)


async def end_session(session):
    """Alias kept for call-site clarity; the slot's browser process itself
    outlives any single session and is only shut down when the bot exits."""
    await close_browser(session)


class _PhaseTimer:
    """Stopwatch for the browser half of a signup, so "it takes two minutes"
    can be read off a log line instead of guessed at. Costs nothing but a
    time.time() per phase, and the report tells you immediately whether the
    time is going on the site (load/waf/form) or on the human at the other end
    of the OTP -- which no amount of code tuning can shorten."""

    def __init__(self):
        self.t0 = self.last = time.time()
        self.phases = []

    def mark(self, name):
        now = time.time()
        self.phases.append((name, now - self.last))
        self.last = now

    def report(self):
        parts = " | ".join(f"{n} {d:.1f}s" for n, d in self.phases)
        return f"{parts} = {self.last - self.t0:.1f}s total"


# A signup never needs pictures, video or web fonts, and through a rotating
# proxy they are most of the cost: cricmatch's homepage is ~190 images
# (~8.6 MB), each fetched over a fresh tunnel. Measured through the
# proxy-cheap gateway 2026-11-11: the page was ready in 19s instead of 32s and
# carried ~0.5 MB instead of ~8.6 MB, and the cricmatch, khelofun, spin24star
# and funcrash forms all still opened, filled and fired their register POST.
# Before this, three bots loading at once pushed cricmatch past the 60s goto.
_SKIP_RESOURCE_TYPES = ("image", "media", "font")


def _skip_heavy_resources(context):
    context.route("**/*", lambda route, req: route.abort()
                  if req.resource_type in _SKIP_RESOURCE_TYPES
                  else route.continue_())


def _blocking_fill_and_register(session, phone):
    """Runs on session.slot's worker thread. Opens a fresh browser context on
    that slot's browser, fills the form, submits, and waits for the OTP screen."""
    browser = _blocking_ensure_browser(session.slot)
    proxy_conf = parse_proxy(session.proxy) if session.proxy else None
    try:
        proxy_conf, session.bridge_proc = maybe_bridge_proxy(proxy_conf)
    except RuntimeError as e:
        return {"ok": False, "message": f"Proxy bridge failed to start: {e}"}
    # new_site_context (not a bare new_context) so a site that needs a
    # specific user agent gets one -- winclash's WAF flat-403s headless
    # Chromium's default UA before serving any page.
    site = session.site_url or BOT_SITE_URL
    marks = _PhaseTimer()
    context = new_site_context(browser, site, proxy_conf)
    _skip_heavy_resources(context)
    # A token solved for an earlier signup, injected before the first
    # navigation, gets this context served the real site straight away -- and
    # lets a page_url site (winclash) load its register page directly instead
    # of hopping through the homepage first. Stale tokens self-heal below.
    seeded = seed_waf_token(context, site, session.proxy)
    page = context.new_page()
    session.context, session.page = context, page
    marks.mark("context")

    acct = session.acct
    try:
        page.goto(signup_entry_url(site, seeded),
                  wait_until=signup_entry_wait(site), timeout=60000)
    except PWError as e:
        return {"ok": False, "message": f"Couldn't load the site (check the proxy?): {str(e)[:200]}"}
    post_load_settle(page, site)
    marks.mark("load")

    # Clear an AWS WAF "Human Verification" wall if this site serves one in
    # front of its homepage (winclash). No-op elsewhere. It may hand back a
    # new page in a new context, so resync the session onto it -- the old
    # context is already closed by then.
    page, waf_ok, waf_msg = ensure_waf_cleared(page, session.site_url or BOT_SITE_URL,
                                               proxy=session.proxy,
                                               proxy_conf=proxy_conf)
    session.context, session.page = page.context, page
    marks.mark("waf")
    if not waf_ok:
        return {"ok": False, "message": waf_msg}

    # What credits a signup to the btag link is the affiliate COOKIE, which
    # the site sets by redirecting a ?btag= URL through /setcookie -- and that
    # is exactly the navigation an AWS WAF wall answers instead of the site.
    # Check the cookie itself now, before anything is filled.
    if ensure_tracking_cookie(page, site):
        # Logged on the SUCCESS path too, not just on failure: "no warning in
        # the log" is a weak thing to answer an affiliate-stats dispute with,
        # while a per-account line naming the code is evidence.
        code = extract_referral_code(site) or "?"
        logger.info(f"{acct['username']}: affiliate cookie present (btag {code})")
    else:
        logger.warning(f"{acct['username']}: affiliate (btag) cookie is NOT set "
                       f"-- this signup may not be credited to the referral link")

    # open_signup_form (not open_signup_modal) so an AWS WAF wall on the
    # signup page itself gets solved rather than reported as a missing form.
    # It can swap in a fresh context, so resync the session again.
    form_ok, page, form_msg = open_signup_form(page, session.site_url or BOT_SITE_URL,
                                               proxy=session.proxy,
                                               proxy_conf=proxy_conf)
    session.context, session.page = page.context, page
    marks.mark("form")
    if not form_ok:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        no_modal_shot = save_screenshot(page, SHOTS_DIR / f"{acct['username']}-{stamp}-no-modal.png")
        return {"ok": False, "message": form_msg, "shot": no_modal_shot}

    fill_register_form(page, acct)
    marks.mark("fill")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    save_screenshot(page, SHOTS_DIR / f"{acct['username']}-{stamp}-filled.png")

    # submit_register clicks REGISTER and, if the register POST is AWS WAF
    # CAPTCHA-blocked and CAPSOLVER_API_KEY is set, solves it (via CapSolver)
    # and resubmits in a FRESH context -- all shared with the CLI. Without a
    # key it's a plain submit and `captured` still lets us report the block.
    # It may return a different page/context than we passed in (verified
    # live: the WAF keeps flagging the original context even with a valid
    # token, so the retry opens a new one and closes the old) -- sync
    # session.context/session.page so OTP verify and cleanup use the live one.
    outcome, msgs, captured, page = submit_register(page, acct, session.site_url,
                                                     proxy=session.proxy,
                                                     proxy_conf=proxy_conf)
    session.context, session.page = page.context, page
    marks.mark("submit")
    logger.info(f"{acct['username']}: browser phase timings -- {marks.report()}")

    result_shot = save_screenshot(page, SHOTS_DIR / f"{acct['username']}-{stamp}-result.png")

    if outcome == "phone_taken":
        # check_phone_taken() answers only on sites with a dedicated element;
        # sites classified by toast TEXT return None there and carry their
        # real wording in msgs, so fall through both rather than reporting a
        # bare None.
        return {"ok": False, "phone_taken": True,
                "message": (check_phone_taken(page) or "; ".join(msgs)
                            or "The mobile number has already been taken."),
                "shot": result_shot}

    if outcome in ("error", "timeout"):
        message = "Register rejected: " + ("; ".join(msgs) or "unknown error")
        if not msgs and is_waf_captcha(captured):
            action = captured.get("action") or "captcha"
            resp = captured.get("response")
            status = resp.status if resp else "?"
            hint = ("" if capsolver_key()
                    else " -- set CAPSOLVER_API_KEY in .env to auto-solve it")
            message += (f" | BLOCKED by AWS WAF (x-amzn-waf-action: {action}, "
                        f"HTTP {status}){hint}")
        elif not msgs and register_block_message(captured):
            return {"ok": False, "blocked": True,
                    "message": "Register rejected: " + register_block_message(captured),
                    "shot": result_shot}
        elif any(t in msg.lower() for msg in msgs
                 for t in profile_for(site).ip_refused_texts):
            # The site's wording for "not from this IP right now": rest the
            # proxy like a firewall block rather than retrying into it.
            reply = (f" [the site replied {captured['reply']}]"
                     if captured.get("reply") else "")
            return {"ok": False, "blocked": True,
                    "message": f"{message} -- the site refuses signups from this "
                               f"proxy for now (it allows only a few per address)"
                               f"{reply}",
                    "shot": result_shot}
        elif not msgs and outcome == "timeout":
            if captured.get("reply"):
                message += f" -- the page showed nothing; the site replied {captured['reply']}"
            else:
                message += " (no register API call was made -- REGISTER click had no effect)"
        return {"ok": False, "message": message,
                "shot": result_shot}

    digits = otp_digit_count(page)
    if digits == 0:
        return {"ok": False, "message": "OTP screen detected but no digit inputs found.",
                "shot": result_shot}
    # Messages on an "otp" outcome mean the site called it a failure while its
    # SMS was still on the way (SiteProfile.otp_maybe_sent_texts).
    return {"ok": True, "digits": digits, "shot": result_shot,
            "late_otp_note": "; ".join(msgs) if msgs else None}


def _blocking_verify_otp(session, otp):
    """Runs on the SAME worker thread as _blocking_fill_and_register."""
    page = session.page
    acct = session.acct
    stamp = time.strftime("%Y%m%d-%H%M%S")
    otp_filled = SHOTS_DIR / f"{acct['username']}-{stamp}-otp-filled.png"
    outcome, detail = submit_otp(page, otp, filled_shot=otp_filled)

    otp_result = SHOTS_DIR / f"{acct['username']}-{stamp}-otp-result.png"
    shot = save_screenshot(page, otp_result)
    if outcome != "ok":
        return {"ok": False, "message": otp_outcome_message(outcome, detail),
                "shot": shot}

    message = "OTP verified — account registered."
    freed_phone = None
    # Gate on the profile too, so a site without this endpoint doesn't tack
    # "Free-number FAILED: ..." onto every successful signup for a step that
    # never applied to it.
    if session.free_number and profile_for(session.site_url or BOT_SITE_URL).supports_free_number:
        ok, new_phone, fn_msg = free_phone_number(session.page, session.site_url or BOT_SITE_URL)
        freed_phone = new_phone if ok else None
        message += f" | Free-number: {fn_msg}" if ok else f" | Free-number FAILED: {fn_msg}"
    return {"ok": True, "message": message, "shot": shot, "freed_phone": freed_phone}


# --- HTTP-fast mode (no browser) -- see /fast and main.py's http_signup_once ---
#
# Unlike _blocking_fill_and_register()/_blocking_verify_otp() above, these two
# don't touch Playwright at all, so they have no thread-affinity requirement --
# handle_message() dispatches them to asyncio's default executor (None), not a
# _pw_executors[slot], so HTTP-fast signups don't queue behind (or block)
# browser-based ones sharing the same slot.

def _blocking_http_register(session, phone):
    """HTTP-fast counterpart to _blocking_fill_and_register(): GET the site for
    a CSRF token, then POST /register with otp="" to trigger the SMS. Returns
    the same result shape handle_message() already expects
    (ok/phone_taken/message/shot/digits), so its await_phone branch can treat
    this and the browser path identically. Stashes the requests.Session + CSRF
    token on `session` for the OTP-verify call that follows."""
    url = session.site_url or BOT_SITE_URL
    prof = profile_for(url)
    acct = session.acct

    try:
        http_sess = http_session_for(session.proxy)
    except ValueError as e:
        return {"ok": False, "message": f"Bad proxy: {e}"}

    try:
        csrf = http_fetch_csrf(http_sess, url, session.proxy)
    except (requests.RequestException, RuntimeError) as e:
        return {"ok": False, "message": f"Couldn't load the site (check the proxy?): {str(e)[:200]}"}

    try:
        resp_json = http_register_call(http_sess, csrf, acct, url, otp="")
    except requests.RequestException as e:
        return {"ok": False, "message": f"Register request failed: {str(e)[:200]}"}

    if http_is_error(resp_json, url):
        if http_is_phone_taken(resp_json):
            return {"ok": False, "phone_taken": True, "message": http_message_of(resp_json)}
        msg = http_message_of(resp_json) or str(resp_json)
        # The site's wording for "not from this address right now" (khelofun,
        # 2026-11-14: the 5th signup from an IP within minutes, then refused
        # for 80+ minutes). Reported as BLOCKED, like the browser path does, so
        # handle_message() rests this proxy and the next signup goes out through
        # another one instead of straight back into the refusal. The refusal
        # comes before any SMS, so the number is unspent.
        if any(t in msg.lower() for t in prof.ip_refused_texts):
            return {"ok": False, "blocked": True,
                    "message": f"Register rejected: {msg} -- the site refuses signups "
                               f"from this proxy for now (it allows only a few per address)"}
        return {"ok": False, "message": "Register rejected: " + msg}

    session.http_session = http_sess
    session.http_csrf = csrf
    # The number the SERVER echoed back, which a two-step site's confirm call
    # must quote (see http_verify_signup_otp) -- the page reads it out of its
    # own .signup_verify_number rather than re-using what was typed.
    session.http_register_json = resp_json
    return {"ok": True, "digits": prof.http_otp_digits, "shot": None}


# Keep a fast signup's connection open while the operator types the OTP.
# The signup bots run on a ROTATING proxy that gives a new exit IP per
# CONNECTION, and an idle tunnel dies somewhere between 60s and 120s (measured
# for sticky.py, 2026-11-18). So a code typed after ~1 minute went out from a
# DIFFERENT IP than the register call that sent the SMS. On khelofun,
# 2026-11-19, 30 of the 36 "OTP rejected: Something went wrong. Please request
# OTP again" refusals came more than ~60s after the OTP screen, and no success
# came later than ~2 minutes. A zero-byte HEAD / every OTP_KEEPALIVE_SECS holds
# the same connection, and so the same IP, until the code arrives. If the
# refusals continue for late codes anyway, the site's OTP simply expires.
OTP_KEEPALIVE_SECS = int(os.getenv("OTP_KEEPALIVE_SECS", "30"))
OTP_KEEPALIVE_MAX_SECS = 30 * 60  # never beat forever on a session nobody closed


def _start_otp_keepalive(session):
    sess = session.http_session
    if sess is None or OTP_KEEPALIVE_SECS <= 0:
        return
    _stop_otp_keepalive(session)
    parts = urlsplit(session.site_url or BOT_SITE_URL)
    root = f"{parts.scheme}://{parts.netloc}/"
    stop = threading.Event()
    deadline = time.monotonic() + OTP_KEEPALIVE_MAX_SECS

    def beat():
        while not stop.wait(OTP_KEEPALIVE_SECS) and time.monotonic() < deadline:
            try:
                sess.head(root, allow_redirects=False, timeout=15)
            except Exception as e:
                logger.info(f"#{session.row_id}: OTP keep-alive request failed: {str(e)[:120]}")

    th = threading.Thread(target=beat, daemon=True, name=f"otp-keepalive-{session.row_id}")
    session.otp_keepalive = (stop, th)
    th.start()


def _stop_otp_keepalive(session):
    """Stop the keep-alive and WAIT for an in-flight beat, so the OTP call
    never shares the requests.Session with it."""
    ka = getattr(session, "otp_keepalive", None)
    session.otp_keepalive = None
    if ka:
        ka[0].set()
        ka[1].join(timeout=20)


def _blocking_http_verify_otp(session, otp):
    """HTTP-fast counterpart to _blocking_verify_otp(): redeem the code on the
    SAME requests.Session. Goes through main.http_verify_signup_otp so the
    one-POST sites (cricmatch) and the two-step ones (winclash, which blesses
    the code at /api2/v2/confirmSignupOtp before the register form is
    re-sent) share the CLI's code path rather than a second copy of it."""
    url = session.site_url or BOT_SITE_URL
    _stop_otp_keepalive(session)
    try:
        verify_json = http_verify_signup_otp(
            session.http_session, session.http_csrf, session.acct, url, otp,
            getattr(session, "http_register_json", {}) or {})
    except requests.RequestException as e:
        return {"ok": False, "message": f"OTP verify request failed: {str(e)[:200]}", "shot": None}

    if http_is_error(verify_json, url):
        return {"ok": False,
                "message": f"OTP rejected: {http_message_of(verify_json) or verify_json}",
                "shot": None}

    message = http_message_of(verify_json) or "OTP verified — account registered."
    freed_phone = None
    if session.free_number:
        ok, new_phone, fn_msg = http_free_phone_number(session.http_session, session.http_csrf, url)
        freed_phone = new_phone if ok else None
        message += f" | Free-number: {fn_msg}" if ok else f" | Free-number FAILED: {fn_msg}"
    return {"ok": True, "message": message, "shot": None, "freed_phone": freed_phone}


def _resolve_phone_store(user_id):
    """Which dict a /setphone-family READ should consult for this user, and
    whether it's the shared global one (for choosing the right save
    function). The master's pool lives in global_settings and is the
    fallback every non-overriding admin inherits; any admin who has run
    /setphone (or /addphone) for themselves gets their OWN entry in
    admin_phones, which takes priority and is exclusive to them -- it's
    never read or written by anyone else, including the master."""
    if not is_master(user_id):
        own = admin_phones.get(str(user_id))
        if own is not None:
            return own, False
    return global_settings, True


def _write_phone_store(user_id):
    """Where a /setphone-family WRITE should land for this caller. Unlike
    _resolve_phone_store() above, this never falls back to the shared pool
    for a plain admin -- a write always targets (and, on first use, creates)
    that admin's own exclusive record, so setting/adding a number can never
    modify the master's global pool or another admin's pool. Returns
    (store_dict, save_fn)."""
    if is_master(user_id):
        return global_settings, save_settings
    return admin_phones.setdefault(str(user_id), {}), save_admin_phones


def _next_fixed_phone(user_id):
    """Pop the next number from the caller's rotating phone pool (/setphone),
    advancing and persisting its "phone_idx" so consecutive rounds -- and
    rounds across a bot restart -- don't reuse the same real number back to
    back. Returns None if no pool applies to this user (the default: ask for
    a phone number each time). See _resolve_phone_store() for which pool
    ("own" exclusive vs the master's shared/default one) a given caller
    actually reads from.

    Rotating across N numbers instead of pinning one gives each number N-1
    rounds of breathing room before it's needed again, which is what actually
    matters here: free_phone_number()'s retry budget (up to ~10.5min, see
    main.py) makes a single free-number call eventually succeed almost always,
    but even a successful swap needs a few seconds for the site's own backend
    to make it visible to the register endpoint again (see the widened
    settle-wait in free_phone_number()) -- a single fixed number has zero
    slack for that, a pool of several has minutes of it for free."""
    store, is_global = _resolve_phone_store(user_id)
    phones = store.get("phones")
    if not phones:
        return None
    idx = store.get("phone_idx", 0) % len(phones)
    store["phone_idx"] = (idx + 1) % len(phones)
    (save_settings if is_global else save_admin_phones)()
    return phones[idx]


async def _auto_restart(update, chat_id, sub_id):
    """Continue the continuous-mode loop (see /newacc) for lane sub_id, if
    it's still active. When a fixed phone pool applies to this caller
    (ROUND_COOLDOWN_SECS, /setphone -- their own exclusive pool if they have
    one, otherwise the master's shared/default one, see
    _resolve_phone_store()), pause first -- the previous round's free-number
    swap (if any) already ran synchronously to completion before this point,
    but the site's backend still needs a moment to settle before the NEXT
    round's register call reliably sees it (see free_phone_number()'s widened
    settle-wait) -- firing that call immediately risks both "already in use"
    and tripping a WAF/rate-limit block from hammering the register endpoint.
    No delay when no pool is set -- a human has to type the next phone number
    anyway, which already paces things."""
    if (chat_id, sub_id) not in looping_chats:
        return
    store, _ = _resolve_phone_store(update.effective_user.id)
    if store.get("phones"):
        await asyncio.sleep(ROUND_COOLDOWN_SECS)
    await begin_signup(update, chat_id, sub_id)


async def _wait_for_free_proxy(update, sub_id):
    """Hold this lane until some proxy is under its hourly cap again.

    Returns True once one is free, False if the ceiling passed without one --
    the caller then stops rather than spending a phone number on an attempt
    the site is known to refuse.

    Re-checks every PROXY_WAIT_POLL_SECS instead of sleeping the whole
    computed wait in one go: another lane finishing, a rest expiring, or the
    master raising /proxycap can each free an address early, and one long
    sleep would ignore all three. Nothing is held open while waiting -- no
    session, no browser, no phone number -- so the cost of waiting is zero.
    """
    deadline = time.time() + PROXY_WAIT_CEILING_SECS
    told = False
    while time.time() < deadline:
        if _signups_paused():
            return False
        if _pick_signup_proxy() is not None:
            return True
        if not told:
            wait = _signup_proxy_wait_secs()
            await update.message.reply_text(
                f"⏳ [#{sub_id}] All {len(_signup_proxy_candidates())} proxies have used their "
                f"hourly limit ({_proxy_hourly_cap()} signups each). Waiting ~"
                f"{max(1, int(round(wait / 60)))} min for one to free up — no phone number "
                f"has been spent.")
            told = True
        await asyncio.sleep(PROXY_WAIT_POLL_SECS)
    await update.message.reply_text(
        f"⚠️ [#{sub_id}] Still no proxy under its hourly limit after "
        f"{int(PROXY_WAIT_CEILING_SECS // 60)} min — stopping this round. Raise the cap with "
        f"/proxycap <n>, add proxies with /proxypool, or send /newacc to try again.")
    return False


async def begin_signup(update, chat_id, sub_id):
    """Generate a new account and start a fresh session in lane sub_id.
    Shared by /newacc (each initial lane) and the continuous-mode
    auto-restart in handle_message() after that lane's signup finishes."""
    if _signups_paused():
        looping_chats.discard((chat_id, sub_id))
        return
    session = Session()
    session.acct = gen_account(profile_for(session.site_url or BOT_SITE_URL))
    # A master-set fixed password (/setpassword) overrides the random one
    # gen_account() just generated; /setpassword --random clears this so the
    # random default applies again.
    if global_settings.get("password"):
        session.acct["password"] = global_settings["password"]
    session.stage = "await_phone"
    # Proxy/URL are set globally by the master admin (/setproxy, /seturl),
    # applying to every admin's signups -- not a per-chat setting.
    # The global proxy, unless the site has blocked it and a /proxypool
    # backup is free -- see _pick_signup_proxy().
    session.proxy = _pick_signup_proxy(new_signup=True)
    # None means every proxy is spent for this hour or resting after a block
    # (only reachable with a cap set). Starting anyway would spend a phone
    # number on an attempt the site is already known to refuse, so the lane
    # waits instead -- _auto_restart() keeps the loop alive across the wait.
    if session.proxy is None and _signup_proxy_candidates():
        if not await _wait_for_free_proxy(update, sub_id):
            return
        if _signups_paused() or (chat_id, sub_id) not in looping_chats:
            return
        session.proxy = _pick_signup_proxy(new_signup=True)
    # canonical_url: a redirect-only domain (starexch365) would turn the
    # register POST into a GET -- even if one is already saved in settings.
    session.site_url = canonical_url(global_settings.get("url"))
    session.sub_id = sub_id
    session.created_by_id = update.effective_user.id if update.effective_user else None
    session.created_by_name = _user_label(update.effective_user)
    # Pins this session to one (executor, Chromium) slot for its whole life --
    # round-robin across BOT_CONCURRENCY slots so concurrent lanes (whether
    # from different chats or several lanes in one /newacc <n>) run on
    # different browsers/threads instead of queuing behind each other. Unused
    # (but still assigned, for simplicity) when use_fast is True below -- an
    # HTTP-fast session never touches _pw_executors[session.slot].
    session.slot = _next_slot()

    # /fast (global_settings["fast"]) requests HTTP-fast mode, but it only
    # actually applies if THIS signup's site supports it (supports_http_fast,
    # see sites/base.py) -- otherwise fall back to the browser, same as the
    # CLI's --fast. Decided once here (not per-message) since the site URL is
    # fixed for a session's whole life.
    fast_wanted = bool(global_settings.get("fast"))
    prof = profile_for(session.site_url or BOT_SITE_URL)
    session.use_fast = fast_wanted and prof.supports_http_fast
    fallback_note = ""
    if fast_wanted and not prof.supports_http_fast:
        fallback_note = f" (⚡ fast mode is ON, but {prof.key} needs a real browser — using it for this one)"

    # Same "requested but only applies if the site supports it" pattern as
    # use_fast above (see sites/base.py's supports_free_number) -- ON by
    # default (unlike use_fast/fast_wanted above), hence the True default:
    # only an explicit /freenumber off turns it off.
    free_number_wanted = bool(global_settings.get("free_number", True))
    session.free_number = free_number_wanted and prof.supports_free_number
    if free_number_wanted and not prof.supports_free_number:
        fallback_note += f" (🔓 free-number is ON, but {prof.key} doesn't support it — skipping that step)"

    sessions.setdefault(chat_id, {})[sub_id] = session

    tag = "⚡ " if session.use_fast else ""
    tag += "🔓 " if session.free_number else ""

    # /setphone pins every future signup to a rotating pool of real numbers
    # instead of prompting for one each time -- meant to pair with
    # free-number mode: each number gets freed right after the signup that
    # used it verifies, and _next_fixed_phone() rotates to a DIFFERENT number
    # next round rather than reusing the same one immediately, so a
    # slow-to-settle swap (see ROUND_COOLDOWN_SECS) has the rest of the
    # pool's rounds as extra slack before it's needed again. If a number
    # somehow still isn't free by the time its turn comes back around, that
    # round just reports phone_taken like any other run. Each admin's own
    # pool (if they've set one) is exclusive to them; otherwise they inherit
    # the master's shared/default pool -- see _resolve_phone_store().
    fixed_phone = _next_fixed_phone(update.effective_user.id)
    if fixed_phone:
        session.stage = "await_otp"  # _submit_phone() sets this properly; harmless placeholder
        await _submit_phone(update, chat_id, sub_id, session, fixed_phone, tag=tag,
                            fallback_note=fallback_note)
    else:
        session.stage = "await_phone"
        await update.message.reply_text(
            f"{tag}📱 [#{sub_id}] Send the phone number to use for this signup.{fallback_note}")


def _signups_paused():
    """True after the master's /stopall, until /resume. Kept in
    global_settings so a restart stays stopped -- a stop that a crash or
    redeploy silently undid would not be a stop."""
    return bool(global_settings.get("signups_paused"))


@require_role(is_master)
async def stopall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Master's kill switch: end every lane of every admin right now (same
    teardown as /cancel, for all chats) and refuse /newacc for everyone,
    master included, until /resume. A phone number already sent is not
    retried; an OTP not yet typed is simply never used."""
    global_settings["signups_paused"] = True
    save_settings()
    affected = {}
    for (cid, sid) in list(looping_chats):
        affected.setdefault(cid, set()).add(sid)
    looping_chats.clear()
    for cid in list(sessions):
        lanes = sessions.pop(cid, {}) or {}
        for sid, sess in list(lanes.items()):
            affected.setdefault(cid, set()).add(sid)
            try:
                await end_session(sess)
            except Exception as e:
                logger.warning(f"/stopall: closing chat {cid} lane {sid} failed: {e}")
    me = update.effective_chat.id
    for cid in affected:
        if cid == me:
            continue
        try:
            await context.bot.send_message(
                cid, "🛑 The master admin has stopped all signups. Your signup(s) were "
                     "cancelled; /newacc will work again once the master sends /resume.")
        except Exception as e:
            logger.warning(f"/stopall: could not notify chat {cid}: {e}")
    lanes_total = sum(len(v) for v in affected.values())
    logger.info(f"/stopall by {update.effective_user.id}: {lanes_total} lane(s) in "
                f"{len(affected)} chat(s) stopped")
    await update.message.reply_text(
        f"🛑 All signups STOPPED — {lanes_total} lane(s) across {len(affected)} chat(s) "
        "cancelled. No admin can start a new one (not even you) until you send /resume.")


@require_role(is_master)
async def resume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _signups_paused():
        await update.message.reply_text("Signups are not stopped — nothing to resume.")
        return
    global_settings.pop("signups_paused", None)
    save_settings()
    await update.message.reply_text(
        "▶️ Signups allowed again. Admins can start with /newacc.")


@require_role(is_admin)
async def newacc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if _signups_paused():
        await update.message.reply_text(
            "🛑 Signups are stopped by the master admin."
            + (" Send /resume to allow them again." if is_master(update.effective_user.id) else ""))
        return
    if sessions.get(chat_id):
        active = ", ".join(str(i) for i in sorted(sessions[chat_id]))
        await update.message.reply_text(
            f"You already have signup(s) in progress (lane(s) {active}). Reply with "
            "\"<lane> <phone/OTP>\" for the one it's waiting on, or send /cancel."
        )
        return

    count = 1
    if context.args:
        arg = context.args[0]
        if not arg.isdigit() or not (1 <= int(arg) <= MAX_PARALLEL_NEWACC):
            await update.message.reply_text(
                f"Usage: /newacc [count]  (count 1-{MAX_PARALLEL_NEWACC}, default 1)"
            )
            return
        count = int(arg)

    # Each lane now runs continuously: after that lane's signup finishes, a
    # new one starts automatically in the same lane until /done (or /cancel)
    # removes it.
    for sub_id in range(1, count + 1):
        looping_chats.add((chat_id, sub_id))
        await begin_signup(update, chat_id, sub_id)


@require_role(is_admin)
async def done_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if context.args and context.args[0].isdigit():
        lanes = [int(context.args[0])]
    else:
        lanes = sorted({sid for (cid, sid) in looping_chats if cid == chat_id}
                        | set(sessions.get(chat_id, {})))
    if not lanes:
        await update.message.reply_text("Not in continuous mode.")
        return

    stopped, in_progress = [], []
    for sub_id in lanes:
        was_looping = (chat_id, sub_id) in looping_chats
        looping_chats.discard((chat_id, sub_id))
        if not was_looping:
            continue
        (in_progress if sub_id in sessions.get(chat_id, {}) else stopped).append(sub_id)

    if not stopped and not in_progress:
        await update.message.reply_text("Not in continuous mode.")
        return
    parts = []
    if in_progress:
        parts.append(f"Will stop after the current signup finishes (lane(s) {', '.join(map(str, in_progress))}).")
    if stopped:
        parts.append(f"Continuous mode stopped (lane(s) {', '.join(map(str, stopped))}).")
    await update.message.reply_text(" ".join(parts))


@require_role(is_admin)
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if context.args and context.args[0].isdigit():
        lanes = [int(context.args[0])]
    else:
        lanes = sorted({sid for (cid, sid) in looping_chats if cid == chat_id}
                        | set(sessions.get(chat_id, {})))

    cancelled = []
    for sub_id in lanes:
        looping_chats.discard((chat_id, sub_id))
        session = sessions.get(chat_id, {}).pop(sub_id, None)
        if session:
            await end_session(session)
            cancelled.append(sub_id)
    if chat_id in sessions and not sessions[chat_id]:
        del sessions[chat_id]

    if cancelled:
        await update.message.reply_text(
            f"🛑 Cancelled signup(s) in lane(s) {', '.join(map(str, cancelled))}."
        )
    else:
        await update.message.reply_text("No signup in progress.")


@require_role(is_master)
async def setpassword(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Usage: /setpassword <password>  (fixed password for every future signup)\n"
            "/setpassword --random  (back to a random password per signup, the default)"
        )
        return
    if context.args[0] == "--random":
        if global_settings.pop("password", None) is not None:
            save_settings()
        await update.message.reply_text(
            "🔑 Password mode: RANDOM — each new signup gets its own random password again."
        )
        return
    password = context.args[0]
    global_settings["password"] = password
    save_settings()
    await update.message.reply_text(
        f"🔑 Password mode: FIXED — every future signup will use: {password}\n"
        "Use /setpassword --random to go back to random passwords."
    )


@require_role(is_master)
async def show_password(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pw = global_settings.get("password")
    if pw:
        await update.message.reply_text(f"🔑 Password mode: FIXED — {pw}")
    else:
        await update.message.reply_text("🔑 Password mode: RANDOM (default, per-signup)")


@require_role(is_admin)
async def setphone_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/setphone <number> [number2] [number3] ... -- replace the whole fixed
    phone pool with the given number(s), pinning every future /newacc to
    rotating through them instead of prompting for a phone number each time
    (see _next_fixed_phone()/begin_signup()): begin_signup() skips the "send
    the phone number" prompt entirely and goes straight to submitting the
    form, so a continuous run only ever asks for the OTP. Meant to pair with
    free-number mode (on by default, see /freenumber): each number gets freed
    right after the signup that used it verifies, and rotating means it isn't
    needed again for the rest of a lap through the pool -- unlike a single
    fixed number, which needs the free-number swap (plus the site's own
    settle time -- see ROUND_COOLDOWN_SECS/free_phone_number()) to fully land
    before the very next round. A single-number pool still works exactly like
    the old /setphone did, just with less slack. If a number somehow still
    isn't free by the time its turn comes back around, that round just
    reports phone_taken like any other run -- there's no fallback beyond the
    rest of the pool.

    Usable by admins now, not just the master -- but the two write to
    different places (see _write_phone_store()). The master's pool is the
    shared/default one, inherited by any admin who hasn't set their own.
    A plain admin's /setphone instead creates/replaces THEIR OWN pool,
    exclusive to them -- it never touches the master's pool or any other
    admin's, and takes priority over the shared one for that admin's own
    /newacc runs."""
    user_id = update.effective_user.id
    master = is_master(user_id)
    if not context.args:
        await update.message.reply_text(
            "Usage: /setphone <number> [number2] [number3] ...  (rotate through these for every "
            "future signup of yours)\n"
            "/setphone --random  (back to asking for a phone number each time, the default)\n"
            "/addphone <number> · /delphone <number> — add/remove one number without "
            "replacing the whole pool" +
            ("" if master else "\n(This is YOUR OWN pool, exclusive to you -- it doesn't affect "
                                "the master's shared pool or other admins'.)")
        )
        return
    if context.args[0] == "--random":
        if master:
            changed = global_settings.pop("phones", None) is not None
            changed = (global_settings.pop("phone_idx", None) is not None) or changed
            if changed:
                save_settings()
            await update.message.reply_text(
                "📱 Phone mode: ASK EACH TIME — /newacc will prompt for a phone number again."
            )
        else:
            changed = admin_phones.pop(str(user_id), None) is not None
            if changed:
                save_admin_phones()
            if global_settings.get("phones"):
                await update.message.reply_text(
                    "📱 Your phone mode: back to the master's shared pool (your own override was removed)."
                )
            else:
                await update.message.reply_text(
                    "📱 Your phone mode: ASK EACH TIME — /newacc will prompt for a phone number again."
                )
        return
    bad = [p for p in context.args if not _valid_phone(p)]
    if bad:
        await update.message.reply_text(
            f"These don't look like valid phone numbers (digits only, 7-15 characters): {', '.join(bad)}"
        )
        return
    store, save_fn = _write_phone_store(user_id)
    store["phones"] = list(context.args)
    store["phone_idx"] = 0
    save_fn()
    scope = "" if master else " for your signups only (exclusive to you)"
    if len(context.args) == 1:
        await update.message.reply_text(
            f"📱 Phone mode: FIXED{scope} — every future signup will use: {context.args[0]}\n"
            "/newacc will skip straight to asking for the OTP. Add more numbers with /addphone "
            "to rotate through a pool instead, or /setphone --random to go back to being asked "
            "each time."
        )
    else:
        listed = ", ".join(context.args)
        await update.message.reply_text(
            f"📱 Phone mode: ROTATING POOL ({len(context.args)} numbers){scope} — {listed}\n"
            "/newacc will skip straight to asking for the OTP, cycling through these one per "
            "round. /setphone --random to go back to being asked each time."
        )


@require_role(is_admin)
async def addphone_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/addphone <number> -- append one number to the caller's fixed phone
    pool (/setphone) without replacing the rest of it. Does not reset the
    rotation position, so already-scheduled numbers keep their order; the new
    number joins the end of the rotation. Same master-vs-admin scoping as
    /setphone (see _write_phone_store()) -- a plain admin's first /addphone
    creates their own exclusive pool from scratch, it does not copy or
    extend the master's shared one."""
    user_id = update.effective_user.id
    if not context.args:
        await update.message.reply_text("Usage: /addphone <number>")
        return
    phone = context.args[0]
    if not _valid_phone(phone):
        await update.message.reply_text(
            "That doesn't look like a valid phone number (digits only, 7-15 characters)."
        )
        return
    store, save_fn = _write_phone_store(user_id)
    phones = store.setdefault("phones", [])
    if phone in phones:
        await update.message.reply_text(f"📱 {phone} is already in the pool ({len(phones)} numbers).")
        return
    phones.append(phone)
    save_fn()
    await update.message.reply_text(f"📱 Added {phone} — pool is now {len(phones)} number(s): "
                                     f"{', '.join(phones)}")


@require_role(is_admin)
async def delphone_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/delphone <number> -- remove one number from the caller's fixed phone
    pool (/setphone). Leaves that pool in ASK EACH TIME mode (like /setphone
    --random) if this empties it -- for a plain admin, that also fully
    removes their override so they go back to inheriting the master's
    shared pool (see _resolve_phone_store())."""
    user_id = update.effective_user.id
    master = is_master(user_id)
    if not context.args:
        await update.message.reply_text("Usage: /delphone <number>")
        return
    phone = context.args[0]
    store, save_fn = _write_phone_store(user_id)
    phones = store.get("phones") or []
    if phone not in phones:
        await update.message.reply_text(f"📱 {phone} isn't in your current pool.")
        return
    phones.remove(phone)
    if phones:
        store["phones"] = phones
        store["phone_idx"] = store.get("phone_idx", 0) % len(phones)
        save_fn()
        await update.message.reply_text(f"📱 Removed {phone} — pool is now {len(phones)} number(s): "
                                         f"{', '.join(phones)}")
    else:
        if master:
            store.pop("phones", None)
            store.pop("phone_idx", None)
        else:
            admin_phones.pop(str(user_id), None)
        save_fn()
        await update.message.reply_text(
            f"📱 Removed {phone} — pool is now empty. Phone mode: ASK EACH TIME."
        )


@require_role(is_admin)
async def show_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Shows the pool that actually applies to the CALLER: their own
    exclusive one if they've set one (see _resolve_phone_store()), otherwise
    the master's shared/default pool they're inheriting, otherwise ASK EACH
    TIME."""
    user_id = update.effective_user.id
    master = is_master(user_id)
    store, is_global = _resolve_phone_store(user_id)
    phones = store.get("phones")
    if phones:
        idx = store.get("phone_idx", 0) % len(phones)
        scope = "" if master or not is_global else " (shared, set by the master admin)"
        owner = "" if master or is_global else " (exclusive to you)"
        if len(phones) == 1:
            await update.message.reply_text(f"📱 Phone mode: FIXED{scope}{owner} — {phones[0]}")
        else:
            await update.message.reply_text(
                f"📱 Phone mode: ROTATING POOL ({len(phones)} numbers){scope}{owner}, "
                f"next up: {phones[idx]}\n"
                f"Pool: {', '.join(phones)}\n"
                f"Round-trip cooldown between rounds: {ROUND_COOLDOWN_SECS:.0f}s"
            )
    else:
        await update.message.reply_text("📱 Phone mode: ASK EACH TIME (default, per-signup)")


@require_role(is_master)
async def fast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/fast on|off -- toggle HTTP-fast signup mode globally (applies to every
    admin's /newacc). When ON, each signup skips the browser entirely for
    sites whose profile sets supports_http_fast=True (currently cricmatch247
    only, see sites/cricmatch.py and CLAUDE.md's "HTTP-fast signup" section) --
    a real browser is still used automatically for any site that doesn't
    support it (spin24star: its register POST is WAF-gated behind a JS
    challenge, see main.py). No args shows the current state."""
    if not context.args:
        state = "ON" if global_settings.get("fast") else "OFF"
        await update.message.reply_text(
            f"⚡ Fast mode: {state}\n"
            "Usage: /fast on | /fast off\n\n"
            "When ON, /newacc skips the browser and hits the register API "
            "directly (cricmatch247 only, ~10-20x faster) -- more fragile to "
            "backend changes than driving the real form. Sites that need a "
            "real browser (e.g. spin24star's WAF challenge) fall back "
            "automatically either way."
        )
        return
    arg = context.args[0].lower()
    if arg not in ("on", "off"):
        await update.message.reply_text("Usage: /fast on | /fast off")
        return
    global_settings["fast"] = (arg == "on")
    save_settings()
    await update.message.reply_text(f"⚡ Fast mode: {'ON' if arg == 'on' else 'OFF'}")


@require_role(is_master)
async def freenumber_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/freenumber on|off -- toggle free-number mode globally (applies to
    every admin's /newacc). ON BY DEFAULT (unlike /fast) -- right after a
    signup's OTP verify succeeds, the account is immediately swapped onto a
    random throwaway phone number (sites whose profile sets
    supports_free_number=True -- currently cricmatch247 only, see
    sites/cricmatch.py and CLAUDE.md's "Freeing the signup phone number"
    section), freeing the real phone number just used so it can be entered
    again for the next signup. Sites that don't support it are skipped for
    that one signup, same fallback pattern as /fast. No args shows the
    current state."""
    if not context.args:
        state = "ON" if global_settings.get("free_number", True) else "OFF"
        await update.message.reply_text(
            f"🔓 Free-number mode: {state} (default: ON)\n"
            "Usage: /freenumber on | /freenumber off\n\n"
            "Right after a signup's OTP is verified, the account's "
            "registered mobile is swapped to a random throwaway number "
            "(cricmatch247 only) -- freeing the real phone number you just "
            "used so it can be reused for the next signup. Use /freenumber "
            "off to disable this."
        )
        return
    arg = context.args[0].lower()
    if arg not in ("on", "off"):
        await update.message.reply_text("Usage: /freenumber on | /freenumber off")
        return
    global_settings["free_number"] = (arg == "on")
    save_settings()
    await update.message.reply_text(f"🔓 Free-number mode: {'ON' if arg == 'on' else 'OFF'}")


@require_role(is_master)
async def setproxy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Usage: /setproxy host:port:username:password\n"
            "Also accepts host:port, or a scheme://user:pass@host:port URL."
        )
        return
    raw = context.args[0]
    try:
        parse_proxy(raw)
    except ValueError as e:
        await update.message.reply_text(f"Invalid proxy: {e}")
        return
    global_settings["proxy"] = raw
    save_settings()
    await update.message.reply_text(
        f"🌐 Global proxy set: {mask_proxy_display(raw)}\n"
        "💡 Tip: /testproxy to confirm it works before /newacc."
    )


@require_role(is_master)
async def show_proxy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = global_settings.get("proxy")
    if raw:
        await update.message.reply_text(f"🌐 Current global proxy: {mask_proxy_display(raw)}")
    else:
        await update.message.reply_text("🌐 No proxy set — signups use a direct connection.")


@require_role(is_master)
async def clearproxy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if global_settings.pop("proxy", None) is not None:
        save_settings()
        if global_settings.get("proxy_pool"):
            await update.message.reply_text("🌐 Global proxy cleared — signups will use the "
                                            "/proxypool backups.")
        else:
            await update.message.reply_text("🌐 Global proxy cleared — signups will use a direct connection.")
    else:
        await update.message.reply_text("No proxy was set.")


@require_role(is_master)
async def proxypool_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/proxypool p1 p2 ... sets the backups, /proxypool off clears them,
    bare /proxypool shows the main proxy and every backup with its state."""
    args = context.args or []
    if args and args[0].lower() in ("off", "clear", "none"):
        global_settings.pop("proxy_pool", None)
        save_settings()
        await update.message.reply_text("🌐 Backup proxies cleared — signups use only the global proxy.")
        return
    if args:
        for raw in args:
            try:
                parse_proxy(raw)
            except ValueError as e:
                await update.message.reply_text(f"Invalid proxy {raw.split(':')[0]}: {e}")
                return
        global_settings["proxy_pool"] = list(dict.fromkeys(args))
        save_settings()
    cands = _signup_proxy_candidates()
    if not cands:
        await update.message.reply_text(
            "🌐 No proxies set. /setproxy <proxy> sets the main one, then "
            "/proxypool <p1> <p2> ... adds backups the bot switches to when the "
            "site blocks the main one.")
        return
    cap = _proxy_hourly_cap()
    usage = _proxy_usage_last_hour() if cap else {}
    if cap:
        head = (f"🌐 Signup proxies — least-used first, each capped at {cap}/hour "
                f"(a blocked one also rests {int(round(PROXY_BLOCK_REST_SECS / 60))} min):")
    else:
        head = ("🌐 Signup proxies (used top to bottom; a blocked one rests "
                f"{int(round(PROXY_BLOCK_REST_SECS / 60))} min). No hourly cap — /proxycap <n>:")
    lines = [head]
    for raw in cands:
        used = usage.get(_proxy_label(raw), [0])[0]
        if _proxy_resting(raw):
            left = int((_proxy_rest_until[raw] - time.time()) // 60) + 1
            state = f"⛔ resting, ~{left} min left"
        elif cap and used >= cap:
            state = "🚫 hourly limit reached"
        else:
            state = "✅ ready"
        tally = f" — {used}/{cap} this hour" if cap else ""
        lines.append(f"• {_proxy_host(raw)}{tally} — {state}")
    nxt = _pick_signup_proxy()
    if nxt:
        lines.append(f"Next signup uses: {_proxy_host(nxt)}")
    elif cap:
        lines.append(f"Every proxy is spent — next one frees in about "
                     f"{max(1, int(round(_signup_proxy_wait_secs() / 60)))} min.")
    await update.message.reply_text("\n".join(lines))


@require_role(is_master)
async def proxycap_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/proxycap <n> caps each proxy at n signup ATTEMPTS per hour;
    /proxycap off removes the cap; bare /proxycap shows it with this hour's
    tally. Counted from accounts.db, so it survives a restart."""
    args = context.args or []
    if args:
        word = args[0].lower()
        if word in ("off", "0", "none", "clear"):
            global_settings.pop("proxy_hourly_cap", None)
            save_settings()
            await update.message.reply_text(
                "🌐 Hourly proxy cap removed — proxies are used until the site blocks them.")
            return
        try:
            n = int(word)
            if n < 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Usage: /proxycap <number per hour>, or /proxycap off")
            return
        global_settings["proxy_hourly_cap"] = n
        save_settings()
    cap = _proxy_hourly_cap()
    cands = _signup_proxy_candidates()
    if not cap:
        await update.message.reply_text(
            "🌐 No hourly cap set. /proxycap <n> limits EACH proxy to n signup "
            "attempts per hour and spreads signups across the pool least-used first.")
        return
    usage = _proxy_usage_last_hour()
    spent = sum(min(cap, usage.get(_proxy_label(r), [0])[0]) for r in cands)
    lines = [f"🌐 Hourly cap: {cap} signups per proxy.",
             f"Pool: {len(cands)} proxies → up to {cap * len(cands)} signups an hour.",
             f"Used this hour: {spent}."]
    for raw in cands:
        used = usage.get(_proxy_label(raw), [0])[0]
        lines.append(f"• {_proxy_host(raw)} — {used}/{cap}")
    await update.message.reply_text("\n".join(lines))


@require_role(is_master)
async def staticmix_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/staticmix <n> sends 1-in-n NEW signups out on a STATIC /proxypool IP
    instead of the rotating main proxy (the rest stay on the main); /staticmix
    off turns it off; bare /staticmix shows it. Only does anything when the main
    proxy is a rotating gateway AND /proxypool holds fixed IPs."""
    args = context.args or []
    if args:
        word = args[0].lower()
        if word in ("off", "0", "none", "clear"):
            global_settings.pop("static_mix", None)
            save_settings()
            await update.message.reply_text(
                "🔀 Static mix off — every signup uses the main proxy.")
            return
        try:
            n = int(word)
            if n < 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text(
                "Usage: /staticmix <n> (1-in-n signups on a static pool IP), or /staticmix off")
            return
        global_settings["static_mix"] = n
        save_settings()
    mix = _static_mix()
    if not mix:
        await update.message.reply_text(
            "🔀 Static mix off. /staticmix <n> sends every n-th signup out on a "
            "fixed /proxypool IP (the rest on the rotating main proxy).")
        return
    main = global_settings.get("proxy")
    pool = [p for p in (global_settings.get("proxy_pool") or []) if p]
    pct = int(round(100 / mix))
    lines = [f"🔀 Static mix: 1 in {mix} signups (~{pct}%) on a fixed pool IP, "
             f"the rest on the main proxy."]
    if not main:
        lines.append("⚠️ No main proxy set (/setproxy) — mix inactive.")
    if not pool:
        lines.append("⚠️ No /proxypool IPs set — mix inactive, every signup on the main.")
    else:
        lines.append("Fixed pool: " + ", ".join(_proxy_host(p) for p in pool))
    await update.message.reply_text("\n".join(lines))


@require_role(is_master)
async def seturl(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /seturl https://example.com")
        return
    url = context.args[0]
    if not (url.startswith("http://") or url.startswith("https://")):
        await update.message.reply_text("URL must start with http:// or https://")
        return
    real = canonical_url(url)
    global_settings["url"] = real
    save_settings()
    note = ""
    if real != url:
        note = (f"\n↪️ {urlsplit(url).hostname} only redirects to "
                f"{urlsplit(real).hostname}, so signups go there directly "
                f"(btag kept).")
    await update.message.reply_text(f"🔗 Global site URL set: {real}{note}")


@require_role(is_master)
async def show_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = global_settings.get("url")
    await update.message.reply_text(f"🔗 Current global site URL: {url or BOT_SITE_URL}"
                                    + ("" if url else " (default)"))


@require_role(is_master)
async def clearurl(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if global_settings.pop("url", None) is not None:
        save_settings()
        await update.message.reply_text(f"🔗 Site URL reset to default: {BOT_SITE_URL}")
    else:
        await update.message.reply_text("No custom site URL was set.")


@require_role(is_master)
async def btag_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set (or show) just the btag affiliate/referral code, keeping whatever
    scheme/host/path the global site URL (or this bot's own default) already
    has -- so the master doesn't have to retype the whole URL to swap tags."""
    current_url = global_settings.get("url") or BOT_SITE_URL
    if not context.args:
        code = extract_referral_code(current_url)
        await update.message.reply_text(
            f"🏷 Current btag: {code}" if code else "🏷 No btag set on the current site URL."
        )
        return
    code = context.args[0]
    parts = urlsplit(current_url)
    new_url = canonical_url(urlunsplit(
        (parts.scheme, parts.netloc, parts.path, f"btag={code}", parts.fragment)))
    global_settings["url"] = new_url
    save_settings()
    await update.message.reply_text(f"🏷 Global site URL set: {new_url}")


def _blocking_test_proxy_once(proxy_conf, timeout_ms=30000):
    # Always slot 0 -- this is an on-demand diagnostic, not a throughput path,
    # so it's fine to briefly share slot 0's browser with a live signup.
    browser = _blocking_ensure_browser(0)
    bridge_proc = None
    try:
        proxy_conf, bridge_proc = maybe_bridge_proxy(proxy_conf)
    except RuntimeError as e:
        return {"ok": False, "error": f"Proxy bridge failed to start: {e}"}
    context = browser.new_context(proxy=proxy_conf)
    try:
        page = context.new_page()
        page.goto("https://api.ipify.org/?format=json", timeout=timeout_ms)
        text = page.inner_text("body").strip()
        return {"ok": True, "ip_info": text}
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}
    finally:
        context.close()
        stop_bridge(bridge_proc)


def _blocking_test_proxy(proxy_conf):
    """Runs on _pw_executors[0]. Opens a throwaway context with the given proxy
    and hits an IP-echo service to confirm it actually routes traffic. If an
    http(s):// proxy times out, automatically retries once as socks5:// --
    many proxy resellers (ProxyCheap included) issue SOCKS5-only endpoints
    that look identical to an HTTP proxy string."""
    result = _blocking_test_proxy_once(proxy_conf)
    if result["ok"]:
        return result

    server = proxy_conf.get("server", "")
    if server.startswith("http://") or server.startswith("https://"):
        alt = dict(proxy_conf)
        alt["server"] = "socks5://" + server.split("://", 1)[1]
        alt_result = _blocking_test_proxy_once(alt)
        if alt_result["ok"]:
            alt_result["note"] = ("Worked as socks5://, not http:// -- use a socks5:// "
                                  "prefix for this proxy going forward.")
            return alt_result
        result["also_tried_socks5"] = True
    return result


@require_role(is_master)
async def testproxy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = context.args[0] if context.args else global_settings.get("proxy")
    if not raw:
        await update.message.reply_text(
            "No proxy to test. Use /testproxy host:port:username:password, or /setproxy first."
        )
        return
    try:
        proxy_conf = parse_proxy(raw)
    except ValueError as e:
        await update.message.reply_text(f"Invalid proxy: {e}")
        return

    await update.message.reply_text(f"Testing {mask_proxy_display(raw)} (may take up to 30-60s)...")
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(_pw_executors[0], _blocking_test_proxy, proxy_conf)
    if result["ok"]:
        reply = f"Proxy works. Exit IP: {result['ip_info']}"
        if result.get("note"):
            reply += f"\n\n{result['note']}"
        await update.message.reply_text(reply)
    else:
        reply = f"Proxy failed: {result['error']}"
        if result.get("also_tried_socks5"):
            reply += "\n(also tried socks5:// -- that failed too)"
        reply += (
            "\n\nA timeout (rather than an immediate auth error) usually means "
            "either the wrong protocol or the proxy needs your current IP "
            "whitelisted. Check your ProxyCheap dashboard for: (1) whether "
            "auth is username/password or IP-whitelist mode, (2) whether this "
            "is an HTTP or SOCKS5 endpoint, (3) that the proxy isn't expired."
        )
        await update.message.reply_text(reply)


def _blocking_test_baccarat(username, password, amount):
    """Runs on _pw_executors[0]. Hands slot 0's browser to main.test_baccarat(),
    which opens (and closes) its own context through _open_table_for -- the
    same route /run uses, so this cannot drift from it. Uses the global proxy
    (like signups/hedge) so a datacenter box whose IP the site WAF-blocks can
    still reach the login/casino.

    The context is deliberately NOT built here any more: a bare new_context()
    carries headless Chromium's default user agent, which winclash's WAF
    flat-403s, and it also skips the navigation-interstitial clearing that
    site needs before a login button exists. _open_table_for does both."""
    browser = _blocking_ensure_browser(0)
    raw = global_settings.get("proxy")
    proxy_conf = parse_proxy(raw) if raw else None
    bridge_proc = None
    try:
        proxy_conf, bridge_proc = maybe_bridge_proxy(proxy_conf)
    except RuntimeError as e:
        return {"ok": False, "messages": [f"Proxy bridge failed to start: {e}"], "shot": None}
    try:
        return test_baccarat(browser, username, password, amount,
                             site_url=BOT_SITE_URL, proxy_conf=proxy_conf,
                             proxy=raw)
    except PWError as e:
        return {"ok": False, "messages": [f"Playwright error: {str(e)[:300]}"], "shot": None}
    finally:
        stop_bridge(bridge_proc)


def _blocking_free_number(username, password):
    """Runs on _pw_executors[0]. Opens a throwaway context (same "share slot
    0, always clean up" pattern as _blocking_test_baccarat) and calls
    main.free_account_number() to log into an EXISTING account and swap its
    mobile number to a random new one."""
    browser = _blocking_ensure_browser(0)
    raw = global_settings.get("proxy")
    proxy_conf = parse_proxy(raw) if raw else None
    bridge_proc = None
    try:
        proxy_conf, bridge_proc = maybe_bridge_proxy(proxy_conf)
    except RuntimeError as e:
        return {"ok": False, "messages": [f"Proxy bridge failed to start: {e}"],
                "shot": None, "freed_phone": None}
    context = browser.new_context(proxy=proxy_conf) if proxy_conf else browser.new_context()
    try:
        page = context.new_page()
        return free_account_number(page, username, password, site_url=BOT_SITE_URL)
    except PWError as e:
        return {"ok": False, "messages": [f"Playwright error: {str(e)[:300]}"],
                "shot": None, "freed_phone": None}
    finally:
        context.close()
        stop_bridge(bridge_proc)


@require_role(is_master)
async def freenum_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Log into an EXISTING account and free up its current phone number by
    swapping it to a random new one (same mechanism the signup flow uses
    automatically after OTP verify -- see main.py's free_phone_number()).
    Master-only: takes another account's credentials as a chat argument, same
    restricted scope as /testbaccarat."""
    args = context.args
    if len(args) != 2:
        await update.message.reply_text(
            "Usage: /freenum <username> <password>\n\n"
            "Logs into an EXISTING account and frees up its current phone "
            "number by swapping it to a random new one, so that number can "
            "be reused for another signup."
        )
        return

    username, password = args[0], args[1]
    await update.message.reply_text(f"Freeing the phone number on {username}...")
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(_pw_executors[0], _blocking_free_number,
                                        username, password)

    status = "OK" if result["ok"] else "FAILED"
    caption = f"Free-number [{status}] for {username}\n" + "\n".join(result["messages"])
    if result.get("freed_phone"):
        caption += f"\nNew number: {result['freed_phone']}"
    await send_result_photo(update, result.get("shot"), caption[:1024])


def _blocking_change_password(username, current_password, new_password):
    """Runs on _pw_executors[0]. Opens a throwaway context (same "share slot
    0, always clean up" pattern as _blocking_test_baccarat/_blocking_free_number)
    and calls main.change_account_password_via_login() to log into an
    EXISTING account and change its password via the confirmed
    POST /changePassword endpoint (see sites/cricmatch.py)."""
    browser = _blocking_ensure_browser(0)
    raw = global_settings.get("proxy")
    proxy_conf = parse_proxy(raw) if raw else None
    bridge_proc = None
    try:
        proxy_conf, bridge_proc = maybe_bridge_proxy(proxy_conf)
    except RuntimeError as e:
        return {"ok": False, "messages": [f"Proxy bridge failed to start: {e}"],
                "shot": None, "new_password": None}
    context = browser.new_context(proxy=proxy_conf) if proxy_conf else browser.new_context()
    try:
        page = context.new_page()
        return change_account_password_via_login(page, username, current_password,
                                                  new_password, site_url=BOT_SITE_URL)
    except PWError as e:
        return {"ok": False, "messages": [f"Playwright error: {str(e)[:300]}"],
                "shot": None, "new_password": None}
    finally:
        context.close()
        stop_bridge(bridge_proc)


@require_role(is_master)
async def cp_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start a password-change flow: /cp alone, then the NEXT plain-text
    message in this chat is parsed as "<username> <current_password>
    [new_password]" and run through change_account_password_via_login() (see
    handle_cp_message() below). Master-only, same restricted scope as
    /freenum and /testbaccarat -- mutates a real account's login credential.

    NOTE (confirmed live 2026-07-30): cricmatch247 refuses this with
    "please add phone number before changing the password" for an account
    with no verified mobile number attached -- not a bug here, a real
    business rule on the site's side. The rejection message is surfaced
    verbatim in the reply."""
    pending_changepassword.add(update.effective_chat.id)
    await update.message.reply_text(
        "Send: <username> <current_password> [new_password]\n\n"
        "If new_password is omitted, a random policy-compliant one is "
        "generated and reported back. The account needs a verified mobile "
        "number -- the site refuses this otherwise."
    )


async def handle_cp_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Text handler for the /cp flow. Only acts if this chat is pending (set
    by cp_cmd) and the sender is master; otherwise ignores the message --
    password mode has no other use for plain text, but this guard keeps a
    stray message from a non-master chat member from doing anything."""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id if update.effective_user else None
    if chat_id not in pending_changepassword or not is_master(user_id):
        return
    pending_changepassword.discard(chat_id)

    parts = (update.message.text or "").split()
    if len(parts) not in (2, 3):
        await update.message.reply_text(
            "Couldn't parse that -- expected: <username> <current_password> "
            "[new_password]. Send /cp to try again."
        )
        return

    username, current_password = parts[0], parts[1]
    new_password = parts[2] if len(parts) == 3 else gen_password()

    await update.message.reply_text(f"Changing password for {username}...")
    loop = asyncio.get_running_loop()
    # Same split as password_changer.process_row(): the ~2s HTTP route where
    # the site is confirmed to accept an out-of-band change-password POST
    # (starexch, khelstake), else the browser login. It touches no Playwright
    # object, so it runs on the default pool, not a _pw_executors slot.
    if profile_for(BOT_SITE_URL).supports_http_change_password:
        result = await loop.run_in_executor(
            None, lambda: http_change_account_password(
                username, current_password, new_password,
                site_url=BOT_SITE_URL, proxy=global_settings.get("proxy")))
    else:
        result = await loop.run_in_executor(_pw_executors[0], _blocking_change_password,
                                            username, current_password, new_password)

    status = "OK" if result["ok"] else "FAILED"
    caption = f"Password change [{status}] for {username}\n" + "\n".join(result["messages"])
    if result.get("infra_block"):
        caption += ("\nThe site's firewall answered, not the site itself -- "
                    "nothing was changed. Wait a few minutes and send /cp again.")
    if result.get("new_password"):
        caption += f"\nNew password: {result['new_password']}"
    await update.message.reply_text(caption[:4096])


@require_role(is_master)
async def testbaccarat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Login + place a REAL bet on both Player and Banker in a live Baccarat
    table, to smoke-test that the third-party casino game integration works.
    Master-only: this spends real money and takes another account's
    credentials as a chat argument, so it gets the same restricted scope as
    /testproxy and /setpassword rather than being admin-usable. Verified live
    against cricmatch247 only -- see main.py's casino-testing section."""
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: /testbaccarat <username> <password> [amount]\n\n"
            "Logs into an EXISTING account and places a REAL bet on both "
            "Player and Banker in a live Baccarat table, to confirm the "
            "casino game integration actually works. This spends real "
            "money -- amount defaults to 100 (the table's minimum). Chip "
            "denomination isn't selectable, so the amount placed may not "
            "exactly match what you ask for; the reply reports what was "
            "actually placed, read back from the game itself."
        )
        return

    username, password = args[0], args[1]
    amount = 100
    if len(args) >= 3:
        try:
            amount = int(args[2])
        except ValueError:
            await update.message.reply_text("Amount must be a whole number.")
            return
        if amount <= 0:
            await update.message.reply_text("Amount must be positive.")
            return

    await update.message.reply_text(
        f"Testing Baccarat as {username}: {amount} on Player + {amount} on Banker "
        "(real money, may take up to a minute)..."
    )
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(_pw_executors[0], _blocking_test_baccarat,
                                        username, password, amount)

    status = "OK" if result["ok"] else "FAILED"
    caption = f"Baccarat test [{status}] for {username}\n" + "\n".join(result["messages"])
    await send_result_photo(update, result.get("shot"), caption[:1024])


# --- Mines: single-account zero-reveal wagering (BOT_MODE=mines) -----------
#
# One account, one table, no opponent. Each round stakes the amount, reveals
# NOTHING, and lets Spribe's own idle "Auto cashout in: N" countdown settle it
# at 1.00x -- so the stake comes back and the only product is turnover. There
# is no hedge here and no second side, which is why none of the /pair machinery
# above is reused.
#
# THE TILES ARE A <canvas>, so "reveal nothing" is structural, not a rule the
# code has to remember: mines.py has no code path that can touch the grid.

_mines_runs_active = {}  # account id (str) -> {"stop_event", "username", "proxy"}
_mines_executor = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_RUNS)

# Spreading runs over several exit IPs, and spacing the logins on each one.
# Found 2026-11-11 on funcrash at 10 wide: eight /run commands sent together
# all logged in through the one /setproxy IP in the same second and every one
# timed out ("session never became authenticated"), while the same accounts
# started ~20-30s apart minutes earlier had logged in fine. Seven live games on
# that one IP had also started failing with ERR_TUNNEL_CONNECTION_FAILED. Both
# are per-IP limits -- logins throttled per exit IP, tunnels per proxy -- so
# the fix is more IPs and no bursts, not a smaller number.
#
# MINES_PROXY_FILE: one proxy per line (proxies.residential.txt's format).
# Each run takes the least-busy one, ties in file order, so list the least
# shared IPs first. Unset or empty -> every run uses /setproxy's, as before.
MINES_PROXY_FILE = os.environ.get("MINES_PROXY_FILE", "").strip()
# Minimum gap between two run STARTS on the same exit IP. Covers the login,
# which comes ~7s after the start.
MINES_LOGIN_SPACING_SECS = float(os.environ.get("MINES_LOGIN_SPACING_SECS", "20"))
_mines_login_lock = threading.Lock()
_mines_next_login = {}  # proxy -> time.monotonic() the next start may begin


def _mines_proxy_pool():
    """Re-read on every /run, so editing the file needs no restart."""
    if not MINES_PROXY_FILE:
        return []
    try:
        with open(MINES_PROXY_FILE) as f:
            return [l.strip() for l in f
                    if l.strip() and not l.lstrip().startswith("#")]
    except OSError as e:
        logger.warning(f"MINES_PROXY_FILE unreadable ({e}); using /setproxy")
        return []


def _pick_mines_proxy():
    """The pool entry carrying the fewest live runs. Called on the event loop
    before the run is dispatched and recorded in _mines_runs_active straight
    away, so /run commands sent together each see the others' picks."""
    pool = _mines_proxy_pool()
    if not pool:
        return global_settings.get("proxy")
    busy = {}
    for rec in _mines_runs_active.values():
        busy[rec.get("proxy")] = busy.get(rec.get("proxy"), 0) + 1
    return min(pool, key=lambda p: (busy.get(p, 0), pool.index(p)))


def _wait_mines_login_slot(proxy, stop_event, say):
    """Book the next start slot on this exit IP and wait for it. The slot is
    booked under the lock and the wait happens outside it (tournament's
    _LoginPacer shape), but the wait is on stop_event so /stoprun cancels a
    queued run without it spending a login."""
    if MINES_LOGIN_SPACING_SECS <= 0:
        return
    with _mines_login_lock:
        now = time.monotonic()
        nxt = _mines_next_login.get(proxy, 0.0)
        delay = max(0.0, nxt - now)
        _mines_next_login[proxy] = max(now, nxt) + MINES_LOGIN_SPACING_SECS
    if delay:
        say(f"⏳ waiting {delay:.0f}s for a login slot on {_proxy_host(proxy)}")
        stop_event.wait(delay)


def _blocking_run_mines(loop, bot, chat_id, aid, creds, amount, rounds, mines_n,
                        stop_event, proxy):
    """Runs on _mines_executor -- its own worker thread and its own browser,
    like _blocking_run_pair, so concurrent runs share no Playwright object."""

    def progress(text):
        logger.info(f"[Mines #{aid}] {text}")
        try:
            asyncio.run_coroutine_threadsafe(
                bot.send_message(chat_id, f"[#{aid}] {text}"), loop)
        except Exception:
            pass

    _wait_mines_login_slot(proxy, stop_event, progress)
    if stop_event.is_set():
        return {"ok": True, "rounds_done": 0, "rounds_asked": rounds,
                "stake": amount, "mines": mines_n,
                "stop_reason": "stopped_by_user",
                "start_balance": None, "final_balance": None, "rounds": [],
                "messages": ["stopped while waiting for a login slot; "
                             "nothing was opened"]}
    try:
        return mines.run_mines_wager(
            creds["username"], creds["password"], BOT_SITE_URL,
            amount, rounds, mines=mines_n, proxy=proxy,
            progress=progress, stop_event=stop_event)
    except PWError as e:
        return {"ok": False, "rounds_done": 0, "rounds_asked": rounds,
                "stake": amount, "mines": mines_n,
                "stop_reason": "playwright_error",
                "start_balance": None, "final_balance": None, "rounds": [],
                "messages": [f"Playwright error: {str(e)[:300]}"]}


@require_role(is_master)
async def mines_addacc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/addacc <username> <password> -- store an account to wager with.
    Master-only; the reply never echoes the password back."""
    args = context.args
    if len(args) != 2:
        await update.message.reply_text(
            "Usage: /addacc <username> <password>\n"
            "Stores one account for Mines wagering.")
        return
    user, pw = args
    aid = str(mines_accounts["next_id"])
    mines_accounts["next_id"] += 1
    mines_accounts["accounts"][aid] = {
        "username": user, "password": pw,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    save_mines_accounts()
    await update.message.reply_text(
        f"✅ Account <b>#{aid}</b> saved — <b>{html.escape(user)}</b>\n"
        f"Run it with <code>/run {aid} &lt;amount&gt; &lt;rounds&gt;</code>",
        parse_mode="HTML")


@require_role(is_master)
async def mines_accs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/accs -- list the stored accounts. Passwords are never shown."""
    accs = mines_accounts["accounts"]
    if not accs:
        await update.message.reply_text("No accounts yet. Add one with /addacc.")
        return
    lines = ["💣 <b>Mines accounts</b>\n"]
    for aid, rec in sorted(accs.items(), key=lambda kv: int(kv[0])):
        running = "  🏃 running" if aid in _mines_runs_active else ""
        lines.append(f"<b>#{aid}</b>   {html.escape(rec['username'])}{running}\n")
    await update.message.reply_text("".join(lines)[:4000], parse_mode="HTML")


@require_role(is_master)
async def mines_delacc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/delacc <id> -- forget an account. Refused mid-run."""
    if not context.args:
        await update.message.reply_text("Usage: /delacc <id>")
        return
    aid = context.args[0].lstrip("#")
    if aid in _mines_runs_active:
        await update.message.reply_text(
            f"Account #{aid} is running — /stoprun {aid} first.")
        return
    if mines_accounts["accounts"].pop(aid, None) is None:
        await update.message.reply_text(f"No account #{aid}.")
        return
    save_mines_accounts()
    await update.message.reply_text(f"🗑 Account #{aid} removed.")


@require_role(is_master)
async def mines_run_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/run <account id> <amount> <rounds> [mines] -- wager without revealing."""
    args = context.args
    if len(args) not in (3, 4):
        await update.message.reply_text(
            "Usage: <code>/run &lt;account id&gt; &lt;amount&gt; &lt;rounds&gt; "
            "[mines]</code>\n\n"
            "Stakes &lt;amount&gt; for &lt;rounds&gt; rounds, revealing nothing. "
            "Each round ends on the game's own idle auto-cashout at 1.00x, so "
            "the stake comes back and only turnover is produced.\n"
            "[mines] is how many mines the board is set to (1–20, default 1); "
            "it changes nothing about the money when no tile is revealed.",
            parse_mode="HTML")
        return

    aid = args[0].lstrip("#")
    rec = mines_accounts["accounts"].get(aid)
    if not rec:
        await update.message.reply_text(f"No account #{aid}. See /accs.")
        return
    try:
        amount = float(args[1].replace("\u20b9", "").replace(",", ""))
        rounds = int(args[2])
        mines_n = int(args[3]) if len(args) == 4 else 1
    except ValueError:
        await update.message.reply_text("Amount, rounds and mines must be numbers.")
        return
    if amount <= 0 or rounds <= 0:
        await update.message.reply_text("Amount and rounds must be positive.")
        return
    if not 1 <= mines_n <= 20:
        await update.message.reply_text("Mines must be between 1 and 20.")
        return
    if aid in _mines_runs_active:
        await update.message.reply_text(f"Account #{aid} is already running.")
        return
    # One login per account at a time: two contexts betting the same login
    # would fight over the same round.
    busy = {r["username"] for r in _mines_runs_active.values()}
    if rec["username"] in busy:
        await update.message.reply_text(
            f"{rec['username']} is already in a run under another id.")
        return
    if len(_mines_runs_active) >= MAX_CONCURRENT_RUNS:
        await update.message.reply_text(
            f"Already running {MAX_CONCURRENT_RUNS} accounts (the limit).")
        return

    stop_event = threading.Event()
    proxy = _pick_mines_proxy()
    _mines_runs_active[aid] = {"stop_event": stop_event,
                               "username": rec["username"], "proxy": proxy}
    await update.message.reply_text(
        f"💣 <b>Mines run started</b>  (#{aid})\n"
        f"👤 <b>{html.escape(rec['username'])}</b>\n"
        f"💵 ₹{amount:,.2f} × {rounds} round(s),  {mines_n} mine(s)\n"
        f"🌐 via {html.escape(_proxy_host(proxy) if proxy else 'no proxy')}\n"
        f"🙈 no tile is ever revealed — every round auto-cashes at 1.00x",
        parse_mode="HTML")

    loop = asyncio.get_running_loop()
    try:
        summary = await loop.run_in_executor(
            _mines_executor, _blocking_run_mines, loop, context.bot,
            update.effective_chat.id, aid, rec, amount, rounds, mines_n,
            stop_event, proxy)
    finally:
        _mines_runs_active.pop(aid, None)

    mines_runs["runs"].append({
        "id": mines_runs["next_id"], "account_id": aid,
        "username": rec["username"], "stake": amount,
        "rounds_asked": rounds, "mines": mines_n,
        "exit_ip": _proxy_host(proxy) if proxy else None,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        **{k: summary.get(k) for k in
           ("ok", "rounds_done", "stop_reason", "start_balance",
            "final_balance", "rounds", "messages")}})
    mines_runs["next_id"] += 1
    save_mines_runs()

    await update.message.reply_text(
        _mines_summary_text(mines_runs["runs"][-1]), parse_mode="HTML")


def _mines_summary_text(r):
    def bal(v):
        return "—" if v is None else f"₹{v:,.2f}"

    sb, fb = r.get("start_balance"), r.get("final_balance")
    drift = ("—" if sb is None or fb is None else
             f"{'+' if fb >= sb else ''}{fb - sb:,.2f}")
    icon = "✅" if r.get("ok") else "❌"
    wagered = (r.get("rounds_done") or 0) * (r.get("stake") or 0)
    lines = [
        f"{icon} <b>Mines run #{r['id']}</b>  (account #{r['account_id']})",
        f"👤 {html.escape(r['username'])}",
        f"🎯 {r.get('rounds_done', 0)}/{r.get('rounds_asked', 0)} round(s) "
        f"at ₹{r.get('stake', 0):,.2f}",
        f"📊 turnover produced: <b>₹{wagered:,.2f}</b>",
        f"💰 {bal(sb)} → {bal(fb)}   (net {drift})",
        f"🛑 {html.escape(str(r.get('stop_reason')))}",
    ]
    if r.get("exit_ip"):
        lines.append(f"🌐 via {html.escape(r['exit_ip'])}")
    msgs = r.get("messages") or []
    if msgs:
        lines.append("")
        lines += [f"• {html.escape(str(mm))[:300]}" for mm in msgs[:4]]
    return "\n".join(lines)[:4000]


@require_role(is_master)
async def mines_stoprun(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/stoprun [id] -- stop one run, or all of them.

    Cooperative: the round already staked is NOT abandoned (its auto-cashout
    still settles it), the loop just doesn't start another."""
    if not _mines_runs_active:
        await update.message.reply_text("Nothing is running.")
        return
    if context.args:
        aid = context.args[0].lstrip("#")
        rec = _mines_runs_active.get(aid)
        if not rec:
            await update.message.reply_text(
                f"#{aid} isn't running. Active: "
                f"{', '.join(sorted(_mines_runs_active, key=int))}")
            return
        rec["stop_event"].set()
        await update.message.reply_text(
            f"🛑 Stopping #{aid} — the live round still settles itself.")
        return
    for rec in _mines_runs_active.values():
        rec["stop_event"].set()
    await update.message.reply_text(
        f"🛑 Stopping all {len(_mines_runs_active)} run(s) — each live round "
        f"still settles itself.")


@require_role(is_master)
async def mines_runs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/runs -- recent runs, newest first."""
    runs = mines_runs["runs"]
    if not runs:
        await update.message.reply_text("No runs yet.")
        return
    lines = ["💣 <b>Recent Mines runs</b>\n"]
    for r in reversed(runs[-12:]):
        icon = "✅" if r.get("ok") else "❌"
        lines.append(
            f"{icon} <b>#{r['id']}</b>  {html.escape(r['username'])}  "
            f"{r.get('rounds_done', 0)}/{r.get('rounds_asked', 0)} × "
            f"\u20b9{r.get('stake', 0):,.0f}  "
            f"({html.escape(str(r.get('stop_reason')))})\n")
    await update.message.reply_text("".join(lines)[:4000], parse_mode="HTML")


@require_role(is_master)
async def mines_runlog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/runlog <run id> -- the per-round balances of one run."""
    if not context.args:
        await update.message.reply_text("Usage: /runlog <run id>")
        return
    rid = context.args[0].lstrip("#")
    r = next((x for x in mines_runs["runs"] if str(x["id"]) == rid), None)
    if not r:
        await update.message.reply_text(f"No run #{rid}.")
        return
    lines = [_mines_summary_text(r), ""]
    for rr in r.get("rounds") or []:
        b = rr.get("balance")
        lines.append(f"R{rr['round']}   "
                     f"{'—' if b is None else f'₹{b:,.2f}'}")
    await update.message.reply_text("\n".join(lines)[:4000], parse_mode="HTML")


# --- Paired-account hedge betting (create pairs, run opposite-side bets) ---

def _blocking_run_pair(loop, bot, chat_id, pid, banker_creds, player_creds, amount, rounds,
                      stop_event, proxy=None, player_proxy=None):
    """Runs on _run_executor -- one worker thread per concurrent /run, fully
    independent of _pw_executors/slot 0 and of every other concurrent run.
    Drives main.run_paired_hedge with browser=None, so it launches its OWN
    temporary Banker browser on this thread in addition to the temporary
    Player browser + worker thread it already spins up internally -- two
    fully separate runs therefore share no browser, thread, or Playwright
    object at all. Streams per-round RESULTS back to the chat with
    run_coroutine_threadsafe (the asyncio loop lives on the bot's own thread,
    not this worker thread), prefixed with the pair id so concurrent runs'
    messages don't get confused for each other in the same chat. Setup-phase
    chatter (logging in, opening the casino, joining the table, retries) goes
    to the console log ONLY via setup_progress -- the chat just gets the
    "Run started" card, each hedged round, and the final summary."""

    def progress(text):
        logger.info(f"[Pair #{pid}] {text}")
        try:
            asyncio.run_coroutine_threadsafe(
                bot.send_message(chat_id, f"[Pair #{pid}] {text}"), loop)
        except Exception:
            pass

    def setup_progress(text):
        logger.info(f"[Pair #{pid}] {text}")

    try:
        return run_paired_hedge(
            banker_creds, player_creds, amount, rounds,
            site_url=BOT_SITE_URL, progress=progress, setup_progress=setup_progress,
            should_stop=stop_event.is_set,
            # The addresses are chosen per RUN by _pick_hedge_proxies(), not
            # read here, so two concurrent runs cannot land on one IP -- and
            # within a run each ID gets its own, so a /run is one login per
            # address instead of two.
            proxy=proxy, player_proxy=player_proxy, game=RUN_GAME)
    except PWError as e:
        return {"ok": False, "rounds_done": 0, "requested_rounds": rounds,
                "stop_reason": "playwright_error",
                "messages": [f"Playwright error: {str(e)[:300]}"],
                "shots": [], "game": RUN_GAME.key,
                "final_balance": {"banker": None, "player": None}}


@require_role(is_master)
async def cpair(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/pair <user1> <pass1> <user2> <pass2> -- store an account pair for hedge
    betting. Account 1 always bets BANKER, account 2 always bets PLAYER.
    Master-only; the reply never echoes the passwords back."""
    args = context.args
    if len(args) != 4:
        await update.message.reply_text(
            "Usage: /pair <user1> <pass1> <user2> <pass2>\n"
            "Creates a pair: account 1 bets BANKER, account 2 bets PLAYER.")
        return
    u1, p1, u2, p2 = args
    pid = str(pairs["next_id"])
    pairs["next_id"] += 1
    pairs["pairs"][pid] = {
        "banker": {"username": u1, "password": p1},
        "player": {"username": u2, "password": p2},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    save_pairs()
    await update.message.reply_text(
        f"✅ <b>Pair #{pid} created</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"{RUN_GAME.side_a_icon} {RUN_GAME.side_a_label}  <b>{html.escape(u1)}</b>\n"
        f"{RUN_GAME.side_b_icon} {RUN_GAME.side_b_label}  <b>{html.escape(u2)}</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"▶️ Run it: /run {pid} &lt;amount&gt; &lt;rounds&gt;",
        parse_mode="HTML")


@require_role(is_master)
async def pairs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/pairs -- list stored pairs (passwords omitted)."""
    if not pairs["pairs"]:
        await update.message.reply_text("No pairs yet. Create one with /pair.")
        return
    lines = ["👥 <b>Stored pairs</b>", "━━━━━━━━━━━━━━"]
    for pid, rec in sorted(pairs["pairs"].items(), key=lambda kv: int(kv[0])):
        created = (rec.get("created_at") or "").replace("T", " ")[:16]
        running = "  🏃 running" if pid in _active_runs else ""
        lines.append(
            f"<b>#{pid}</b>   {RUN_GAME.side_a_icon} {html.escape(rec['banker']['username'])}"
            f"   {RUN_GAME.side_b_icon} {html.escape(rec['player']['username'])}{running}\n"
            f"   🕒 {created}")
    lines.append("\n▶️ Run one with /run &lt;id&gt; &lt;amount&gt; &lt;rounds&gt;")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_role(is_master)
async def delpair(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/delpair <id> -- remove a stored pair."""
    if not context.args:
        await update.message.reply_text("Usage: /delpair <id>")
        return
    pid = context.args[0]
    if pid not in pairs["pairs"]:
        await update.message.reply_text(f"No pair #{pid}. See /pairs.")
        return
    if pid in _active_runs:
        await update.message.reply_text(f"Pair #{pid} is running. /stoprun {pid} first.")
        return
    pairs["pairs"].pop(pid)
    save_pairs()
    await update.message.reply_text(f"🗑 Pair #{pid} deleted.")


@require_role(is_master)
async def run_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/run <pair_id> <amount> <rounds> -- run the paired hedge: acc1 bets
    Banker and acc2 bets Player, <amount> each, on the SAME hand, repeating
    until <rounds> or one account runs low on balance. Real money.

    Several /run calls for DIFFERENT pairs can be active at once (up to
    MAX_CONCURRENT_RUNS) -- each drives two fully independent temporary
    browsers, see run_paired_hedge in main.py. A pair already running (or one
    that shares an account with a currently-running pair) is refused a second
    concurrent /run."""
    args = context.args
    if len(args) != 3:
        await update.message.reply_text(
            "Usage: /run <pair_id> <amount> <rounds>\n"
            "Logs into the pair, joins the SAME table, and each round bets "
            f"<amount> on {RUN_GAME.side_a_label} (acc1) and <amount> on "
            f"{RUN_GAME.side_b_label} (acc2) on the same round, until <rounds> is "
            "reached or one account runs low. Real money.\n"
            + ("<amount> can be any size the table's chips can add up to -- "
               "Rs.150 is placed as 100 + 50, Rs.1300 as 500 + 500 + 200 + 100. "
               "An amount the chips can't reach is refused before any bet, and "
               "tells you the closest one that works.\n"
               if RUN_GAME.selectable_chips else
               "This game has no selectable chip rail, so it bets the table's "
               "default chip (~Rs.100); if <amount> doesn't match, it stops after "
               "one hedged round and reports the real size.\n")
            + f"Multiple pairs can run at once (up to {MAX_CONCURRENT_RUNS}); "
            "see /runs for what's active.")
        return
    pid, amount_s, rounds_s = args
    if pid not in pairs["pairs"]:
        await update.message.reply_text(f"No pair #{pid}. See /pairs.")
        return
    try:
        amount, rounds = int(amount_s), int(rounds_s)
    except ValueError:
        await update.message.reply_text("amount and rounds must be whole numbers.")
        return
    if amount <= 0 or rounds <= 0:
        await update.message.reply_text("amount and rounds must be positive.")
        return
    if pid in _active_runs:
        await update.message.reply_text(f"Pair #{pid} is already running. /stoprun {pid} first.")
        return
    if len(_active_runs) >= MAX_CONCURRENT_RUNS:
        await update.message.reply_text(
            f"{MAX_CONCURRENT_RUNS} runs are already active (the max). "
            "/stoprun one first, or raise MAX_CONCURRENT_RUNS.")
        return
    rec = pairs["pairs"][pid]
    banker_user, player_user = rec["banker"]["username"], rec["player"]["username"]
    busy = {u for r in _active_runs.values() for u in (r["banker"], r["player"])}
    if banker_user in busy or player_user in busy:
        await update.message.reply_text(
            f"One of pair #{pid}'s accounts is already in use by another active run.")
        return

    # Pick this run's exit IP BEFORE it is registered as active, so the pool
    # is chosen against the runs actually in flight and this run cannot see
    # itself. Refused here rather than queued: a turned-away /run says why.
    raw_proxy, raw_player_proxy, why_not = _pick_hedge_proxies()
    if why_not:
        await update.message.reply_text(
            f"Not starting pair #{pid}: {why_not}.\n\n"
            "These sites block LOGINS per exit IP, so a second pair on an "
            "address already carrying one is what gets the whole address cut "
            "off -- the symptom is \"Could not open the tables\" on every new "
            "run while the seated ones keep playing. /stoprun a run to free "
            "its address, or add another line to the proxy pool.")
        return

    stop_event = threading.Event()
    _active_runs[pid] = {"stop_event": stop_event, "banker": banker_user,
                         "player": player_user, "proxy": raw_proxy,
                         "proxies": [p for p in {raw_proxy, raw_player_proxy} if p]}
    if not raw_proxy:
        proxy_line = "🌐 Proxy   none (direct connection)"
    elif raw_player_proxy and raw_player_proxy != raw_proxy:
        proxy_line = (
            f"🌐 {RUN_GAME.side_a_label}  {html.escape(mask_proxy_display(raw_proxy))}\n"
            f"🌐 {RUN_GAME.side_b_label}  {html.escape(mask_proxy_display(raw_player_proxy))}")
    else:
        proxy_line = f"🌐 Proxy   {html.escape(mask_proxy_display(raw_proxy))}"
    await update.message.reply_text(
        f"🎰 <b>Run started · Pair #{pid}</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"{RUN_GAME.side_a_icon} {RUN_GAME.side_a_label}  <b>{html.escape(rec['banker']['username'])}</b>\n"
        f"{RUN_GAME.side_b_icon} {RUN_GAME.side_b_label}  <b>{html.escape(rec['player']['username'])}</b>\n"
        f"💵 Stake   <b>₹{amount:,}</b> / side\n"
        f"🔁 Rounds  up to <b>{rounds}</b>\n"
        f"{proxy_line}\n"
        f"━━━━━━━━━━━━━━\n"
        f"⚠️ Real money · send /stoprun {pid} to halt",
        parse_mode="HTML")
    loop = asyncio.get_running_loop()
    try:
        summary = await loop.run_in_executor(
            _run_executor, _blocking_run_pair, loop, context.bot,
            update.effective_chat.id, pid, rec["banker"], rec["player"], amount, rounds,
            stop_event, raw_proxy, raw_player_proxy)
    finally:
        _active_runs.pop(pid, None)

    # Persist the run so it can be reviewed later via /runs, then save.
    run_id = pair_runs["next_id"]
    pair_runs["next_id"] += 1
    pair_runs["runs"].append({
        "run_id": run_id,
        "pair_id": pid,
        "banker_username": rec["banker"]["username"],
        "player_username": rec["player"]["username"],
        "amount": amount,
        "requested_rounds": summary["requested_rounds"],
        "rounds_done": summary["rounds_done"],
        "stop_reason": summary["stop_reason"],
        "mode": summary.get("game", RUN_GAME.key),
        # Which exit IP this run logged in through, with no credentials in it
        # (_proxy_label). Recorded because a login failure on these sites is
        # almost always about the ADDRESS, and without this the only way to
        # tell which run used which IP was to read the bot log by timestamp.
        "proxy": _proxy_label(raw_proxy) if raw_proxy else None,
        # The Player side's own address (2026-12-19: one exit IP per ID).
        # None when both sides shared one, i.e. a pool of fewer than two.
        "player_proxy": (_proxy_label(raw_player_proxy)
                         if raw_player_proxy and raw_player_proxy != raw_proxy
                         else None),
        "started_at": summary.get("started_at"),
        "ended_at": summary.get("ended_at"),
        "start_balance": summary.get("start_balance", {}),
        "final_balance": summary.get("final_balance", {}),
        "rounds": summary.get("rounds", []),
        "unhedged_rounds": summary.get("unhedged_rounds", []),
        "messages": summary.get("messages", []),
        "cashout_trace": summary.get("cashout_trace", []),
        "cashout_live_dump": summary.get("cashout_live_dump", []),
        "cashout_click_diag": summary.get("cashout_click_diag", []),
        "shots": summary.get("shots", []),
    })
    save_pair_runs()

    sb, fb = summary.get("start_balance", {}), summary.get("final_balance", {})
    done, req = summary["rounds_done"], summary["requested_rounds"]
    icon = "✅" if summary.get("ok") else "⚠️"
    b_user = html.escape(rec["banker"]["username"])
    p_user = html.escape(rec["player"]["username"])
    lines = [
        f"{icon} <b>Run #{run_id} finished · Pair #{pid}</b>",
        f"━━━━━━━━━━━━━━",
        f"🎯 Rounds hedged  <b>{done}/{req}</b>",
        f"🛑 {_reason_label(summary['stop_reason'])}",
        f"━━━━━━━━━━━━━━",
        f"{RUN_GAME.side_a_icon} {b_user}   {_bal(fb.get('banker'))}  ({_net_tag(sb.get('banker'), fb.get('banker'))})",
        f"{RUN_GAME.side_b_icon} {p_user}   {_bal(fb.get('player'))}  ({_net_tag(sb.get('player'), fb.get('player'))})",
    ]
    notes = [m for m in summary.get("messages", []) if m]
    if notes:
        lines.append("━━━━━━━━━━━━━━")
        lines += [f"ℹ️ {html.escape(m)}" for m in notes]
    lines.append(f"\n📄 History: /runs {pid}  ·  /runlog {run_id}")
    await update.message.reply_text("\n".join(lines)[:4000], parse_mode="HTML")
    for shot in summary.get("shots", []):
        try:
            with open(shot, "rb") as f:
                await update.message.reply_photo(photo=f)
        except Exception:
            pass


@require_role(is_master)
async def stoprun(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/stoprun [pair_id] -- ask one active run (or, with no argument, EVERY
    active run) to stop after its current round. Several runs can be active
    at once now, so a bare /stoprun stops all of them rather than one implicit
    run."""
    if not _active_runs:
        await update.message.reply_text("No run is in progress.")
        return
    args = context.args
    if args:
        pid = args[0]
        if pid not in _active_runs:
            await update.message.reply_text(
                f"Pair #{pid} isn't running. Active: {', '.join(sorted(_active_runs, key=int))}")
            return
        _active_runs[pid]["stop_event"].set()
        await update.message.reply_text(f"🛑 Stopping pair #{pid} after its current round…")
        return
    for rec in _active_runs.values():
        rec["stop_event"].set()
    await update.message.reply_text(
        f"🛑 Stopping {len(_active_runs)} active run(s) after their current round…")


def _net(start, final):
    """Signed net change (final - start) as a display string, or '?' if either
    balance couldn't be read."""
    if start is None or final is None:
        return "?"
    d = final - start
    return f"+{d}" if d >= 0 else str(d)


# Human-readable labels for run stop reasons (plain words, per user preference).
_REASON_LABEL = {
    "completed": "Completed all rounds",
    "stopped_by_user": "Stopped by you",
    "no_open_window": "Missed the betting window too many times in a row",
    "setup_failed": "Could not open the tables",
    # Refused by the HTTP preflight before any browser opened -- see
    # main._hedge_preflight. Nothing was opened and no money moved.
    "account_not_ready": "Checked before starting — the site refused the account",
    "different_tables": "Accounts landed on different tables",
    "repeated_unhedged_exposure": "Too many one-sided landings in a row",
    "max_attempts_exceeded": "Gave up retrying before reaching the requested rounds",
    "amount_mismatch": "Chip size didn't match",
    "short_stake": "The stake kept landing short (still hedged, nothing exposed)",
    "banker_out_of_balance": f"{RUN_GAME.side_a_label} side ran low on balance",
    "player_out_of_balance": f"{RUN_GAME.side_b_label} side ran low on balance",
    "playwright_error": "Browser error",
    # Stock Market Live only -- see the cash-out block in run_paired_hedge.
    "no_cashout_window": "No cash-out window appeared",
    "cashout_partial": "Safety stop (one side still riding)",
    "cashout_failed": "Neither side cashed out (still hedged)",
    "chip_select_failed": "Could not select the chip size",
    "cashout_divergence": "Cash-outs didn't land together",
}


def _reason_label(reason):
    return _REASON_LABEL.get(reason, (reason or "unknown").replace("_", " "))


def _bal(v):
    """Format a balance value for chat, or an em-dash if unknown."""
    return f"₹{v:,}" if isinstance(v, int) else "—"


def _net_tag(start, final):
    """Net change with a sign and colour word, e.g. '+₹100'. '—' if unknown."""
    if not isinstance(start, int) or not isinstance(final, int):
        return "—"
    d = final - start
    return f"+₹{d:,}" if d >= 0 else f"−₹{abs(d):,}"


@require_role(is_master)
async def runs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/runs [pair_id] -- list past hedge runs, most recent first (all pairs,
    or just one pair_id). Use /runlog <run_id> for a run's per-round detail."""
    runs = pair_runs["runs"]
    filter_pid = None
    active = _active_runs
    if context.args:
        filter_pid = context.args[0]
        runs = [r for r in runs if r.get("pair_id") == filter_pid]
        active = {p: r for p, r in _active_runs.items() if p == filter_pid}
        header = f"Hedge runs · Pair #{filter_pid}"
        empty = f"No runs recorded for pair #{filter_pid} yet."
    else:
        header = "Recent hedge runs"
        empty = "No runs recorded yet. Start one with /run."
    if not runs and not active:
        await update.message.reply_text(empty)
        return
    lines = [f"📊 <b>{header}</b>", "━━━━━━━━━━━━━━"]
    if active:
        lines.append("🏃 <b>Active now</b>")
        for pid, rec in active.items():
            lines.append(f"   #{pid}  {RUN_GAME.side_a_icon} {html.escape(rec['banker'])}  {RUN_GAME.side_b_icon} {html.escape(rec['player'])}")
        lines.append("━━━━━━━━━━━━━━")
    for r in list(reversed(runs))[:15]:
        sb, fb = r.get("start_balance", {}), r.get("final_balance", {})
        icon = "✅" if r["stop_reason"] == "completed" else "⚠️"
        ended = (r.get("ended_at") or "").replace("T", " ")[:16]
        lines.append(
            f"{icon} <b>Run #{r['run_id']}</b> · pair {r['pair_id']} · "
            f"{r['rounds_done']}/{r['requested_rounds']} @ ₹{r['amount']:,}\n"
            f"   {RUN_GAME.side_a_icon} {html.escape(r['banker_username'])} {_net_tag(sb.get('banker'), fb.get('banker'))}"
            f"   {RUN_GAME.side_b_icon} {html.escape(r['player_username'])} {_net_tag(sb.get('player'), fb.get('player'))}\n"
            f"   {_reason_label(r['stop_reason'])} · {ended}")
    lines.append("\n📄 /runlog &lt;run_id&gt; for round-by-round detail")
    await update.message.reply_text("\n".join(lines)[:4000], parse_mode="HTML")


@require_role(is_master)
async def runlog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/runlog <run_id> -- per-round balance progression of one past run."""
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /runlog <run_id>  (ids from /runs)")
        return
    rid = int(context.args[0])
    rec = next((r for r in pair_runs["runs"] if r["run_id"] == rid), None)
    if rec is None:
        await update.message.reply_text(f"No run #{rid}. See /runs.")
        return
    sb, fb = rec.get("start_balance", {}), rec.get("final_balance", {})
    b_user = html.escape(rec["banker_username"])
    p_user = html.escape(rec["player_username"])
    started = (rec.get("started_at") or "").replace("T", " ")
    ended = (rec.get("ended_at") or "").replace("T", " ")
    lines = [
        f"📄 <b>Run #{rid} · Pair #{rec['pair_id']}</b>",
        f"{RUN_GAME.side_a_icon} {b_user} ({RUN_GAME.side_a_label})  vs  "
        f"{RUN_GAME.side_b_icon} {p_user} ({RUN_GAME.side_b_label})",
        f"💵 ₹{rec['amount']:,}/side · 🎯 {rec['rounds_done']}/{rec['requested_rounds']} rounds",
        f"🛑 {_reason_label(rec['stop_reason'])}",
        f"🕒 {started} → {ended}",
        "━━━━━━━━━━━━━━",
        f"Start   {RUN_GAME.side_a_icon} {_bal(sb.get('banker'))}   {RUN_GAME.side_b_icon} {_bal(sb.get('player'))}",
    ]
    # The gap column is how a SKIPPED window shows up: the table deals on a
    # fixed cadence, so a round that took about twice the usual gap means the
    # bot sat out a window rather than betting it. Printed per round and
    # averaged below, so "it is skipping bets" becomes a number instead of an
    # impression. Rounds recorded before 2026-12-09 carry no timing.
    gaps = [rr["gap"] for rr in rec.get("rounds", []) if rr.get("gap")]
    for rr in rec.get("rounds", []):
        gap = f"  +{rr['gap']:.0f}s" if rr.get("gap") else ""
        lines.append(f"R{rr['round']}      {RUN_GAME.side_a_icon} {_bal(rr.get('banker'))}   "
                     f"{RUN_GAME.side_b_icon} {_bal(rr.get('player'))}{gap}")
    lines.append(
        f"Final   {RUN_GAME.side_a_icon} {_bal(fb.get('banker'))} ({_net_tag(sb.get('banker'), fb.get('banker'))})"
        f"   {RUN_GAME.side_b_icon} {_bal(fb.get('player'))} ({_net_tag(sb.get('player'), fb.get('player'))})")
    if gaps:
        lines.append(
            f"⏱ Gap between rounds: avg {sum(gaps)/len(gaps):.0f}s · "
            f"fastest {min(gaps):.0f}s · slowest {max(gaps):.0f}s")
        slow = [g for g in gaps if g > 1.6 * min(gaps)]
        if slow:
            lines.append(
                f"   {len(slow)} of {len(gaps)} rounds took over 1.6x the "
                f"fastest gap — those are windows the bot sat out.")
    notes = [m for m in rec.get("messages", []) if m]
    if notes:
        lines.append("━━━━━━━━━━━━━━")
        lines += [f"ℹ️ {html.escape(m)}" for m in notes]
    await update.message.reply_text("\n".join(lines)[:4000], parse_mode="HTML")


@require_role(is_master)
async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """No args: overall status breakdown plus a per-btag count. One arg (a
    btag code): status breakdown for just that btag."""
    if context.args:
        btag = context.args[0]
        cur = conn.execute(
            "SELECT status, COUNT(*) FROM accounts WHERE referral_code = ? GROUP BY status",
            (btag,))
        rows = cur.fetchall()
        if not rows:
            await update.message.reply_text(f"No signups recorded for btag {btag}.")
            return
        total = sum(c for _, c in rows)
        lines = [f"📊 <b>btag {html.escape(btag)} — {total} signups</b>", "━━━━━━━━━━━━━━"]
        for status, count in rows:
            lines.append(f"   {html.escape(status)}:  <b>{count}</b>")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    cur = conn.execute("SELECT status, COUNT(*) FROM accounts GROUP BY status")
    rows = cur.fetchall()
    total = sum(c for _, c in rows)
    if not rows:
        await update.message.reply_text("No signups recorded yet.")
        return
    lines = [f"📊 <b>Signups — {total} total</b>", "━━━━━━━━━━━━━━", "<b>By status</b>"]
    for status, count in rows:
        lines.append(f"   {html.escape(status)}:  <b>{count}</b>")

    btag_rows = conn.execute(
        "SELECT COALESCE(referral_code, '(none)'), COUNT(*) FROM accounts "
        "GROUP BY referral_code ORDER BY COUNT(*) DESC"
    ).fetchall()
    lines.append("")
    lines.append("<b>By btag</b>")
    for code, count in btag_rows:
        lines.append(f"   {html.escape(str(code))}:  <b>{count}</b>")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


def _instance_site_key():
    """The site profile this signup bot is running against -- per-user stats
    are limited to it, since accounts.db is shared by every signup bot."""
    return profile_for(global_settings.get("url") or BOT_SITE_URL).key


@require_role(is_admin)
async def userstats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/userstats [days] -- signups per day, per admin, for this bot's site.
    The master sees every admin; a plain admin sees only their own."""
    days = 7
    if context.args:
        try:
            days = max(1, min(int(context.args[0]), 60))
        except ValueError:
            await update.message.reply_text("Usage: /userstats [days] — e.g. /userstats 7")
            return
    uid = update.effective_user.id
    site = _instance_site_key()
    rows = db.user_daily_stats(conn, days=days, site=site,
                               user_id=None if is_master(uid) else uid)
    if not rows:
        await update.message.reply_text(
            f"No signups on {site} in the last {days} day(s) with a recorded creator.")
        return

    head = "Your signups" if not is_master(uid) else "Signups by user"
    lines = [f"📊 <b>{head} — {html.escape(site)}, last {days} day(s)</b>",
             "<i>✅ successful / total attempts</i>"]
    totals = {}
    current_day = None
    for day, cid, cname, total, ok in rows:
        if day != current_day:
            current_day = day
            day_total = sum(t for d, _, _, t, _ in rows if d == day)
            day_ok = sum(o or 0 for d, _, _, _, o in rows if d == day)
            lines += ["", f"📅 <b>{day}</b> — ✅ {day_ok} / {day_total}"]
        who = cname or (str(cid) if cid else "(unknown — CLI or older rows)")
        lines.append(f"   {html.escape(who)}:  ✅ <b>{ok or 0}</b> / {total}")
        key = (cid, who)
        t = totals.setdefault(key, [0, 0])
        t[0] += ok or 0
        t[1] += total
    if is_master(uid) and len(totals) > 1:
        lines += ["", "<b>Period total per user</b>"]
        for (cid, who), (ok, total) in sorted(totals.items(), key=lambda kv: -kv[1][0]):
            lines.append(f"   {html.escape(who)}:  ✅ <b>{ok}</b> / {total}")

    text = "\n".join(lines)
    for i in range(0, len(text), 3800):
        await update.message.reply_text(text[i:i + 3800], parse_mode="HTML")


@require_role(is_master)
async def list_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/list [N] [filters] -- the same filter words /export takes (day, btag,
    status, site), so whatever is being exported can be eyeballed first. With
    no arguments it is the old "last 10 rows, any status"."""
    filters, label, err = _parse_account_filters(context.args, default_status=None)
    if err:
        await update.message.reply_text(err)
        return
    limit = filters.pop("limit", None) or 10
    limit = max(1, min(limit, 50))
    rows = db.list_accounts(conn, limit=limit, **filters)
    if not rows:
        await update.message.reply_text(
            "No accounts stored yet." if not context.args
            else f"No accounts match that filter ({label}).")
        return

    lines = []
    for row in rows:
        r = dict(zip(db.COLUMNS, row))
        line = (
            f"🧾 #{r['id']} · {r['status']} · {r['created_at']}\n"
            f"👤 {r['username']}\n"
            f"✉️ {r['email']}\n"
            f"🔑 {r['password']}\n"
            f"📱 {r['phone']}"
        )
        if r["proxy"]:
            line += f"\n🌐 {mask_proxy_display(r['proxy'])}"
        if r.get("created_by_id"):
            line += f"\n🙋 by {r['created_by_name'] or r['created_by_id']} ({r['created_by_id']})"
        if r["screenshot"]:
            line += f"\n🖼 {r['screenshot']}"
        if r["notes"]:
            line += f"\n📝 {r['notes']}"
        lines.append(line)

    # Telegram caps messages at ~4096 chars; chunk to stay safely under that.
    chunks, chunk = [], ""
    for line in lines:
        piece = line + "\n\n"
        if chunk and len(chunk) + len(piece) > 3500:
            chunks.append(chunk)
            chunk = ""
        chunk += piece
    if chunk:
        chunks.append(chunk)

    for c in chunks:
        await update.message.reply_text(c.strip())


@require_role(is_master)
async def photo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /photo <id> — see /list for ids.")
        return
    row_id = int(context.args[0])
    cur = conn.execute(
        f"SELECT {', '.join(db.COLUMNS)} FROM accounts WHERE id = ?", (row_id,)
    )
    row = cur.fetchone()
    if not row:
        await update.message.reply_text(f"No account with id {row_id}.")
        return
    r = dict(zip(db.COLUMNS, row))
    await send_result_photo(update, r["screenshot"], build_caption(r))


# /export and /list take the same filter words, parsed here once so the two
# cannot drift. Everything is optional and order does not matter -- each
# argument is recognised by its SHAPE, which is what lets "/export today
# failed 50" read the way it is spoken:
#
#   all                  every status (the default is successful signups only)
#   <status word>        success | failed | phone_taken | ...
#   <number>             a row limit
#   today | yesterday | <N>d | YYYY-MM-DD | <from>..<to>   -- see
#                        db.parse_day_filter; LOCAL days, both ends included
#   btag=<code>          one affiliate link's signups (the `referral_code`
#                        column). Written btag=, btag: or "btag <code>";
#                        "link" is accepted as a synonym because that is what
#                        the code is called in conversation.
#   site=<key>           one site's rows (accounts.db is shared by every bot)
#   http(s)://...        the exact site URL a signup ran against. Kept for
#                        compatibility, but btag= is usually what is meant by
#                        "link": the url column is an EXACT match and is NULL
#                        for every signup that used the bot's default URL, so
#                        it silently matches nothing far more often.
def _parse_account_filters(args, default_status="success"):
    """-> (filters dict for db.list_accounts/export_csv, human label, error).

    `error` is a message to show instead of running; the other two are
    meaningless then."""
    f = {"limit": None, "status": default_status, "url": None,
         "since": None, "until": None, "referral_code": None, "site": None}
    labels = []
    want_code = None          # set when a bare "btag"/"link" word is seen
    for raw in args:
        arg = raw.strip()
        if not arg:
            continue
        low = arg.lower()
        if want_code:
            f["referral_code"] = arg
            labels.append(f"link {arg}")
            want_code = None
            continue
        if arg.isdigit():
            f["limit"] = max(1, min(int(arg), 5000))
            labels.append(f"max {f['limit']} rows")
            continue
        if low.startswith(("http://", "https://")):
            f["url"] = arg
            labels.append(f"url {arg}")
            continue
        key, sep, val = arg.partition("=") if "=" in arg else arg.partition(":")
        key = key.lower()
        if sep and key in ("btag", "link", "ref", "referral"):
            if not val:
                return None, "", f"{arg} needs a code, e.g. btag=211079."
            f["referral_code"] = val
            labels.append(f"link {val}")
            continue
        if sep and key == "site":
            if not val:
                return None, "", f"{arg} needs a site key, e.g. site=cricmatch."
            f["site"] = val
            labels.append(f"site {val}")
            continue
        if low in ("btag", "link", "ref", "referral"):
            want_code = low
            continue
        if low == "all":
            f["status"] = None
            continue
        span = db.parse_day_filter(arg)
        if span:
            f["since"], f["until"] = span
            labels.append(f["since"] if f["since"] == f["until"]
                          else f"{f['since']} to {f['until']}")
            continue
        f["status"] = arg
    if want_code:
        return None, "", "btag/link needs a code after it, e.g. btag=211079."
    labels.insert(0, f["status"] if f["status"] else "every status")
    return f, ", ".join(labels), None


@require_role(is_master)
async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/export -- CSV of stored signups. Successful ones only unless told
    otherwise; filter by day, by affiliate link, by status, by site, by row
    count, in any order. See _parse_account_filters for the full vocabulary."""
    if context.args and context.args[0].lower() in ("help", "?"):
        await update.message.reply_text(
            "/export — CSV of stored signups (successful only by default).\n"
            "Mix these in any order:\n"
            "  all — every status · failed / phone_taken — one status\n"
            "  today · yesterday · 7d · 2026-12-09 · 2026-12-01..2026-12-09\n"
            "  btag=211079 — one affiliate link\n"
            "  site=cricmatch — one site · 200 — row limit\n"
            "Examples:\n"
            "  /export today\n"
            "  /export all 7d\n"
            "  /export btag=211079 today\n"
            "  /export failed yesterday 100")
        return
    filters, label, err = _parse_account_filters(context.args)
    if err:
        await update.message.reply_text(err + "\nSend /export help for the list.")
        return
    bits = [b for b in (filters["status"] or "all",
                        filters["since"] if filters["since"] == filters["until"]
                        else (f"{filters['since']}_{filters['until']}"
                              if filters["since"] else None),
                        filters["referral_code"], filters["site"]) if b]
    filename = "accounts_" + "_".join(str(b).replace("/", "-") for b in bits) + ".csv"
    await send_csv(update, filename, caption=f"Filter: {label}", **filters)


def _resolve_lane(chat_id, text):
    """Pick which lane a plain-text reply belongs to. Returns
    (session, rest_of_text, error_message) -- error_message is set (and the
    other two meaningless) if the reply couldn't be routed."""
    chat_sessions = sessions.get(chat_id)
    if not chat_sessions:
        return None, text, "No signup in progress. Send /newacc to start one."
    if len(chat_sessions) == 1:
        return next(iter(chat_sessions.values())), text, None
    # Multiple lanes active in this chat -- require a leading "<lane> " prefix
    # to disambiguate which one this phone/OTP is for.
    parts = text.split(maxsplit=1)
    if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) in chat_sessions:
        return chat_sessions[int(parts[0])], parts[1].strip(), None
    active = ", ".join(str(i) for i in sorted(chat_sessions))
    return None, text, (f"Multiple signups in progress (lane(s) {active}). Prefix your "
                         "reply with the lane number, e.g. \"1 9876543210\".")


def _pop_session(chat_id, sub_id):
    chat_sessions = sessions.get(chat_id)
    if not chat_sessions:
        return
    chat_sessions.pop(sub_id, None)
    if not chat_sessions:
        del sessions[chat_id]


async def _submit_phone(update, chat_id, sub_id, session, phone, tag="", fallback_note=""):
    """Kick off registration for `phone`: handles phone_taken/failure (ending
    the session, auto-restarting if looping) or success (transitioning to
    await_otp). Shared by handle_message()'s interactive "await_phone" branch
    and begin_signup()'s fixed-phone path (/setphone) -- `tag`/`fallback_note`
    are only passed by the latter, folding the ⚡/🔓/fallback info that would
    otherwise have gone into a "send the phone number" prompt into this first
    message instead, since that prompt is skipped entirely when a fixed phone
    is set."""
    loop = asyncio.get_running_loop()
    # Normalise BEFORE the row is inserted and before anything is reported,
    # so the database, the chat message and the form all carry the same
    # number. A country-coded number would otherwise be silently truncated by
    # the form's maxlength into a different one -- see main.normalize_phone.
    phone = normalize_phone(phone, session.site_url or BOT_SITE_URL)
    session.acct["phone"] = phone
    # host:port, never the raw string: this column is what /list, /export and
    # the CSV show, so it must name the address the site saw WITHOUT carrying
    # the proxy password into a file people pass around. See _proxy_label().
    session.acct["proxy"] = _proxy_label(session.proxy)
    session.acct["url"] = session.site_url
    session.acct["referral_code"] = extract_referral_code(session.site_url or BOT_SITE_URL)
    session.acct["created_by_id"] = session.created_by_id
    session.acct["created_by_name"] = session.created_by_name
    session.acct["site"] = profile_for(session.site_url or BOT_SITE_URL).key
    session.row_id = db.insert_account(conn, session.acct)
    await update.message.reply_text(
        f"{tag}⏳ [#{sub_id}] Submitting the signup form ({phone}) and "
        f"requesting an OTP, one moment…{fallback_note}")

    logger.info(f"#{session.row_id} {session.acct['username']}: submitting "
                f"(phone {phone}, url {session.site_url or BOT_SITE_URL}, "
                f"proxy {mask_proxy_display(session.proxy) if session.proxy else 'none'}, "
                f"fast={session.use_fast})")
    if session.use_fast:
        # No Playwright involved -- run on asyncio's default executor instead
        # of a _pw_executors[slot], so this doesn't queue behind (or block)
        # browser-based signups sharing that slot.
        result = await loop.run_in_executor(None, _blocking_http_register, session, phone)
    else:
        result = await loop.run_in_executor(
            _pw_executors[session.slot], _blocking_fill_and_register, session, phone)

    if result.get("phone_taken"):
        logger.warning(f"#{session.row_id} {session.acct['username']}: phone taken -- {result['message']}")
        db.update_status(conn, session.row_id, "phone_taken", notes=result["message"])
        await end_session(session)
        await update.message.reply_text(f"⚠️ [#{sub_id}] {result['message']}")
        _pop_session(chat_id, sub_id)
        await _auto_restart(update, chat_id, sub_id)
        return

    if not result["ok"]:
        # Failure: just a plain confirmation, no photo/caption/CSV -- the
        # real error is logged to the console and stored in accounts.db
        # (notes + screenshot columns), retrievable via /list or /export,
        # rather than pushed into the chat (which would mean sending the
        # account's username/email/password/phone/proxy on every failure).
        logger.error(f"#{session.row_id} {session.acct['username']}: FAILED -- "
                     f"{result['message']} (screenshot: {result.get('shot')})")
        db.update_status(conn, session.row_id, "failed", notes=result["message"],
                         screenshot=result.get("shot"))
        if result.get("blocked"):
            # The one failure worth explaining in chat: retrying straight
            # away is what keeps the block going, and the number is unspent.
            # Rest the blocked proxy so the NEXT signup goes out through a
            # /proxypool backup instead of straight back into the block.
            nxt = _rest_blocked_proxy(session.proxy)
            mins = int(round(PROXY_BLOCK_REST_SECS / 60))
            if nxt:
                logger.warning(f"#{session.row_id}: proxy {mask_proxy_display(session.proxy)} "
                               f"blocked by the site -- resting it {mins} min, next signup "
                               f"uses {mask_proxy_display(nxt)}")
                follow = (f"🔁 That proxy is resting for {mins} min; the next signup will use "
                          f"the backup {_proxy_host(nxt)} automatically.")
            elif _is_rotating_proxy(session.proxy):
                logger.warning(f"#{session.row_id}: site refused the signup through rotating "
                               f"proxy {mask_proxy_display(session.proxy)} -- not resting it "
                               f"(every connection is a new IP)")
            else:
                logger.warning(f"#{session.row_id}: proxy {mask_proxy_display(session.proxy)} "
                               f"blocked by the site -- no backup proxy free")
                follow = ("Wait a few minutes, or add backup proxies with /proxypool so the "
                          "bot can switch by itself.")
            unspent = f"No SMS was sent — you can use {session.acct.get('phone', phone)} again."
            if _is_rotating_proxy(session.proxy):
                # A rotating gateway already gives every signup a new IP, so
                # "this proxy is blocked" / "add backups" is the wrong advice,
                # and _rest_blocked_proxy() does not rest it either.
                await update.message.reply_text(
                    f"⛔ [#{sub_id}] Signup failed (#{session.row_id}): the site refused "
                    f"it before sending an SMS. This bot's proxy is rotating — every "
                    f"signup already goes out from a new IP — so the site itself is "
                    f"refusing signups right now, not blocking one proxy. If every "
                    f"number keeps failing, wait and try again later. {unspent}")
            else:
                await update.message.reply_text(
                    f"⛔ [#{sub_id}] Signup failed (#{session.row_id}): the site is blocking "
                    f"signups from this proxy right now (too many in a short time). {follow} "
                    f"{unspent}")
        else:
            await update.message.reply_text(f"❌ [#{sub_id}] Signup failed. (#{session.row_id})")
        await end_session(session)
        _pop_session(chat_id, sub_id)
        await _auto_restart(update, chat_id, sub_id)
        return

    session.stage = "await_otp"
    if result.get("late_otp_note"):
        # On funcrash this reply arrives once an exit IP has had a few
        # signups (.95 on 11-07, .184 on 11-09, 51.146.3.8 on 11-11), and the
        # OTP then mostly never comes. Keep THIS signup's OTP step open in
        # case it does, but rest the proxy so the NEXT one leaves through a
        # /proxypool backup instead of walking back into the same refusal.
        nxt = _rest_blocked_proxy(session.proxy)
        mins = int(round(PROXY_BLOCK_REST_SECS / 60))
        rotating = _is_rotating_proxy(session.proxy)
        switch = ("" if rotating else
                  f"The next signup will use the backup {_proxy_host(nxt)} automatically "
                  f"(this proxy rests {mins} min)." if nxt else
                  "No backup proxy is free -- add some with /proxypool.")
        logger.warning(f"#{session.row_id} {session.acct['username']}: site replied "
                       f"{result['late_otp_note']!r} -- treating it as a late OTP, "
                       f"OTP step opened; proxy {mask_proxy_display(session.proxy)} "
                       + ("rotating, not rested" if rotating else
                          f"resting, next signup uses "
                          f"{mask_proxy_display(nxt) if nxt else 'no backup'}"))
        await update.message.reply_text(
            f"📩 [#{sub_id}] The site answered \"{result['late_otp_note']}\" for {phone}. "
            f"If an OTP still arrives in a minute or two, send the {result['digits']}-digit "
            f"code. If none comes, /cancel (number not used up). {switch}".rstrip()
        )
        return
    logger.info(f"#{session.row_id} {session.acct['username']}: OTP screen reached")
    if session.use_fast:
        _start_otp_keepalive(session)
    await update.message.reply_text(
        f"📩 [#{sub_id}] OTP sent to {phone}. Send the {result['digits']}-digit code you received."
    )


@require_role(is_admin)
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    raw_text = (update.message.text or "").strip()
    session, text, error = _resolve_lane(chat_id, raw_text)
    if error:
        await update.message.reply_text(error)
        return
    sub_id = session.sub_id
    loop = asyncio.get_running_loop()

    if session.stage == "await_phone":
        if not _valid_phone(text):
            await update.message.reply_text(f"⚠️ [#{sub_id}] That doesn't look like a valid phone "
                                             "number (digits only, 7-15 characters). Try again.")
            return
        await _submit_phone(update, chat_id, sub_id, session, text)

    elif session.stage == "await_otp":
        if not text.isdigit():
            await update.message.reply_text(f"⚠️ [#{sub_id}] Send just the numeric OTP code.")
            return

        if session.use_fast:
            # Timed (2026-11-19) so a slow signup shows where its minutes went.
            logger.info(f"#{session.row_id} {session.acct['username']}: OTP code received, verifying")
            _otp_t0 = time.monotonic()
            result = await loop.run_in_executor(None, _blocking_http_verify_otp, session, text)
            logger.info(f"#{session.row_id} {session.acct['username']}: verify step took "
                        f"{time.monotonic() - _otp_t0:.0f}s")
        else:
            result = await loop.run_in_executor(
                _pw_executors[session.slot], _blocking_verify_otp, session, text)

        status = "success" if result["ok"] else "failed"
        if result["ok"]:
            logger.info(f"#{session.row_id} {session.acct['username']}: SUCCESS -- "
                        f"{result['message']}")
        else:
            logger.error(f"#{session.row_id} {session.acct['username']}: OTP verify FAILED -- "
                         f"{result['message']} (screenshot: {result.get('shot')})")
        db.update_status(conn, session.row_id, status,
                         notes=result["message"], screenshot=result.get("shot"))
        if result.get("freed_phone"):
            db.update_freed_phone(conn, session.row_id, result["freed_phone"])

        if result["ok"]:
            # Success: just a plain confirmation, no photo/caption/CSV -- the
            # account details stay in accounts.db, retrievable via /list or
            # /export later, but aren't pushed into the chat automatically.
            await update.message.reply_text(f"✅ [#{sub_id}] Signup successful! (#{session.row_id})")
        else:
            # Failure: same policy as a register failure above -- no
            # photo/caption/CSV in chat, error logged + stored in accounts.db.
            await update.message.reply_text(f"❌ [#{sub_id}] Signup failed. (#{session.row_id})")

        await end_session(session)
        _pop_session(chat_id, sub_id)
        await _auto_restart(update, chat_id, sub_id)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Not role-gated -- shows role-appropriate content instead of a blanket
    rejection, since an unauthorized user still needs to see their own ID."""
    if update.effective_user is None:
        return
    user_id = update.effective_user.id
    # Set this user's "/" menu on first contact too, not just in post_init():
    # a freshly-created bot instance gets "Chat not found" at startup for
    # every master/admin who hasn't opened a chat with it yet, and without
    # this the menu would stay empty until the next process restart.
    menu = MASTER_COMMANDS if is_master(user_id) else ADMIN_COMMANDS if is_admin(user_id) else None
    if menu is not None:
        try:
            await context.bot.set_my_commands(menu, scope=BotCommandScopeChat(chat_id=user_id))
        except Exception as e:
            logger.warning(f"Could not set command menu for {user_id} on /start: {e}")
    signup_admin_help = (
        f"/newacc [count] — start continuous test signups (asks phone → OTP, then "
        f"auto-starts the next). count runs that many in parallel (1-{MAX_PARALLEL_NEWACC}); "
        "reply \"<lane> <phone/OTP>\" when more than one is active\n"
        "/done [lane] — stop after the current signup finishes\n"
        "/cancel [lane] — abandon in-progress signup(s)\n"
        "/setphone <n> [n2] ... | --random · /addphone · /delphone · /phone — rotate a phone "
        "pool for YOUR signups; exclusive to you (falls back to the master's shared pool, if "
        "any is set, until you set your own)\n"
        "/userstats [days] — signups per day per user (master sees everyone, admins see their own)"
    )
    if is_master(user_id):
        sections = []
        if SIGNUP_ENABLED:
            sections.append(
                "📝 Signups\n" + signup_admin_help + "\n"
                "/stopall — stop EVERY admin's signups now; nobody can /newacc until "
                "/resume" + ("  (🛑 currently STOPPED)" if _signups_paused() else ""))
            sections.append(
                "📊 Data\n"
                "/list [N] — recent stored accounts\n"
                "/stats [btag] — counts by status (and btag)\n"
                "/photo <id> — resend an account's screenshot\n"
                "/export [day] [btag=…] [status] [N] — CSV (successful by default; "
                "'all' for every status; try /export today or /export help)"
            )
        if HEDGE_ENABLED:
            hedge = [
                f"🎰 {'Stock Market' if STOCKMARKET_ENABLED else 'Casino'} / hedge betting",
                f"/pair <u1> <p1> <u2> <p2> — create a pair "
                f"(acc1 {RUN_GAME.side_a_label}, acc2 {RUN_GAME.side_b_label})",
                "/pairs — list pairs   ·   /delpair <id> — remove one",
                "/run <pair> <amount> <rounds> — run the hedge   ·   /stoprun — halt it",
                "/runs [pair] — run history   ·   /runlog <run_id> — round-by-round",
            ]
            if GAMEPLAY_ENABLED:
                hedge.append("/testbaccarat <user> <pass> [amount] — single-account bet test")
            if STOCKMARKET_ENABLED:
                hedge.append("Table minimum is ₹10 — start with /run <pair> 10 1.")
            sections.append("\n".join(hedge))
        if MINES_ENABLED:
            sections.append(
                "💣 Mines — wagering without risk\n"
                "/addacc <user> <pass> — store an account   ·   /accs   ·   "
                "/delacc <id>\n"
                "/run <acc> <amount> <rounds> [mines] — stake and reveal "
                "NOTHING; each round ends on the game's own idle auto-cashout "
                "at 1.00x, so the stake comes back and only turnover is made\n"
                "/stoprun [acc] — stop after the current round   ·   "
                "/runs   ·   /runlog <run_id>\n"
                "The run halts by itself if a balance ever moves — that would "
                "mean a round did not auto-cash, and repeating it would be a "
                "real loss."
            )
        if PASSWORD_ENABLED:
            sections.append(
                "🔑 Password change\n"
                "/cp — then send \"<user> <current_pw> [new_pw]\" as your next "
                "message (random policy-compliant new_pw if omitted, reported "
                "back in chat). The account needs a verified mobile number, "
                "or the site refuses the change."
            )
        settings_lines = ["⚙️ Settings (global)"]
        if SIGNUP_ENABLED:
            settings_lines.append("/setpassword <pw> | --random   ·   /password")
            settings_lines.append("(/setphone etc. are under 📝 Signups above — yours as master sets "
                                   "the shared/default pool; each admin can also set their own "
                                   "exclusive one)")
            settings_lines.append("/fast on|off — HTTP-fast signup mode (no browser, cricmatch only)")
            settings_lines.append("/freenumber on|off — free the signup phone number after each account")
            settings_lines.append("/freenum <user> <pass> — log into an account and free its phone number")
        settings_lines.append("/setproxy <proxy> · /proxy · /clearproxy · /testproxy [proxy]")
        if SIGNUP_ENABLED:
            settings_lines.append("/proxypool [p1 p2 ... | off] — backup proxies; when the site "
                                  "blocks one, the next signup switches by itself")
            settings_lines.append("/seturl <url> · /url · /clearurl · /btag [code]")
        sections.append("\n".join(settings_lines))
        sections.append("👥 Admins\n/addadmin <id> · /removeadmin <id> · /admins")
        await update.message.reply_text(
            "🤖 Master admin — commands\n"
            "━━━━━━━━━━━━━━\n"
            + "\n\n".join(sections)
        )
    elif is_admin(user_id):
        if SIGNUP_ENABLED:
            await update.message.reply_text(
                "🤖 Admin — commands\n"
                "━━━━━━━━━━━━━━\n"
                + signup_admin_help
            )
        elif PASSWORD_ENABLED:
            await update.message.reply_text(
                "🤖 This bot instance only runs the password-change command, "
                "which is master-only — there is nothing for admins here."
            )
        else:
            await update.message.reply_text(
                "🤖 This bot instance only runs casino/gameplay commands, "
                "which are master-only — there is nothing for admins here. "
                "Use the signup bot for /newacc."
            )
    else:
        await update.message.reply_text(
            "🔒 You are not authorized to use this bot.\n"
            f"Your Telegram user ID: {user_id}\n"
            "Share this with the master admin to request access."
        )


@require_role(is_master)
async def addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /addadmin <telegram_user_id>")
        return
    new_id = context.args[0]
    if new_id in admin_ids:
        await update.message.reply_text(f"{new_id} is already an admin.")
        return
    admin_ids.add(new_id)
    save_admin_ids()
    try:
        await context.bot.set_my_commands(ADMIN_COMMANDS,
                                          scope=BotCommandScopeChat(chat_id=int(new_id)))
    except Exception as e:
        logger.warning(f"Could not set command menu for new admin {new_id}: {e}")
    await update.message.reply_text(f"✅ Added admin: {new_id}")


@require_role(is_master)
async def removeadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /removeadmin <telegram_user_id>")
        return
    old_id = context.args[0]
    if old_id not in admin_ids:
        await update.message.reply_text(f"{old_id} is not an admin.")
        return
    admin_ids.discard(old_id)
    save_admin_ids()
    try:
        await context.bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=int(old_id)))
    except Exception as e:
        logger.warning(f"Could not clear command menu for removed admin {old_id}: {e}")
    await update.message.reply_text(f"✅ Removed admin: {old_id}")


@require_role(is_master)
async def list_admins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_ids:
        await update.message.reply_text("No admins yet. Use /addadmin <user_id> to add one.")
        return
    await update.message.reply_text("👥 Admins\n━━━━━━━━━━━━━━\n" + "\n".join(f"• {a}" for a in sorted(admin_ids)))


async def on_error(update, context):
    """Global error handler. Transient long-poll network hiccups (ReadError,
    Bad Gateway, timeouts) are expected and auto-retried by PTB -- log them as a
    single WARNING line instead of the full 'No error handlers are registered'
    traceback that was tripping the log monitor. Anything else is a real bug and
    gets logged with its traceback."""
    err = context.error
    if isinstance(err, (NetworkError, TimedOut)):
        logger.warning("Transient Telegram network error (auto-retried): %s", err)
        return
    logger.error("Unhandled exception in handler:", exc_info=err)


def main():
    if not BOT_TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env (see .env.example) before running this bot.")
    if not MASTER_ADMIN_IDS:
        raise SystemExit("Set MASTER_ADMIN_ID in .env (see .env.example) before running this bot.")
    # concurrent_updates: PTB defaults to processing one update at a time, which
    # meant a quick command like /stoprun sat queued -- unanswered -- for the
    # entire duration of an in-flight /run (a single handler invocation that
    # awaits the whole multi-round run). Reproduced live: two /stoprun sends
    # during round 2/4 of a real run both landed only after round 4 finished.
    # The actual Playwright work stays serialized per-slot via _pw_executors
    # regardless, so allowing concurrent update dispatch just lets control
    # commands (/stoprun, /done, /cancel) interrupt promptly.
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", start))
    if SIGNUP_ENABLED:
        app.add_handler(CommandHandler("newacc", newacc))
        app.add_handler(CommandHandler("cancel", cancel))
        app.add_handler(CommandHandler("done", done_cmd))
        app.add_handler(CommandHandler("stopall", stopall_cmd))
        app.add_handler(CommandHandler("resume", resume_cmd))
        app.add_handler(CommandHandler("stats", stats))
        app.add_handler(CommandHandler("userstats", userstats_cmd))
        app.add_handler(CommandHandler("setpassword", setpassword))
        app.add_handler(CommandHandler("password", show_password))
        app.add_handler(CommandHandler("setphone", setphone_cmd))
        app.add_handler(CommandHandler("addphone", addphone_cmd))
        app.add_handler(CommandHandler("delphone", delphone_cmd))
        app.add_handler(CommandHandler("phone", show_phone))
        app.add_handler(CommandHandler("fast", fast_cmd))
        app.add_handler(CommandHandler("freenumber", freenumber_cmd))
        app.add_handler(CommandHandler("freenum", freenum_cmd))
        app.add_handler(CommandHandler("list", list_accounts))
        app.add_handler(CommandHandler("photo", photo_cmd))
        app.add_handler(CommandHandler("export", export_cmd))
        app.add_handler(CommandHandler("seturl", seturl))
        app.add_handler(CommandHandler("url", show_url))
        app.add_handler(CommandHandler("clearurl", clearurl))
        app.add_handler(CommandHandler("btag", btag_cmd))
        app.add_handler(CommandHandler("proxypool", proxypool_cmd))
        app.add_handler(CommandHandler("proxycap", proxycap_cmd))
        app.add_handler(CommandHandler("staticmix", staticmix_cmd))
        # Phone/OTP replies only exist for signup sessions -- a gameplay-only
        # instance has no sessions, so plain text is just ignored there.
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    if GAMEPLAY_ENABLED:
        app.add_handler(CommandHandler("testbaccarat", testbaccarat))
    if HEDGE_ENABLED:
        app.add_handler(CommandHandler("pair", cpair))
        app.add_handler(CommandHandler("pairs", pairs_cmd))
        app.add_handler(CommandHandler("delpair", delpair))
        app.add_handler(CommandHandler("run", run_cmd))
        app.add_handler(CommandHandler("stoprun", stoprun))
        app.add_handler(CommandHandler("runs", runs_cmd))
        app.add_handler(CommandHandler("runlog", runlog_cmd))
    if MINES_ENABLED:
        app.add_handler(CommandHandler("addacc", mines_addacc))
        app.add_handler(CommandHandler("accs", mines_accs))
        app.add_handler(CommandHandler("delacc", mines_delacc))
        app.add_handler(CommandHandler("run", mines_run_cmd))
        app.add_handler(CommandHandler("stoprun", mines_stoprun))
        app.add_handler(CommandHandler("runs", mines_runs_cmd))
        app.add_handler(CommandHandler("runlog", mines_runlog_cmd))
    if PASSWORD_ENABLED:
        app.add_handler(CommandHandler("cp", cp_cmd))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_cp_message))
    app.add_handler(CommandHandler("setproxy", setproxy))
    app.add_handler(CommandHandler("proxy", show_proxy))
    app.add_handler(CommandHandler("clearproxy", clearproxy))
    app.add_handler(CommandHandler("testproxy", testproxy))
    app.add_handler(CommandHandler("addadmin", addadmin))
    app.add_handler(CommandHandler("removeadmin", removeadmin))
    app.add_handler(CommandHandler("admins", list_admins))
    app.add_error_handler(on_error)

    # Both modes still need the shared slot browsers: signups obviously, and
    # gameplay's /testbaccarat + /testproxy run on slot 0 (each /run launches
    # its own temporary browsers regardless).
    logger.info(f"Warming up {BOT_CONCURRENCY} browser slot(s)...")
    for slot in range(BOT_CONCURRENCY):
        _pw_executors[slot].submit(_blocking_ensure_browser, slot).result()

    logger.info(f"Bot starting... env={_env_file} mode={BOT_MODE} site={BOT_SITE_URL} "
                f"concurrency={BOT_CONCURRENCY} "
                f"admins_file={ADMINS_FILE} settings_file={SETTINGS_FILE} "
                f"admin_phones_file={ADMIN_PHONES_FILE} "
                f"pairs_file={PAIRS_FILE} pair_runs_file={PAIR_RUNS_FILE}")
    try:
        # bootstrap_retries=-1: keep retrying the startup get_me() on transient
        # network errors instead of aborting the whole process if Telegram is
        # momentarily unreachable at boot (a bad token still fails fast -- that's
        # an auth error, not a network error, so it isn't retried).
        app.run_polling(bootstrap_retries=-1)
    finally:
        for slot in range(BOT_CONCURRENCY):
            _pw_executors[slot].submit(_blocking_shutdown_browser, slot).result()
            _pw_executors[slot].shutdown(wait=False)
        # No persistent browser to close here -- each /run launches and closes
        # its own temporary Banker/Player browsers inside run_paired_hedge.
        _run_executor.shutdown(wait=False)


if __name__ == "__main__":
    main()
