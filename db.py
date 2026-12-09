"""SQLite storage for generated test accounts, so credentials can be retrieved
later for repeat testing (e.g. logging back in with an already-verified test
account) instead of only living in terminal scrollback."""
import csv
import datetime
import re
import sqlite3
from pathlib import Path

DB_PATH = Path("accounts.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    username TEXT NOT NULL,
    email TEXT NOT NULL,
    password TEXT NOT NULL,
    phone TEXT,
    status TEXT NOT NULL DEFAULT 'generated',
    notes TEXT,
    screenshot TEXT,
    proxy TEXT,
    url TEXT,
    referral_code TEXT
);
"""

# Columns added after the initial release; migrated in on every connect so
# older accounts.db files keep working.
_MIGRATED_COLUMNS = ("proxy TEXT", "url TEXT", "referral_code TEXT", "freed_phone TEXT",
                     # Who started the signup (Telegram user id + display name
                     # at the time) and which site profile it ran against --
                     # accounts.db is shared by every signup bot, so `site` is
                     # what lets one bot's per-user stats ignore the others'.
                     # NULL for CLI runs and for rows from before 2026-11-18.
                     "created_by_id INTEGER", "created_by_name TEXT", "site TEXT")


def get_connection(db_path=DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.execute(SCHEMA)
    for col_def in _MIGRATED_COLUMNS:
        try:
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {col_def}")
        except sqlite3.OperationalError:
            pass  # column already exists
    conn.commit()
    return conn


def insert_account(conn, acct):
    """Store a freshly generated account, return its row id."""
    cur = conn.execute(
        "INSERT INTO accounts (username, email, password, phone, proxy, url, referral_code, "
        "created_by_id, created_by_name, site) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (acct["username"], acct["email"], acct["password"], acct.get("phone", ""),
         acct.get("proxy"), acct.get("url"), acct.get("referral_code"),
         acct.get("created_by_id"), acct.get("created_by_name"), acct.get("site")),
    )
    conn.commit()
    return cur.lastrowid


def update_status(conn, row_id, status, notes=None, screenshot=None):
    conn.execute(
        "UPDATE accounts SET status = ?, notes = ?, screenshot = ? WHERE id = ?",
        (status, notes, screenshot, row_id),
    )
    conn.commit()


def update_freed_phone(conn, row_id, freed_phone):
    """Record the throwaway number an account got swapped onto post-signup
    (--free-number). `phone` keeps the original, OTP-verified signup number
    for the historical record; this is the number the account holds now."""
    conn.execute("UPDATE accounts SET freed_phone = ? WHERE id = ?", (freed_phone, row_id))
    conn.commit()


COLUMNS = ("id", "created_at", "username", "email", "password", "phone",
           "status", "proxy", "url", "referral_code", "screenshot", "notes", "freed_phone",
           "created_by_id", "created_by_name", "site")


# Day filters, shared by the CLI (--since/--until) and the bot (/export,
# /list) so the two cannot drift on what "today" or "7d" means. Everything
# here works in LOCAL days, because created_at is written in local time
# (see SCHEMA) and because the operator's day is what they are asking for.
#
# Accepted spellings, in the order they are tried:
#   today | yesterday
#   <N>d                 the last N days, today included (7d = today + 6 back)
#   YYYY-MM-DD           that one day
#   DD-MM-YYYY           the same, written the way it is written here
#   <from>..<to>         a range, either end in either of those two formats
# Returns (since, until) as 'YYYY-MM-DD' strings, or None if the word is not
# a day filter at all -- callers use None to mean "this was some other
# argument", never "no rows".
def parse_day_filter(word):
    """Turn one argument into an inclusive (since, until) day range, or None."""
    w = (word or "").strip().lower()
    if not w:
        return None
    today = datetime.date.today()
    if w == "today":
        return (today.isoformat(), today.isoformat())
    if w == "yesterday":
        d = today - datetime.timedelta(days=1)
        return (d.isoformat(), d.isoformat())
    m = re.fullmatch(r"(\d{1,4})d(?:ays?)?", w)
    if m:
        n = max(1, int(m.group(1)))
        return ((today - datetime.timedelta(days=n - 1)).isoformat(),
                today.isoformat())
    if ".." in w:
        a, _, b = w.partition("..")
        d1, d2 = _one_day(a), _one_day(b)
        if d1 and d2:
            return (min(d1, d2), max(d1, d2))
        return None
    d = _one_day(w)
    return (d, d) if d else None


def _one_day(word):
    """'YYYY-MM-DD' or 'DD-MM-YYYY' (also with / or .) -> 'YYYY-MM-DD'."""
    w = (word or "").strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(w, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def list_accounts(conn, limit=20, status=None, url=None,
                  since=None, until=None, referral_code=None, site=None):
    """`limit=None` returns every stored account (used for CSV export).

    Filters, all optional and all ANDed together:
      status         exact status word ('success', 'failed', ...).
      url            the exact site URL a signup ran against (the `url`
                     column, NULL for signups that used the default SITE_URL
                     rather than an explicit override) -- so this matches only
                     rows written with an explicit --url//seturl.
      since/until    'YYYY-MM-DD' day bounds, INCLUSIVE both ends, compared
                     against date(created_at). created_at is stored in LOCAL
                     time (see SCHEMA), so a day here is the operator's day,
                     not UTC's -- which is what "export today's signups" means
                     to the person asking.
      referral_code  the btag the signup was credited to. This is the
                     "which link" filter: the affiliate code is what identifies
                     a link, while `url` also carries the host and path, so two
                     spellings of the same link (http//https, trailing slash,
                     extra query params) share a referral_code but not a url.
      site           the profile key ('cricmatch', 'khelofun', ...).
                     accounts.db is shared by every bot, so this is what
                     limits an export to one site's rows."""
    cols = ", ".join(COLUMNS)
    query = f"SELECT {cols} FROM accounts"
    conditions = []
    params = []
    if status:
        conditions.append("status = ?")
        params.append(status)
    if url:
        conditions.append("url = ?")
        params.append(url)
    if since:
        conditions.append("date(created_at) >= date(?)")
        params.append(since)
    if until:
        conditions.append("date(created_at) <= date(?)")
        params.append(until)
    if referral_code:
        conditions.append("referral_code = ?")
        params.append(referral_code)
    if site:
        conditions.append("site = ?")
        params.append(site)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY id DESC"
    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)
    cur = conn.execute(query, params)
    return cur.fetchall()


def get_account(conn, row_id):
    cur = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM accounts WHERE id = ?", (row_id,))
    return cur.fetchone()


def export_csv(conn, path, limit=None, status=None, url=None, row_id=None,
               since=None, until=None, referral_code=None, site=None):
    """Write stored accounts to a CSV file at `path`. Returns the row count.
    If `row_id` is given, exports just that one account (ignores the other
    filters) -- used to hand back a single signup's details as a file rather
    than text. Every other filter is list_accounts()'s, unchanged."""
    rows = ([get_account(conn, row_id)] if row_id is not None
            else list_accounts(conn, limit=limit, status=status, url=url,
                               since=since, until=until,
                               referral_code=referral_code, site=site))
    rows = [r for r in rows if r is not None]
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return len(rows)


def print_accounts(conn, limit=20, status=None, url=None,
                   since=None, until=None, referral_code=None, site=None):
    rows = list_accounts(conn, limit=limit, status=status, url=url, since=since,
                         until=until, referral_code=referral_code, site=site)
    if not rows:
        print("No accounts stored yet.")
        return
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) for i, h in enumerate(COLUMNS)]
    widths = [min(w, 40) for w in widths]

    def fmt_row(vals):
        return " | ".join(str(v)[:w].ljust(w) for v, w in zip(vals, widths))

    print(fmt_row(COLUMNS))
    print("-+-".join("-" * w for w in widths))
    for r in rows:
        print(fmt_row(r))


def user_daily_stats(conn, days=7, site=None, user_id=None):
    """Signups per day per creator for the last `days` days (today included).
    Returns rows of (day, created_by_id, created_by_name, total, success),
    newest day first, busiest creator first within a day. `site` limits to
    one site profile key; `user_id` to one creator. Rows with no creator
    (CLI runs, pre-2026-11-18 rows) come back with created_by_id None."""
    query = (
        "SELECT date(created_at) AS day, created_by_id, "
        "MAX(created_by_name), COUNT(*), "
        "SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) "
        "FROM accounts WHERE date(created_at) >= date('now', 'localtime', ?)"
    )
    params = [f"-{max(int(days), 1) - 1} days"]
    if site:
        query += " AND site = ?"
        params.append(site)
    if user_id is not None:
        query += " AND created_by_id = ?"
        params.append(user_id)
    query += " GROUP BY day, created_by_id ORDER BY day DESC, COUNT(*) DESC"
    return conn.execute(query, params).fetchall()
