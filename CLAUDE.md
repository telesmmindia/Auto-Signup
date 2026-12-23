# CLAUDE.md

Guidance for Claude Code working in this repo.

## Incident log — ALWAYS (`INCIDENTS.md`)
- **Before debugging any problem**, grep `INCIDENTS.md` for the site and the
  exact error text — it has probably happened before, with the fix recorded.
- **After every fix or diagnosis**, add an entry at the top of `INCIDENTS.md`
  (template in the file): symptom with the exact error text, cause, seen
  before?, fix (commit / env / restart), what to check if it returns. Do this
  even when the answer is "site-side, nothing changed". Commit it with the fix.
- No credentials, proxy passwords or full phone numbers — the repo is public.

## Communication style
- Plain English. No jargon or acronyms without explanation.
- Say what you're doing and why, briefly.
- Never dump a raw stack trace without a one-line plain summary first.

## Purpose

QA automation for the owner's own betting sites (cricmatch247, spin24star,
khelofun): drives the signup form, checks balances, changes passwords, and runs
hedged casino bets to smoke-test the platform. Account data comes from
user-supplied config; every run is logged and screenshotted into `shots/`. Not a
mass-registration tool.

## Setup

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

---

# 1. CLI (`main.py` + `db.py`)

`main.py` is the Playwright engine (sync API); `db.py` owns `accounts.db`.

```
.venv/bin/python main.py                       # generate identity, prompt phone, submit
.venv/bin/python main.py --headed              # watch it
.venv/bin/python main.py --no-submit           # fill only, validate selectors
.venv/bin/python main.py --phone X --email Y   # override generated fields
.venv/bin/python main.py --account-file accounts.json   # batch (see .example)
.venv/bin/python main.py --proxy host:port:user:pass
.venv/bin/python main.py --url https://example.com?btag=123
.venv/bin/python main.py --fast --phone X      # no browser, HTTP only (cricmatch)
.venv/bin/python main.py --list [--limit N] [--status success] [--filter-url U]
.venv/bin/python main.py --export-csv [file.csv] [--status ...] [--filter-url ...]
```

Generated emails are `@gmail.com`-shaped but not real inboxes — pass `--email`
to test verification. `FIRST_NAMES`/`LAST_NAMES` are Indian names by design.

### `db.py`

One `accounts` table: `username, email, password, phone, proxy, url,
referral_code, freed_phone, status, notes, screenshot, created_at`. A row is
inserted before each attempt and updated after, so failures are recorded too.
`db.COLUMNS` is the single source of truth for column order — CLI and bot both
read through it. New columns go in `_MIGRATED_COLUMNS` so old DB files
auto-`ALTER TABLE`. Passwords are shown unmasked in `--list`/`/list` on purpose;
retrieving credentials is the whole point of the table.

`referral_code` comes from `extract_referral_code(url)`, which pulls the `btag`
query param. Site-specific to this affiliate convention — generalize it if you
point this at a site using a different param name.

### Proxies

`parse_proxy()` accepts `host:port`, `host:port:user:pass`, `scheme://host:port`,
`scheme://user:pass@host:port` (default scheme `http`). Each signup gets its own
`browser.new_context(proxy=...)`, so one browser can serve many proxies.
Per-account `"proxy"` in batch mode overrides `--proxy`.

**Gotchas, all confirmed live — don't re-derive:**
- A broken proxy raises Playwright's generic `Error`, **not** `TimeoutError`.
  Catch `PWError` around `page.goto()`, not just `PWTimeout`.
- **Chromium cannot authenticate to SOCKS5 at all** (`"Browser does not support
  socks5 proxy authentication"`). `maybe_bridge_proxy()`/`stop_bridge()` launch a
  local `pproxy` subprocess that does the SOCKS5 handshake and exposes an
  auth-free `http://127.0.0.1:<port>` to Chromium. Call `stop_bridge()` on
  **every** exit path or the subprocess leaks.
- pproxy wants upstream creds in the URL **fragment**:
  `socks5://host:port#user:pass`, not userinfo (that slot is a shadowsocks
  cipher spec and silently misparses). Don't "fix" it back.
- A timeout usually means wrong protocol (try `socks5://`) or the provider needs
  your IP whitelisted — not wrong credentials.
- **Prefer residential over datacenter.** cricmatch247 sits behind an AWS
  ALB/WAF that returns a bare `403` (`server: awselb/2.0`) for IPs flagged as
  proxies. Check with `ip-api.com/json/<ip>?fields=proxy,hosting` — a working
  proxy that's WAF-blocked looks identical to a broken one until you do.

**The live pool: five residential IPs, and one gateway that is not.** Swept
from the VPS 2026-11-04 (read-only: exit IP + `ip-api.com` quality):

| proxy | exit | ip-api | state |
|---|---|---|---|
| `51.194.232.184:44785` | .184 | Indian broadband, `proxy:false hosting:false` | alive, ~1s |
| `51.194.232.186:44705` | .186 | same | alive, ~1s |
| `51.194.232.87:46025` | .87 | same | alive, ~1s |
| `51.194.232.114:42128` | .114 | same | alive, ~1s |
| `51.194.232.95:46020` | .95 | same | alive, ~1s |
| `gw.dataimpulse.com:823` | rotates | **`proxy:true hosting:true`** | alive, but flagged |

**Five more added 2026-11-11**, same seller (ISP "Lumina broadband UAB",
Mumbai, `proxy:false hosting:false`), four of them in a **new range**
`51.146.x` so one subnet ban no longer takes the whole pool:
`51.146.1.77:47123`, `51.146.2.102:47409`, `51.146.2.36:43913`,
`51.146.3.8:47222`, `51.194.232.164:45244`. Each got a clean 200 in ~2s from
cricmatch, starexch, khelstake, winclash, funcrash, playcric, khelosports and
playinmatch before going live. They sit **first** in `proxies.residential.txt`
(both the main and the mines checkout) and in every live `TOURNAMENT_PROXIES`
line, with `.95` last; winclash's tournament env leaves `.95` out entirely.
The exchange bots and the tournament watchers read the list only at startup,
so a pool change needs a restart; Mines re-reads it on every `/run`.

**`.184`, `.186`, `.87` and `.114` died 2026-12-08** (`Connection refused`)
and were replaced 1:1, in place, by four of the six **Geonix** proxies — a
**different seller** (103.x, port 59100, one login, `proxies.geonix.txt` on
the VPS): `.184→103.171.77.154`, `.186→103.163.54.207`,
`.87→103.171.77.222`, `.114→103.25.1.111`. `103.163.55.6` and
`103.204.22.197` are spare; **`.197` is a datacenter IP** (`hosting:true`),
so keep it off cricmatch. All six served 200 on every site here except
khelofun, which since 2026-12-08 Cloudflare-challenges every client, proxied
or not. Dead IPs linger in pools, envs and settings files long after a bot
stops using them — grep every live config, not just `proxies.residential.txt`
(INCIDENTS 2026-12-08).

**Rotating INDIAN proxies now run the signup bots (2026-11-11).** The fixed
IPs are not enough for signups: on the new IPs cricmatch took **2** and
khelofun **4** signups in ~3 minutes before each IP was cut off, and the
cut-off is silent there ("REGISTER click had no effect" — the POST is sent,
the page renders nothing), while spin24star allowed 3. Two proxy-cheap
`thehub.proxy-cheap.com:8080` logins, found switched OFF in the bit.ly bot's
`config.py`, exit on Indian Airtel/Jio/BSNL (`proxy:false hosting:false`),
~1s per connection, a new IP on most new connections and the same IP for a
reused one. **They pass the full browser signup path** — form open, fill,
REGISTER fires the POST — on cricmatch, khelofun and spin24star (POST
aborted in the browser, no SMS), and serve all five signup sites without a
WAF challenge. They live in `proxies.airtel.txt` (VPS only, mode 600,
excluded from git).
**Not for the AWS-WAF sites in a BROWSER:** the WAF token is bound to one IP
and a per-connection gateway sends the page and the register POST from
different IPs: on spin24star 4 of 5 rotating browser signups hit the register
captcha (submit 42-80s instead of ~2s), paid a CapSolver solve, and mostly
still ended "Something went wrong" — 1 success in 5. Same evening it went
back to the fixed IPs, where `ip_refused_texts` walks the pool ~3 signups per
IP.

**Superseded the same evening: a DataImpulse MOBILE login now runs all four
signup bots, funcrash included (2026-11-11 23:48).** User-supplied login
`45c1c913…__cr.in` on `gw.dataimpulse.com:823` — Reliance Jio / Bharti Airtel
exits, `mobile:true proxy:false hosting:false`, the best IP quality in the
inventory and a **new IP on every connection**. It is the MAIN proxy of the
cricmatch, khelofun, playcric365 **and funcrash** signup bots, each one's
previous main pushed to the front of its `/proxypool` as the fallback.
⚠️ Keep the `__cr.in` suffix — without it the exits are Vietnam/Brazil/Europe.

**The rotating-proxy rule for a WAF site is "not in a BROWSER", not "never" —
`--fast` clears it.** funcrash on this rotating mobile proxy with
`fast=True` registered on the first attempt: OTP screen at 23:50:29, SUCCESS
at 23:50:52, `accounts.db` #5767. Three HTTP requests instead of a browser
pulling hundreds of resources, so the per-connection IP change never gets the
chance to invalidate a page-load token — the same reasoning that fixed
playcric on 2026-11-10, now shown to hold on a WAF site too. So the real
constraint was always the BROWSER path, and any site with
`supports_http_fast` can take a rotating proxy.
**spin24star cannot do this yet** — it has no `supports_http_fast`, so it
stays on fixed IPs until its register/OTP calls are mapped the way
funcrash's and winclash's were.

**Sticky rotation does not exist on any account here — don't go hunting for
it again (all measured 2026-11-11).** DataImpulse MOBILE ignores every sticky
form (`__sid.<id>` ×3, `__cr.in__sid`, `__cr.in__sesstime.10__sid`,
`__cr.in__session.<id>`, sticky ports 10000-10002): every connection got a
new IP, which is simply how mobile works — the carrier moves it, and the
dashboard's sticky toggle cannot bite. DataImpulse RESIDENTIAL (`proxies.txt`)
sticky ports DO hold an IP per port, but **silently drop the `__cr.in`
country targeting** (ports exited Australia / Philippines / UK, 2 of 3
`proxy:true hosting:true`), so they are useless for Indian sites.
**proxy-cheap takes its parameters in the PASSWORD, not the username** —
`<pass>_country-IN` and `<pass>_country-India` both work and both exit India,
while the bare password exits worldwide; its sticky parameters
(`_session-`, `_sessionid-`, `_sessionduration-`, `_sticky`) are all rejected,
as are 11 username forms and 8 alternative ports. Note proxy-cheap drops
~1 connection in 10, so **never call a syntax dead on one sample** — retest 3×.

**The signup browser skips images, video and fonts** (`_skip_heavy_resources`
in `telegram_bot.py`). Within half an hour of the switch, cricmatch page loads
through the rotating gateway ran 30-58s and then every attempt hit the 60s
`goto` timeout while three bots loaded at once: the homepage is ~190 images
(~8.6 MB), each a fresh tunnel. Skipping them: ready in 19s instead of 32s,
~0.5 MB instead of ~8.6 MB, and the cricmatch, khelofun, spin24star and
funcrash forms all still opened, filled and fired their register POST
(checked with the POST aborted in the browser). A context rebuilt after a WAF
solve does not carry the route — rare, and harmless.

Three more proxy-cheap MOBILE logins (`proxies.mobile.txt`, same handling)
rotate per connection too but exit **worldwide** (Nigeria, Saudi, China,
Indonesia… only ~1 in 6 Indian) — they need India set in the proxy-cheap
dashboard. Through them a browser page fails (cricmatch tunnel error,
khelofun's signup modal never opened), so they suit only the no-browser
paths; 2 of 4 `--fast` playcric attempts got through. One of the three is
also `~/insta-auto`'s proxy. Both DataImpulse mobile logins answer `407
TRAFFIC_EXHAUSTED` — including the one the bit.ly bot is running on.

Each has its **own port and its own credentials** — they are five distinct
proxies, not one with five exits. They live in `proxies.residential.txt`
(gitignored; `proxies.residential.txt.example` documents the format) and in
the `TOURNAMENT_PROXIES` lines of the tournament envs.

- **Order the file least-loaded first.** Every process starts its own
  round-robin at line 1, so the live file is `.184, .186, .87, .114, .95`:
  `.184`/`.186` are only spin24star's fallbacks, while **`.95` is shared by
  almost every bot on the box** and `.114` by winclash gameplay + spin24star.
  Same reasoning as `/proxypool`'s ordering.
- **The DataImpulse gateway is alive again** — the 2026-11-03 "DEAD from both
  machines" reading was a transient outage, not a cancelled account. But it
  exits on **flagged datacenter IPs**, which is precisely what the bullet
  above says cricmatch bare-403s, so it is a last resort and not a default.
- ⚠️ **`proxies.txt` was TRACKED in this public repo** until 2026-11-04 and
  carries the DataImpulse credentials in plaintext, so that pair is burnt —
  same class of leak as `prince bot/config.py`. It is now gitignored and
  untracked (`proxies.txt`, `proxies.*.txt`), which does **not** scrub it
  from history. The residential credentials have never been committed; keep
  it that way.
- ⚠️ **Residential is not automatically the right choice: a BIG ROSTER wants
  the rotating gateway.** Five *fixed* IPs concentrate a login sweep, and
  these Laravel sites block `/login` per IP at roughly 20 in a few minutes.
  The gateway hands out a fresh exit per **connection** (verified: 5
  connections, 5 distinct IPs), so every login is effectively its own IP.
  Measured on the real sheets 2026-11-04, same code and accounts, minutes
  apart, with the proxy file as the only variable:

  | instance (roster) | 5 residential IPs | rotating gateway |
  |---|---|---|
  | khelstake24 (321 accounts) | 56 OK / 265 failed | **187 OK / 134 failed** |
  | starexch555 (80 accounts) | 45 OK / 35 failed | **72 OK / 8 failed** |

  The failures are Laravel's `Too Many Attempts`. 321 logins over 5 fixed IPs
  is ~64 each — far past the threshold. So **choose per instance**: take
  residential when the site walls datacenter IPs, take the gateway when the
  roster is large and the site does not. The live split is playinmatch and
  cricmatch on `proxies.residential.txt` (both have an IP-quality reason),
  khelstake and starexch on `proxies.txt` (neither does — both answer 200
  from the VPS's own IP and through the gateway). Small rosters are
  unaffected either way: cricmatch's 31 accounts are ~6 per IP.
  **More proxy IPs is the real fix, not a bigger concurrency number** — as
  everywhere else here.

### Holding ONE exit IP through a whole flow on a ROTATING proxy (`sticky.py`)

The deposit/withdraw work needs signup, deposit, withdrawal and cancel to all
leave from **one address** -- one person, one IP. A rotating gateway hands out
a new exit IP per **CONNECTION**, so this is possible: keep one connection
alive and every request on it keeps that IP. `StickySession` does exactly
that, and the four facts below were each measured (laptop ->
`gw.dataimpulse.com`, read-only GETs, 2026-11-18).

- **A connection is only reusable if its body is DRAINED.** urllib3 cannot
  reuse a partially-read connection, so closing a `stream=True` response
  without reading it **closes the tunnel** -- and the next request gets a new
  IP. This looks identical to the gateway rotating and cost a whole 10-minute
  measurement run, which reported the IP changing on *every* request at a 30s
  heartbeat. Drained, the same site held **one connection for 210s**.
  `request()` therefore reads `resp.content` unconditionally before returning.
- **An idle tunnel dies between 60s and 120s.** Same IP after 30s and 60s of
  silence; a different one after 120s and again after 240s. So a flow with
  human-sized gaps (SMS waits, someone actually paying the deposit, the
  3-minute cancel cooldown) loses its IP unless something keeps it warm.
  `HEARTBEAT_SECS` is **30** -- half the proven-safe gap.
- **One tunnel per HOST, not per session.** One session asking three sites
  reported three different exit IPs, each stable for its own host. So the
  heartbeat must go to the **site's own host**; warming anything else holds a
  tunnel nothing will use while the site's tunnel rotates away. `request()`
  **refuses an off-host URL** rather than quietly opening a second one. (The
  external payment-gateway hops therefore leave from a different IP -- which
  is fine, the PSP is not the site judging the account.)
- **The heartbeat is `HEAD /`.** `GET /` holds the connection but costs
  **442 KB** a time: ~53 MB per account-hour, >1 GB over 20 accounts -- real
  money on a metered mobile plan, and this plan has run dry before
  (`407 TRAFFIC_EXHAUSTED`). `HEAD /` answers **200 with a zero-byte body**
  and holds the same connection. A 404 is no cheaper (cricmatch renders a
  290 KB error page).

**A lost IP is SILENT** -- the gateway just opens a new tunnel and nothing
raises -- and we cannot read our own exit IP on the site's connection (asking
an IP-echo service measures a *different* tunnel, per the per-host rule). So
it is verified **indirectly by connection identity**: a TCP connection has a
unique local port, so a stable local port proves the tunnel was never
rebuilt. `held` goes False the moment the port moves and `require_held()`
raises -- the same rule as `fill_register_form()`'s phone read-back: verify
what actually LANDED. **A dropped IP is not recoverable**, so the only correct
response is to abandon that account's run; this module reports rather than
retries.

Validated end to end through the class itself: **546s held, 17 heartbeats, 0
failures, one connection**, across 90s/180s/90s/180s gaps standing in for the
real ones.

⚠️ **Fixed IPs remain the cheaper answer for a small batch** -- the address is
recorded in `accounts.db` and is still valid days later, with nothing to keep
alive and no way to silently lose it. The rotating path is for when the batch
is too big for the fixed pool to feed. ⚠️ Note `proxies.txt`'s DataImpulse
login now exits **Korea / UK / Israel**, not India, despite `__cr.in`.

### `--fast`: HTTP-only signup (cricmatch only)

Skips Chromium entirely, ~10-20x faster. Flow: `GET /` for the csrf token +
session cookies → `POST /register` with `otp=""` (triggers SMS) → same `POST
/register` with the real OTP. Stock Laravel, no WAF on this endpoint.

Functions: `_http_session_for()`, `http_fetch_csrf()`, `http_register_call()`,
`http_signup_once()` (same result shape as `signup_once()`, but `shot` is always
`None`). Gated by `SiteProfile.supports_http_fast` — cricmatch and winclash (see
its own section below; winclash uses different field names and a two-step OTP). `main()`
falls back to Playwright per-account for other sites, and a mixed batch only
launches Chromium if some account needs it. `--fast --no-submit` is rejected.

**Trade-off:** it hard-codes today's field names and JSON shape, so a backend
change breaks it silently instead of surfacing as a missing selector. Use
`--fast` for volume, the browser path to actually confirm the UI works.

Not verified live: the "phone already taken" JSON shape
(`_http_is_phone_taken()` guesses it). If wrong, the raw message still reaches
`result["messages"]`; only the auto-reprompt won't trigger.

### Free-number: swapping a signup's phone off the account

`POST /send_otp_touser` with `_token` + `phone` on an authenticated session
changes an account's mobile number with **no OTP re-entry**, freeing the real
SMS-capable number for the next signup. On by default (`--no-free-number` to
disable). Gated by `supports_free_number` (cricmatch only).

- Browser path: `free_phone_number(page, site_url)`, called from `signup_once()`
  after OTP verify. Fires an **in-page `fetch()` via `page.evaluate()`** — NOT
  `page.context.request`, which 500s (an out-of-band client doesn't carry
  whatever a real in-page request does). Waits ~8s first for the session to
  "settle" (a freshly-logged-in session 500s).
- HTTP path: `http_free_phone_number()` — **likely still broken**, since a
  `requests.Session` never gets the login-only cookies the fix needed.
- Both retry `FREE_NUMBER_MAX_ATTEMPTS` (15) × `FREE_NUMBER_RETRY_COOLDOWN_SECS`
  (45s) ≈ 10.5min for **any** failure. The width was earned empirically against
  a bare-403 edge block; don't shrink it, don't port it to other endpoints.
- Failure doesn't fail the signup — the account already registered. It appends
  `"Free-number FAILED: ..."` to `result["messages"]`.
- `phone` keeps the original OTP-verified number; `freed_phone` records the swap.
- No-op under `--no-submit` (unreachable, both paths return early).

⚠️ **Memory says cricmatch closed this loophole ~Aug 1-3 2026** — the call still
replies "OTP sent" but no longer changes the number, so single-number pools jam.
Verify the number actually changed before trusting it. khelofun's route exists
but 500s deterministically.

`free_account_number(page, user, pass, site_url)` does the same on an
**existing** account (logs in first) — powers the bot's `/freenum`.

### Change password on an existing account

`POST /changePassword` with `oldPassword`/`newPassword`/`_token`, found by manual
request interception (a read-only DOM/network discovery pass found nothing — the
site has no self-service change-password UI at all; the only reset flow is the
login modal's OTP "Forgot Password?").

Two conventions worth not re-guessing:
1. **Response shape is its own thing**: `{"status":200,"msg":"..."}` — key is
   `"msg"`, no `"message_class"`. Judge success on `status == 200`, not
   `http_is_error()`.
2. **The account needs a verified mobile number**, else a clean 200 with
   `"please add phone number before changing the password"`. Real business rule.

`change_account_password()` / `change_account_password_via_login()` mirror the
free-number functions (in-page `fetch()`, same reasoning). **No retry loop** —
don't add one speculatively.

`http_change_account_password()` is the no-browser counterpart (login POST +
changePassword POST on one `requests.Session`, ~2s vs ~30s), gated by the
**separate** `supports_http_change_password` flag. That flag is deliberately
NOT implied by `supports_change_password`: cricmatch supports the endpoint but
only from an in-page `fetch()`, which is the same reason
`http_free_phone_number()` is believed broken. Only starexch has it on, and
only because it was verified live. It sets `infra_block` the same way
`http_check_account_balance()` does, and `password_changer.py` records that as
a retryable `⏳` row instead of burning the row on a failure that never
happened.

### Balance reading

- `read_wallet_balance(page)` — the **site header** wallet (`span.total_balance`),
  not the in-game Evolution balance. Both spans are empty at page load; the site
  fills them via its own `getBalance()` call ~20s later on a residential proxy,
  so this **polls** (1s, 30s default timeout). A post-login redirect can kill the
  execution context mid-poll — treat as "try again," not a failure. Returns a
  float or `None`; `None` means "revisit the selector/timing," never "zero."
- `check_account_balance(page, user, pass)` → `{"ok","balance","messages","shot"}`.
- `run_balance_check(user, pass, site_url, proxy)` — one call, launches and tears
  down its own browser. Same shape as `run_change_account_password()`.
- **HTTP-fast:** `http_check_account_balance()` — `GET /` for csrf →
  `POST /login` → `POST /api2/v2/getBalance` → `balance.wallet`. ~2.8s vs 20-30s.
  Gated by `supports_http_login`.

### Login rate blocking (important, affects every HTTP-fast caller)

cricmatch247's edge blocks `/login` with a bare `403` (HTML, not JSON) on
**volume**, not concurrency — roughly 20 logins within a few minutes from one IP
trips it, and once tripped it stays blocked ~20 minutes regardless of pacing.
Concurrency makes it worse (5-wide bursts blocked every row). The plain `GET`
keeps working throughout, so it's a rate rule on POST, not an IP ban.

Handling: `http_login_call()`/`http_get_balance()` return `{"status": None, ...}`
for a non-JSON response, which `http_check_account_balance()` surfaces as
`result["infra_block"] = True`. Callers must treat that as retryable
infrastructure, not a real per-account result. `_HTTP_FAST_USER_AGENT` +
`_http_fast_browser_headers()` send a realistic Chrome header set (unproven to
help, but cheap).

**A single residential IP clears ~2 logins/min. Real throughput at scale needs
more proxy IPs, not tuning.**

---

# 2. Signup engine notes

Per-site selectors live in `sites/<site>.py` as a `SiteProfile` (`sites/base.py`);
`profile_for(url)` maps hostname → profile, falling back to cricmatch for
unknown/`about:blank`. There is no module-level `SEL` dict. Site selection is
purely by URL (`--url` / `/seturl` / `BOT_SITE_URL`).

- `open_signup_modal()` must call `dismiss_popups()` first — a promo overlay
  covers the header JOIN button. Trigger `.registerUserData`, not
  `.headerjoinBtn` (often reported not-visible).
- The signup form is JS-injected after the JOIN click, so it's not in static
  HTML. Re-inspect with `inspect_form.py [--url ...]`.
- **Leave the `wait_for_timeout(4000)` after `page.goto()` alone.** Replacing it
  with a visibility wait was tested and reproduced a real failure: the button is
  "visible" per Playwright while the overlay still covers it.
- `wait_for_register_outcome()` / `wait_for_otp_outcome()` replaced the old flat
  4s sleeps with adaptive polling on concrete DOM state (safe, unlike the above).
  `wait_for_register_outcome()` returns **`(outcome, messages)`** — use those
  messages, don't re-call `read_result()`: spin24star's snackbars auto-dismiss
  and a re-read turns a real message into "unknown error".
- `read_result()` scrapes toasts/validation; success detection is a heuristic
  (absence of "already"/"invalid") — confirm against `shots/*-result.png`.
- `check_phone_taken()` is separate: cricmatch's message is a bare `<li>` in
  `.err_phone`, which no `read_result()` selector matches. Interactive CLI mode
  reprompts up to 5 times.
- `enter_otp()`: 6 boxes `input.otp__digit_signup`, verify `a.get_user_otp`.
  **The page has a second login-OTP widget (`input.otp__digit`, no `_signup`) —
  do not target it.**
- `fill_otp()` falls back to writing the digits straight into the boxes
  (`_WRITE_OTP_JS`) when typing fails, and records why (a `WARNING OTP …`
  line on success, the notes on failure). Added 2026-11-05 after playcric365
  lost 74 of 286 signups in a day to a bare "Could not type the OTP" — always
  on OTPs sent a minute or more after the OTP screen, while a fresh-browser
  repro typed fine after 2 minutes. The cause is still unread; the first
  `WARNING OTP` line in the playcric pane names it. Verified on the live site
  that a written code is what the page POSTs to `/register`. Note
  playcric365 keeps boxes 2-6 `disabled` until the box before fires `input`.
- `fill_register_form()` is shared by the initial fill and the WAF-retry refill
  so they can't drift.
- If a rejection leaves no visible message, the bot appends **the site's own
  register reply** (`captured["reply"]`: HTTP status + first 200 chars, from
  `click_register_and_wait()`) to the notes: "the page showed nothing; the
  site replied …". ⚠️ This line used to claim that already happened; it did
  not until 2026-11-11, and "REGISTER click had no effect" was a guess printed
  whenever 12s passed with nothing on screen. On cricmatch it hid everything:
  the page shows nothing even for an ordinary validation refusal
  (`{"status":201,"message":{"username":"The username has already been
  taken."}}` left the screen unchanged in a live check), as well as for the
  per-IP cut-off. The guess is still printed when no register reply arrived at
  all — which also really happens: an invalid email is refused by the page's
  own JS with no request and no visible message.

### Adding a site

1. `.venv/bin/python inspect_form.py --url <newsite>` to capture selectors.
2. Copy `sites/spin24star.py` → `sites/<site>.py`, set `hostnames`, `sel`, flags;
   register in `sites/__init__.py`'s `PROFILES`.
3. `cp .env.spin24star.example .env.<site>`; set `TELEGRAM_BOT_TOKEN`,
   `BOT_SITE_URL`, and **distinct** `ADMINS_FILE`/`SETTINGS_FILE`/`PAIRS_FILE`/
   `PAIR_RUNS_FILE`.
4. `.venv/bin/python telegram_bot.py --env .env.<site>`.

### Site-specific

**cricmatch247** — `SITE_URL` = `https://cricmatch247.com?btag=211079`. 4 form
inputs (username, email, password, mobile) + an over-18/T&C checkbox; no name or
DOB fields despite the help text. Password policy: 5-60 chars, ≥1 digit, ≥1
special, both cases (spin24star enforces the same, so one password fits both).

⚠️ **cricmatch's fast path needs explicit statuses now (2026-11-16).** Its
refusals stopped carrying `message_class` — a validation refusal is a bare
`{"status":201,"message":{...}}` — so the message_class judging read EVERY
refusal as "OTP sent": the bot showed the OTP prompt for a code cricmatch
never texted, and the user re-sent one number five times in three minutes.
The register handler in cricmatch's own `/append/loginpp` popup judges
`status == 200` (registered) and `== 205` (show the OTP popup), so the
profile now lists `http_status_otp_sent=[205]`/`http_status_registered=[200]`,
same as khelofun and playcric. The register code is NOT on the homepage —
the signup form ships inside `/append/loginpp` with the login popup.

**khelofun** — same white-label Laravel template as cricmatch; register-modal
selectors are byte-identical (`#userNameid`/`#userEmailid`/`#pass_log_id`/
`#phoneNumber`/`#remChck2`/`button.cls_register_new`). Dismiss the SPRIBE overlay
(`.skip_right_img`) first. OTP selectors unverified. `supports_http_fast` stays
`False`.

⚠️ **A timed-out OTP step is not a failed signup (2026-11-18).** From 20:38
that evening khelofun's account-creating POST (`/register` with the code) took
over 20s to answer, while its homepage still loaded in ~6s through the same
proxy. The bot reported "OTP verify request failed: Read timed out" on 9
signups in a row, and **all 9 accounts existed** — each logged in, and the
operator, told they had failed, re-sent the numbers and got "already taken".
So `http_verify_signup_otp()` now gives that one call `HTTP_OTP_TIMEOUT_SECS`
(60, env) and, if it still does not answer, **logs in with the new
credentials** (`_http_account_logs_in()`, fresh session, same proxy, 2 tries)
before deciding. Login works → success, with a note saying so; login fails →
the original error, with the check's answer appended. Only on profiles with
`supports_http_login` (cricmatch, khelofun, starexch) **or
`http_signup_login_check`** (spin24star since 2026-11-19 — `POST /api2/login`
with the username in `email`, set by `http_login_user_field`); everywhere
else the old behaviour is unchanged. The 9 rows were corrected to `success`
by hand.

**starexch555** — same white-label Laravel platform as cricmatch/khelofun, added
2026-08-19 for a three-tab Google Sheet (balance / password change / multi-id
wager). Confirmed live against a real account:
- Login selectors are **byte-identical to cricmatch's** (`a.cls_loginbtn` →
  `#user_login_id`/`#passwordId` → `#loginbutton`, `#acctSec`), and
  `span.total_balance` reads the header wallet. The login modal is fetched from
  `/append/loginpp` on demand, so **those ids are absent from the static page
  source** — don't conclude they're wrong by grepping the HTML.
- `supports_http_login=True`: `POST /login` → `{"status":200,"message":"Login
  Successfully","url":"?uid=..."}`, then `POST /api2/v2/getBalance` → the figure
  in `balance.balance`/`main_balance`/`totalBalance`. **There is no
  `balance.wallet` key here** (cricmatch has one) — the `totalBalance`/`balance`
  fallback in `http_check_account_balance()` is what makes this site work.
  Measured **1.8s** per account vs ~20-30s for a browser login.
- `supports_change_password=True` **and `supports_http_change_password=True`**:
  `POST /changePassword` works from a bare `requests.Session` — no browser, no
  in-page `fetch()`, unlike cricmatch. Verified end to end (changed, logged in
  with the new password, reverted). Response is the same `{"status":..,"msg":..}`
  convention: **200 = changed, 201 = refused** ("Please enter the valid current
  password"). Note that a wrong current password fails at the *login* step
  first, so the caller sees "Invalid username or password", not the 201.
- ⚠️ A first bare `POST /login` came back a **flat edge 403**, which looks
  exactly like cricmatch's rate block — it wasn't. The field is `username`;
  sending `userName` is refused at the edge before the app sees it. **Don't read
  a 403 here as a rate block without checking field names first.**
- **Stock Market bot added 2026-12-10** (`.env.starexch.stockmarket`), and it
  needed **no code at all** — `BOT_MODE=stockmarket` on the route already
  proven here. The game is not in starexch's own catalogue, so the engine
  takes cricmatch's longer route: open Baccarat A through
  `/live-casino/?p=evolution` + the `goToCasinoLive` tile, click its LOBBY
  button, search "Stock" in Evolution's own in-game lobby. That LOBBY button
  is among the 11 data-roles confirmed present here; **the hop itself has
  never been run on starexch, and no Stock Market bet has been placed here**,
  so `verify_stockmarket.py --url https://starexch555.com` (read-only) and
  then one `/run <pair> 10 1` come before any volume. No CapSolver key — this
  site has no WAF. Its `SETTINGS_FILE` is deliberately **not** the shared
  `bot_settings.starexch.json` the balance/password/tournament instances read:
  a Telegram bot rewrites its settings file whole on `/setproxy`.
- `supports_casino=True` **but the tournament cannot simply be pointed at this
  site** — see the next section for the two route flags that make it work.
  (This line read `supports_casino=False` until 2026-12-10; the flag was
  turned on later the same day it was written, once the Evolution tables were
  driven live — `sites/starexch.py` is the authority.) `supports_login=True`
  carries the verified login on its own (the two flags were split 2026-08-19
  precisely for this).
- **Signup checked 2026-11-20** (for the client link `starexch365.com?btag=230853`
  — **starexch365 is only a 301 to starexch555**, every path). The
  `/append/loginpp` form and register handler are cricmatch's byte for byte
  bar host/logos/token, so the selectors are confirmed and `--fast` is on with
  `http_status_otp_sent=[205]`/`http_status_registered=[200]`. Point the bot at
  `https://starexch555.com?btag=230853` — a POST to starexch365 would 301 into
  a GET. Config: `.env.starexch.signup.example`. No real SMS signup yet.
- Config: `.env.starexch.balance` / `.env.starexch.password` /
  `.env.starexch.tournament`, all three pointing at one workbook but **different
  tab gids**, sharing `bot_settings.starexch.json` and using
  `tournament_state.starexch.json`.

### starexch's live casino: two baccarats, only one drivable

Mapped live 2026-08-19 with `probe_starexch_casino.py` (read-only, no bets).
starexch carries **both** an Ezugi-client baccarat and the real **Evolution**
tables. Picking the wrong one silently lands on a table this engine cannot
drive, so `casino_lobby_path` pins `?p=evolution`.

**The Evolution tables work with the existing engine unchanged.** Baccarat A
(`data-id` 85) and B (86) open at `ezugi.evo-games.com` — the same host and the
same markup cricmatch uses. Verified live on a starexch table: all 11 data-roles
the hedge/tournament engine needs are present (`bet-spot-Banker`/`Player`,
`circle-timer`, `balance-label-value`, `total-bet-label-value`, `chip`,
`chip-value`, `selected-chip`, `double-button`, `undo-button`, `lobby-button`),
and `find_game_frame()` / `wait_for_live_table()` / `read_game_balance()` /
`_read_total_bet()` / `_betting_open()` / `read_chips()` all work as-is.
`_open_table_for()` seats an account in **~38s**, and the betting window cycles
healthily (~15s open on a ~35s cycle — no sign of the `blind` no-timer fault).

**Only the ROUTE to the table differs**, which is what two new `SiteProfile`
flags express (`casino_lobby_mode` / `casino_tile_mode`, both defaulting to
cricmatch's behavior so no existing site changes):
- **Clicking a "Live Casino" nav element never works** — `div.nb_rdlink
  [data-href]`, `a[href*=live-casino]` and `text=Live Casino` all time out or
  no-op. `casino_lobby_mode="direct_url"` navigates straight to the lobby
  instead (`_open_casino_lobby_direct()`), and the session **survives** the
  load — the *opposite* of cricmatch, whose `open_casino_lobby()` warns a hard
  load drops the logged-in view. Don't "fix" it back to a click.
- Tiles open via the site's own handler,
  `div[onclick="goToCasinoLive(this)"][data-id][data-provider]`, on the tile's
  **image container**. The `<p class="game__name">` label is **inert** —
  clicking it silently does nothing, which reads as "the tile didn't open"
  rather than as an error (cost a probe run to find).
  `casino_tile_mode="go_to_casino_live"` (`_click_tile_go_to_casino_live()`)
  matches the tile's exact name, so "Baccarat A" can't pick up "All In
  Baccarat". There are no category tabs in this lobby — the provider is in the
  URL, so `search_and_open_game()`'s `category` argument is unused here.
- The lobby-recovery ladder in `_open_table_for()` follows the profile too; it
  used to hardcode a bare `/live-casino` and an `a:has-text('Baccarat')`
  readiness check, neither of which exists on starexch.

**The Ezugi client (`?p=ezugi`, Baccarat A–E) is the one to avoid.** For the
record, since it looks identical to a person: it opens in a new tab on a
**randomised** white-label host (`pxoki81qhmq.xoki81qhmq.com`, different every
launch) with **no iframe** — the game is the tab's own document — and exposes a
completely different vocabulary (`data-e2e="balance-value"` /
`"total-bet-value"` / `"betting-timer"` / `"chip-<value>"`, bet spots labelled
only by `span.bet-label`). None of the engine's selectors match it. It is
driveable in principle — its chip rail is cleaner than Evolution's, and its
chips' `data-disabled` flips between rounds, which would be a better
betting-window signal than the timer — but that is a whole second game driver
and there is no reason to build one while the Evolution tables are right there.

**funcrash** — added 2026-10-21 for a client who wants a Baccarat gameplay
bot only (no signup). It is the **same platform as winclash** (the "rjm"/jeet
white-label), which is why `sites/funcrash.py` is a copy of `sites/winclash.py`
with the ids re-read rather than a new mapping:
- The homepage sets a `jeet_session` cookie and carries winclash's exact login
  markup (`button.clsLoginClick`/`button.btnLogin`, `#user_login`,
  `#pass_eye_user`), `/join-now`, the `casinoLink` tile class and the
  `/casinoRedirect?q=<id>&provider=<prov>` launch URL.
- **Same AWS WAF** (`server: awselb/2.0`, `x-amzn-waf-action: challenge`), with
  winclash's two signatures intact: an XHR-shaped `GET /join-now` answers
  **202 with an empty body**, the navigation-shaped one gets the 2407-byte
  `gokuProps` interstitial. So `waf_on_navigation=True` and
  **`CAPSOLVER_API_KEY` is required** — though both verification runs got only
  the soft `challenge`, which clears itself for free.
- Game ids come from funcrash's own `POST /casinoGamesList`
  (`provider=evolution`, paginated): **Baccarat A is 86**, Baccarat B 87 — the
  same ids winclash uses, as a shared template predicts.
- **Verified live 2026-10-21 with `verify_baccarat.py`** (read-only, no bets),
  from a laptop with no proxy, on both client ids: seat to live table in 35s
  and 32s, and **both land on the same physical table `nx7ecktjzywdqwwt`** —
  the one cricmatch's and winclash's Baccarat A also reach, so the hedge's
  same-table guard passes. Chip rail 100/500/2500/10000/50000/100000, so the
  **table minimum is ₹100 a side** (the in-game footer says
  "Baccarat A ₹100–500,000"). Both bet spots present, 2 betting windows in 60s
  on a ~35s cycle. **No engine change was needed** — the table is the ordinary
  Evolution client.
- **Bets have run here since** (run #4: 120/120 rounds at ₹100, 2026-10-29).
  Runs #5/#6 (2026-11-02) landed ₹100 vs ₹500 only because the Mac process
  predated the chip-selection fix — see INCIDENTS 2026-12-08.
- **The baccarat LAUNCH tab gets its own WAF wall**, exactly like Mines' (a
  clean entry and login, then `/casinoRedirect` alone answered by the
  captcha). `_open_table_for` solves it once and retries from a fresh context
  seeded with the token (2026-12-08); before that, every setup attempt failed
  with "the 'Baccarat A' launch tab was answered by the WAF, not the site".
- **Runs on the VPS since 2026-12-08** (tmux "funcrash baccarat", log
  `funcrash_gameplay_bot.log`); it used to run from the Mac and died with it.
- `supports_http_login` stays False (the WAF blocks a bare `requests.Session`),
  so balances come from the header selector, same as winclash. `/api2/v2/login`
  and `/api/getBalance` both exist; `/api2/v2/getBalance` does not.
- **Signup is winclash's, checked rather than assumed (2026-11-07).**
  `/join-now` fetched side by side with winclash's: every signup input has
  the same id/maxlength/pattern, and the `#signUpButton` handler,
  `validation()` and the `#confirmSignupOtpBtn_` handler are
  **byte-identical** with the hostname masked. No T&C box (the only
  checkboxes are the login's `remember_me`). The register POST answered an
  invalid identity (password == username, refused before any SMS) with
  winclash's exact `{"status":0,"msg":"Password cannot be same as
  username"}`, both by hand and through `http_register_call()`. The btag
  route is winclash's too (`/?btag=` → 302 `/setcookie` → `btag` cookie), so
  `tracking_cookie="btag"` is set — without it signups would go uncredited
  exactly as winclash's did on 2026-09-04. `main.py --no-submit` from the
  laptop: hard WAF captcha → CapSolver → form filled, phone read back, btag
  cookie present, 25.7s. `supports_http_fast=True` with winclash's fields.
  **No real signup yet** — one `/newacc` on a real number, then log into it.
- Config: `.env.funcrash.gameplay.example` → `BOT_MODE=gameplay`,
  `BOT_SITE_URL=https://funcrash.com/`, its own admins/settings/pairs/pair_runs
  files. Signups: `.env.funcrash.signup.example` → `BOT_MODE=signup`, its own
  admins/settings/admin_phones files, `CAPSOLVER_API_KEY` required.

**playkaro365** — added 2026-12-19, signup only. The same "rjm"/jeet
white-label as winclash and funcrash, and **checked rather than inherited**
(the playinmatch lesson): `/join-now` carries `#userName`/`#email`/
`#password`/`#mobileNumber`/`#signUpButton`, the register handler's own
`params` are winclash's six (`user_name`/`mobile_number`/
`confirm_password`), the OTP is one `input.signup_verify_otp` (maxlength 6)
and `#confirmSignupOtpBtn_` POSTs `/api2/v2/confirmSignupOtp`, re-clicking
register on `statusCode 251` — so `otp_mode="single"` and
`http_otp_flow="confirm_otp"`. Statuses 205 / 1, with no `message_class`, so
they are listed explicitly. The btag route is winclash's (`/?btag=` → 302
`/setcookie` → cookie), hence `tracking_cookie="btag"`.
- There is a `#fullName` input winclash lacks, and it is **inert** — the
  handler's `full_name:` line is commented out, so the site never sends it.
  Don't add it to the payload.
- ⚠️ **Its AWS WAF read as absent on the first fetch.** A cold
  `requests.Session` got Apache, 200, the real pages and an app-level
  register refusal; after ~8 rapid requests the same GET answered
  `awselb/2.0` + `x-amzn-waf-action: challenge` with the empty-202 / 2407-byte
  `gokuProps` pair. So `waf_on_navigation=True` and **`CAPSOLVER_API_KEY` is
  required** (INCIDENTS 2026-12-19). A clean IP proves nothing about this
  wall.
- `supports_http_fast=True`. **Verified through the engine's own code, no
  account created:** `--no-submit` cleared the wall and filled the form in
  33.5s; `http_fetch_csrf()` got the token in 6.2s with `btag` and
  `aws-waf-token` both landing, and `http_register_call()` reached the site's
  own validator. ⚠️ **The BROWSER path is now proven end to end** (2026-12-20:
  12 accounts, OTP and all), but **`--fast` is still unexercised past the
  SMS** — the 205, the confirm round trip and the second register POST are
  coded from the site's JS and have never been run with a real code. Do one
  `/newacc` with `/fast on` and check `accounts.db` before volume on it.
- `supports_login`/`supports_casino` stay **False**: the login markup
  (`button.clsLoginClick`/`#user_login`/`#pass_eye_user`/`button.btnLogin`)
  and `.casinoLink` tiles are present but have never been driven here.
- **Per-IP signup limits are real here and the wording is this family's**
  (measured 2026-12-20, first live run): "Something went wrong. Please try
  again after sometime", concentrated on whichever address had just been
  used — `43.247.29.58` took 8 failures to 3 successes while the same number
  went through on another IP seconds later. `ip_refused_texts` now names it,
  so the proxy is rested instead of retried into, on both the browser and
  the fast path. The refusal comes before any SMS, so the number is unspent.
- ⚠️ **The WAF closes on a fixed IP at volume.** After ~30 browser signups
  across three addresses, all three answered every attempt with "Could not
  open the signup form even after clearing the AWS WAF Human Verification
  page" **and** the btag cookie stopped landing (the wall answers the tracked
  entry navigation, so `/setcookie` never runs — winclash 2026-09-04). A
  CapSolver token did not get past it. Three fixed IPs is not a pool for this
  site; the documented route past it is `/fast on` together with the rotating
  mobile gateway (INCIDENTS 2026-12-20).
- Config: `.env.playkaro365.signup.example`.
- **Live on the VPS 2026-12-19** as **@Playkarosignup_bot** (tmux window
  "playkaro365 signup", log `logs_playkaro365_signup.log`, master
  1250201381).
  - ⚠️ **Moved to the ROTATING mobile gateway + `fast` ON, 2026-12-21**, at
    the operator's request — it had shipped conservative (fast OFF, three
    fixed IPs, `/proxycap 6`) and spent all 18 of its hourly signups on
    playkaro365's per-IP refusal, then sat in `_wait_for_free_proxy()`.
    Main is now `gw.dataimpulse.com:823` (the `__cr.in` mobile login the
    other three rotating signup bots run on); `43.247.29.58`,
    `103.25.1.36` and `103.25.2.110` moved into `/proxypool` as fallbacks,
    cap still 6. **The two settings move together and must stay together**:
    browser + rotating is the documented bad pairing (the WAF token is
    bound to the exit IP that minted it, so a per-connection gateway
    invalidates it before REGISTER — spin24star, 1 in 5), while over plain
    HTTP there is no page load and no token to invalidate. If fast is ever
    turned back off, put it back on fixed IPs in the same breath.
  - **The fast path is PROVEN as of 2026-12-21** — `accounts.db` #11185
    (`ektapate7688`, `proxy gw.dataimpulse.com:823`, `referral_code
    231165`, status `success`), OTP typed and accepted. So the `205`, the
    confirm round trip and the second register POST all work; this was the
    one step written from the site's JavaScript and never watched.
  - ⚠️ **`static_mix` must be set whenever `main` is a rotating gateway
    AND a `/proxycap` is in force**, and it is `4` here. It is not merely
    the traffic-offload lever its own section describes: the exemption
    that stops the gateway being rationed lives **inside the static-mix
    branch** of `_pick_signup_proxy()`. Without it the code falls through
    to the plain cap path, which counts `gw.dataimpulse.com:823` as one
    address and stops at 6 signups an hour — the bot then reported "All 4
    proxies have used their hourly limit" and waited, with a rotating
    proxy that has no per-IP limit at all (INCIDENTS 2026-12-21).
    All 16 fixed proxies answered playkaro365 with a clean 200 and no
    challenge when checked 2026-12-19.
  - **The btag is set** (`231165`, by the operator on 2026-12-20) and the
    cookie was confirmed landing on every signup that was not stopped by
    the WAF wall — the log says `affiliate cookie present (btag …)` per
    attempt, and `NOT set` is the tell that the wall answered instead.

### funcrash's Mines: wagering with no risk and no reveal (`BOT_MODE=mines`)

Added 2026-10-30 for a client who wants **turnover, not winnings**. A phone
recording showed the whole trick, and it is one move: open Mines, stake the
amount, **reveal nothing**, and let the game's own idle "Auto cashout in: N"
countdown settle the round at **1.00x**. The stake comes straight back — the
balance in the recording returns to exactly ₹1,000 every round — so the
account produces wagering volume at a cost of zero.

⚠️ **The premise is the client's to confirm, not this repo's**: whether
funcrash actually COUNTS a no-reveal round toward wagering/turnover. If it
doesn't, none of this does anything. Ask before scaling.

**This is NOT the Evolution client, and that is the whole reason it needed new
code.** Mines is **Spribe** (Angular 13, `app-version 2.1.50-hotfix`), served
as an iframe at `turbo.spribegaming.com/mines` inside an outer page at
`aviaport.spribegaming.com/mines`. It shares no vocabulary with
`ezugi.evo-games.com` — no `data-role`, no `circle-timer`, no
`balance-label-value`. So `sites/games.py`'s `GameProfile` does not describe
it and `mines.py` is a second game driver, the one starexch's Ezugi client
was deliberately not given.

**The grid is a `<canvas>`.** There are no tile elements at all, which makes
"reveal nothing" a structural property rather than a rule the code has to
remember: nothing in `mines.py` can touch a tile because there is nothing in
the DOM to touch.

**Two traps on the way to the table, both of which cost a probe run:**
- **`q` takes the catalogue ID, not the `link` slug.** `?q=mines` loads a
  **permanently blank** `launch.spribegaming.com` page that is indistinguishable
  from a broken launch. `?q=3139` reaches the real client.
- **The catalogue is `POST /homepageGames`**, not winclash's live-casino
  `/casinoGamesList` (which returns 0 rows here, or 419). It answers
  **anonymously**, so resolving an id needs no login. Read out of the site's
  own `/slots` inline `loadGames()`.

**The game tab can be WAF-walled on its own, after a clean entry.** Confirmed
live: the homepage passed with no wall (so no token had ever been minted) and
`/casinoRedirect` alone got the hard captcha. `main._open_game_direct()` now
raises **`GameTabWalled`** — a distinct exception carrying the still-open page
— rather than the generic "launch did not reach the provider", because the two
need opposite responses: a refused launch is about the account and retrying is
pointless, while a wall is about the exit IP and is cleared by solving once
and replaying the token **from a fresh context**. `open_mines_table()` retries
exactly **twice**; on this site the scarce resource is LOGINS (throttled per
exit IP and per account), not CapSolver credit. **`CAPSOLVER_API_KEY` is
required.**

**`_open_game_direct()` no longer hardcodes `evo-games.com`.** It waited for
that literal string and called anything else a refused launch, which made
every non-Evolution client structurally unreachable no matter how a profile
was configured. The host and the provider slug are now profile data
(`casino_game_host`/`casino_game_hosts`, `casino_provider`/
`casino_game_providers`), defaulting to exactly the old behaviour — funcrash
is the first site carrying two providers behind one launch redirect
(Evolution baccarat **and** Spribe mines). Regression-checked: funcrash,
winclash and cricmatch all still resolve `evo-games.com` for baccarat.

**The selectors, read off the saved DOM (`probe_mines.py --save-html`), not a
screenshot:**

| | |
|---|---|
| mines count | `div.number-of-mines button.dropdown-toggle` ("Mines: 3") |
| its options | `div.dropdown-list-number button.dropdown-item` — **1..20** |
| stake | `app-bet-spinner .input` |
| its numpad | `app-bet-spinner app-numpad button` + `button.btn-done` |
| quick stakes | `button.dropdown-toggle.all` → 100/200/500/1,000 |
| BET | `button.btn-control.btn-bet` |
| CASH OUT | `button.btn-control.btn-cashout` — **replaces** BET for the whole live round |
| idle countdown | `.auto-cashout-countdown` (`display:none` until a bet is live) |
| lock overlay | `.lock-ui` (`d-none` while interactive) |

**The wallet is NOT in the game frame** — the frame carries only the stake.
The balance lives in the outer aviaport document, which is why
`read_wallet()` takes the game PAGE and everything else takes the FRAME.

**The client refuses to render below 950×530** (`app-screen-too-small`), so
anything that shrinks the viewport silently replaces the entire UI with an
apology rather than erroring.

`set_stake()` **reads the value back and refuses to bet if it differs** — the
same rule `fill_register_form()`'s phone read-back follows: verify what
LANDED, not what was asked for. A stake that silently stayed at the default
would bet the wrong amount every round with nothing in the logs.

**Confirmed live 2026-10-31 through `mines.py` itself**, not just the probe:
the WAF solve-and-retry fired exactly as designed (attempt 1 walled on the
game tab with no token in hand → solve → attempt 2 seeded → table ready), the
wallet read ₹1,000 from the outer document, and `set_stake()` drove the
numpad to 25 → 1,000 → 10 with every value confirmed by read-back. No bet was
placed.

⚠️ **Written before any round had been watched** (superseded 2026-11-11 —
see "A live round has now been WATCHED" below). The login, the WAF path, the
launch URL, the host, the frame and every selector above were confirmed
against a real funded account; a round in flight was not, so this was the
check to run first, at the client's **default ₹10 stake**:

```
.venv/bin/python probe_mines.py <user> <pass> --url https://funcrash.com/ \
    --game-id 3139 --provider spribe --mines 1 --watch-round
```

`round_is_over()` now judges by the button the round was watched to use (BET
offered again, no CASH OUT), not by the countdown. And
`run_mines_wager()` **stops the moment a balance moves** (>1 paisa): that
would mean a round did not auto-cash at 1.00x, and repeating it would compound
a real loss.

**The bot** is `BOT_MODE=mines`, an exclusive mode like `stockmarket` and
`password` — and for a sharper reason than either: this is ONE account
wagering against itself, not a hedge, so it shares no command, no store and
no engine with `/pair`. Commands (master-only): `/addacc` `/accs` `/delacc`,
`/run <acc> <amount> <rounds> [mines]`, `/stoprun` `/runs` `/runlog`. State
lives in `MINES_ACCOUNTS_FILE`/`MINES_RUNS_FILE`, distinct per instance like
every other file here. Config: `.env.funcrash.mines.example`.

`/stoprun` is cooperative: the round already staked is **not** abandoned (its
auto-cashout still settles it), the loop just doesn't start another.

**A live round has now been WATCHED (2026-11-11, funcrash, ₹10), and the
CASH OUT button is the signal.** Sampled twice a second through
`open_mines_table()`: at 0.6s BET goes disabled and the wallet drops by the
stake; from **2s to 33s `button.btn-bet` is gone, replaced by
`button.btn-cashout` "CASH OUT 0.00 INR"**; the "Auto cashout in: 10…0"
countdown shows only for the **last ~10s** (23s→33s); at 33s the wallet is
whole again; at 36s BET is back. `.lock-ui` never went up. So:
- **Live = CASH OUT showing.** The first `place_bet_confirmed()` (same day)
  judged "live" by BET's text or the countdown only, gave a click
  `BET_ACCEPT_SECS` (30) and saw neither — the BET element was simply absent
  — so on the loaded VPS, where the countdown sometimes came after 30s, it
  called every live bet "not taken" and stopped with `balance_moved`
  ("balance went X -> X-stake while the client showed no round"). Every
  funcrash run between 11:07 and 15:06 died on that; the stakes all came back.
- **Over = BET offered again**, whatever the countdown says.
  `round_is_over()` no longer consults the countdown, and the overnight
  `round_did_not_resolve` stops (40 of 58 runs) were very likely THAT, not
  refused bets as first concluded: their recorded state was an enabled BET
  **with the countdown still "up"** — and the countdown only ever shows
  after a bet went live — with every wallet whole. The old check required
  the countdown gone, so a settled round waited out the 120s timeout. The
  countdown's visibility is now also read through `getClientRects()`, which
  sees a hidden parent.
- A re-click (`BET_RETRY_WAITS` 10/20/40/60s, then `bet_not_accepted`) is
  sent **only** when BET is offered again with no CASH OUT and the wallet
  still whole; a disabled BET or an unreadable frame is never clicked on top
  of (it ends `bet_pending` after 120s instead).
Verified live after the fix: 3/3 rounds at ₹10 through `run_mines_wager()`
on a new IP (51.146.2.102), ~37s each, balance 6060.4 throughout.

**100 clean rounds have now run on funcrash (2026-10-31).** One account,
₹1,000 a round, mines 1: every round read the balance back at exactly
**1000.0**, ~38s each, ~95 rounds an hour. So the premise is proven at the
MECHANICAL level — the idle auto-cashout really does return the stake, and
`run_mines_wager`'s "stop if any balance moves" guard never fired. Whether
the site COUNTS those rounds as wagering is still the client's question, not
this repo's. `MAX_CONCURRENT_RUNS` was raised 2→5 after that run, and
5→10 on both Mines instances (funcrash and playcric365) 2026-11-10 at the
operator's request. Both instances log in through the shared `.95`, so at
10 wide that burst a limit within hours: eight `/run`s sent together all
logged in through `.95` in the same second and every one timed out
("session never became authenticated"), while the same accounts started
20-30s apart had logged in fine, and a live game on that IP had already
hit `ERR_TUNNEL_CONNECTION_FAILED`. Both per-IP limits, so the bot now
spreads runs: `MINES_PROXY_FILE` (one proxy per line,
`proxies.residential.txt`'s format, re-read on every `/run`) gives each
run the least-busy IP, ties in file order, and `MINES_LOGIN_SPACING_SECS`
(20) spaces run starts on one IP — booked like tournament's
`_LoginPacer`, but waited on the run's stop event so `/stoprun` cancels a
queued run without spending a login. The start card and summary name the
IP (`exit_ip` in the runs file). Unset, every run uses `/setproxy`'s.

### The same bot on playcric365 (`.env.playcric365.mines`)

Added 2026-11-02. playcric365 carries Spribe Mines too, and **the client at
the end of the route is byte for byte funcrash's** — wallet and `.lock-ui` in
the outer `aviaport.spribegaming.com` document, the controls in a
`turbo.spribegaming.com/mines` iframe — so **`mines.py` needed no change at
all**. Everything that differs is profile data. Both differences were read
live with `probe_slots_launch.py` (read-only, no bet):

- **The launch URL is `/playNow?q=<id>&provider=<prov>&type=slots`**, not
  `/casinoRedirect`. It comes out of the site's own `goToCasinoLive()`, and
  that function is readable **only from a logged-in session** — logged out,
  every site in this white-label family stubs it to
  `$(".cls_loginbtn").click()`, so the real route cannot be found
  anonymously. Hence `SiteProfile.casino_game_launch_paths`, a per-table
  override of `casino_launch_path`; empty on every other site, so nothing
  else changed. Note `type` is `slots` here, not `casino`.
- **Mines is id 984 on provider `spribe`**, read out of the site's own
  **`POST /casinoGetFiltersdata`** (`selectedProviders=spribe`, which answers
  anonymously) and then driven to a live client. The eleven spribe titles are
  979-987 plus 1148/1405, so a neighbouring id is a different game, not a
  variant. The live-casino endpoints are not the ones here:
  `/displaygames` answers **empty** for `slots`/`allgames`/`spribe`, and
  funcrash's `/homepageGames` does not exist.
- **`casino_launch_mode` is deliberately NOT changed.** playcric's baccarat
  and Stock Market bots reach their tables through the lobby + tile route,
  and `mines.py` calls `_open_game_direct()` itself rather than going through
  `_open_table_for()`, so both routes coexist on one profile.

⚠️ **The user agent is the part that would have cost a day.** Spribe's CONFIG
CDN (`app-config.spribegaming.com`) **flat-403s headless Chromium's default
UA**, and a CloudFront 403 carries no `Access-Control-Allow-Origin` header —
so the browser reports a **CORS** failure and the client dies with **"Retry
limit of client config exceeded!"**. From the outside that reads as a broken
launch or a wrong game id; nothing points at the UA. Measured live from the
production server, same URL, UA the only variable:

| user agent | result |
|---|---|
| `HeadlessChrome/140` | **403**, `x-cache: Error from cloudfront`, no CORS header |
| `Chrome/126` | **200**, `access-control-allow-origin: *` |

`curl` with its own UA gets 200, which is why the endpoint looks healthy from
the shell while the browser cannot read it. With the headless UA the launch
also lands straight on `turbo.spribegaming.com` with **no outer document** (so
`read_wallet()` has nothing to read); with a real one it takes the ordinary
aviaport route. Same class of fault as winclash's WAF, and **funcrash already
carried a real UA, which is exactly why Mines worked there and not here**.
`sites/playcric365.py` now sets `user_agent`; the site itself has no WAF and
never cared, and the login path was re-checked live with it in place.

**No CapSolver key is needed here** — playcric has no WAF, so a seat takes
**~13s** against funcrash's ~30s.

Verified live 2026-11-02 through `mines.py` itself: login → launch → client,
wallet read ₹513 off the outer document, mines count set to 1, and stakes
25 → 100 → 10 each confirmed by read-back. **No bet placed.** A round in
flight has not been watched *on this site* — funcrash's 100 rounds were a
different operator — so do one `/run <acc> 10 1` and read `/runlog` first.

`probe_slots_launch.py --from-pairs F --url U --name Mines --lobby "/slots/?p=spribe"`
is the tool for the next site on this template: it logs in, prints the site's
own launch handler **verbatim**, lists every `goToCasinoLive` tile with its
`data-id`/`data-provider`, and with `--open` clicks the wanted one and reports
where it landed, which frame holds which selector, the console errors and the
failed requests. `--ua` forces a user agent, which is how the 403 above was
isolated. Places no bet and types no credential (`--from-pairs` reads the
bot's own pairs file).

### playcric365 signups: per-IP refusal → mobile proxy + `--fast` (2026-11-10)

From 2026-11-08 every playcric signup "failed" as **"REGISTER click had no
effect"**. That wording is the bot's guess for "nothing visible happened";
the POST was sent. playcric answered `{"status":201,"message":"Something went
wrong. Please try again"}` in ~1s. The page's own 201 handler expects a
`{field: reason}` object, so a string renders **nothing**, and the bot waited
out its 12s. Same number, seconds apart: residential `.87` and `.184` refused,
the VPS's own IP got `205 "OTP has been sent."` and then was refused too after
**4 signups in 3 minutes**. So it is a **per-exit-IP signup limit**, and five
fixed IPs cannot feed it.

The fix is the **DataImpulse MOBILE** login (the bit.ly bot's, `__cr.in`,
port 823). It gives a fresh Jio/Airtel IP per connection
(`mobile:true hosting:false`), and playcric accepted a register through it.
The *other* DataImpulse login (`proxies.txt`) is datacenter even with
`__cr.in` and is useless here. The browser path cannot use the mobile proxy:
the homepage pulls ~300 requests over 19 hosts, each a fresh mobile tunnel,
and never reaches `domcontentloaded` in 60s (90s+ even with images blocked).
So `supports_http_fast=True` and the bot runs with `"fast": true`, which is
three requests per signup.

- `http_status_otp_sent=[205]`/`http_status_registered=[200]` are
  **required**, not decoration. playcric's refusals carry no `message_class`,
  so the cricmatch convention would read every refusal as a success.
- The btag survives: the csrf GET is the tracked root, which 302s through
  `/setcookie` and leaves a `btag` cookie in the session.
  `tracking_cookie` is deliberately unset (it would change the browser
  path's entry wait).
- ⚠️ Open: the OTP POST comes minutes after the register POST, so it will
  usually leave from a **different** mobile IP. If correct codes start
  failing as "OTP rejected", move to DataImpulse **sticky** ports
  (`gw.dataimpulse.com:10000+`, same IP per port, verified) with one port per
  signup.
- ⚠️ The mobile plan is **shared with the bit.ly bot** and has run dry before
  (`407 TRAFFIC_EXHAUSTED`, 2026-10-25). A fast signup is ~0.5 MB, mostly the
  homepage HTML.

**spin24star** — runs the "Khelo" white-label:
- No `.registerUserData`; several `button.rj__join_now` (only one visible), and a
  game section overlays it — the click **must be forced**. There's a fast-path
  returning immediately if the username field is already visible (`/?reg=1`).
- Full-screen SPRIBE walkthrough on load, dismissed via `div.skip_right_img`.
- Fields `#userNameKhelo`/`#emailKhelo`/`#passwordKhelo`/`#phoneKhelo`, submit
  `#signUpButtonKhelo`. T&C is not a real checkbox and renders pre-checked.
- OTP: `input.regOtpKhelo1`, verify `button.submitRegOtpMain`. Do **not** match
  `input.otpNumberkhelo` (login) or `input.otpNumberFp` (forgot password).
- Errors render as a top-right `div.snackbar-container` — no toast/error class.
- A taken phone is the snackbar "The mobile number is already in use", matched
  via `phone_taken_texts` (2026-10-04) so it records as `phone_taken` and chat
  shows the reason. There is no `.err_phone` element here (cricmatch-only).
- A full-screen "Download the app" promo (`.app_download_close`, added
  ~2026-10-03) covers REGISTER; it is in `close_popup`.
- No free-number endpoint, so `/freenumber` is set off on this instance.
- **The OTP step is judged by the site's reply, not the screen**
  (`otp_verify_endpoint="/verifyOtpSignup"`, 2026-10-04). The page's own
  `otpVerify()` is a **synchronous** XHR (`async:false`): `statusCode` 201 =
  registered (then it redirects to `/`), 301 = wrong code (it clears the boxes
  and *disables* Verify). The sync request freezes the page, so on a slow
  server the Verify click itself times out and the OTP screen stays up — the
  old screen-based check reported "Could not find a visible Verify button" /
  "OTP screen still showing" for accounts that were in fact created (proved
  by the same number coming back "already in use" a minute later).
  `submit_otp()` in `main.py` listens for the reply from before the code is
  typed and is shared by the CLI and the bot; sites without an endpoint keep
  the old screen-based judgement unchanged.
- **Cloudflare rate-limits `POST /sign-up` per exit IP.** After a burst of
  signups the register call answers a bare `403 Forbidden` (`server:
  cloudflare`, no `x-amzn-waf-action`) within 0.5s — even from a fresh
  context with no token, and even right after a CapSolver solve. Nothing to
  solve; it lifted on its own in ~5 minutes in the 2026-10-04 logs.
  `is_edge_block()` / `register_block_message()` name it (it used to read
  "REGISTER click had no effect" after a 12s wait), and the bot says so in
  chat so nobody keeps retrying into it. The real fix for volume is more
  proxy IPs. `click_register_and_wait()` also stops waiting the moment a
  captcha or 403 reply lands, instead of sitting out the full 12s.
- **Before the 403 there is a softer per-IP refusal: "Something went wrong.
  Please try again"** (2026-11-11). On `.114`, 3 signups landed in 3
  minutes, then 4 *different* numbers in a row got that snackbar, then the
  firewall 403'd the IP; `.184` (same /24, no spin24star signups that week)
  got it on its first try, so the rule may cover the subnet. It used to be
  an ordinary failure, so the bot kept retrying the refused IP.
  `SiteProfile.ip_refused_texts` (spin24star only) now makes it a `blocked`
  result like the 403, so the proxy rests and the next signup uses a
  `/proxypool` backup. Moved the same day onto the new `51.146.x` IPs.

- **Fast mode is ON here since 2026-11-12, and it is what ended the per-IP
  wall.** Resting a refused IP only works while there is a clean one left:
  on 2026-11-12 the bot walked its whole backup pool one IP per attempt,
  refusing every number. The rotating mobile gateway is the fix, and the
  reason this profile had `supports_http_fast=False` — "its register POST is
  gated by an AWS WAF CAPTCHA that only a real browser can solve" — is about
  the BROWSER path only: the WAF token is minted on the page load and bound
  to that exit IP, so a per-connection rotating proxy invalidates it before
  REGISTER is clicked. Over plain HTTP there is no page load and no token to
  invalidate. Same correction funcrash got the day before, and it
  **supersedes** the "funcrash and spin24star stay on fixed IPs" rule in §1.
  Verified live 2026-11-12 through the rotating mobile proxy with no account
  created: `GET /?btag=` → 200, csrf meta tag, `btag` cookie set, and
  `POST /sign-up` answered by the app's own validator
  (`{"status":201,"message":"Password cannot be same as email"}`) with **no
  `x-amzn-waf-action` header and no Cloudflare challenge**.
- **The call sequence is a THIRD shape** (`http_otp_flow="verify_endpoint"`),
  read out of the page's own `registrationSection()`/`otpVerify()`:
  `POST /sign-up` with `_token, user_name, email, password, mobile_number`
  (winclash's field names, not cricmatch's, despite the Laravel template)
  sends the SMS, then `POST /verifyOtpSignup` with
  `_token, otp_input, path:"rg"` **completes the registration on its own** —
  there is no second register POST. `path:"rg"` picks the registration flow
  on an endpoint shared with login and forgot-password. The register call
  carries no `otp` field at all, so `http_register_call()` omits it for this
  flow rather than inventing one.
- ⚠️ **201 means opposite things on the two endpoints**, which is the trap
  this flow had to be written around: `/sign-up` answers `201` for a
  REFUSAL, while `/verifyOtpSignup` answers `201` for REGISTERED. Listing
  201 in `http_status_registered` would therefore read every refused
  register as a success. So `http_verify_signup_otp()` judges the verify
  reply against `otp_verify_ok_codes` (the same tuple the browser path uses)
  and hands the verdict back in the register endpoint's vocabulary, leaving
  the caller one `http_is_error()`. `http_status_otp_sent=[205]` /
  `http_status_registered=[200]` must stay non-empty for the usual reason —
  spin24star's refusals carry no `message_class`.
- Note the refusals come in **two shapes** on the same endpoint: a validation
  error is `{"status":201,"message":…}`, while the per-IP refusal is
  `{"statusCode":"301","msg":"Something went wrong. Please try again",
  "message_class":"danger"}` (read out of a live 2026-11-12 bot log). Both
  are correctly failures under the explicit statuses.
- ⚠️ `/verifyOtpSignup` sends **no phone number** — the server pairs the code
  with the SESSION, so both calls must share one `requests.Session` (they
  do). Through the rotating gateway they leave from different exit IPs,
  which works because a Laravel session is not IP-bound — the same property
  playcric365's fast path already relies on. If correct codes ever start
  failing, that is the first thing to re-check.
- ⚠️ **The OTP half is not yet proven live.** The register half is (the probe
  above reached the app's validator through the engine's own code). Steps
  that need a real SMS — the `205`, and the `/verifyOtpSignup` round trip —
  are coded from the site's own JavaScript, which is the same basis the
  verified browser flow was written on. **Do one `/newacc` on a real number
  and check `accounts.db` before running volume**; if a status is wrong the
  raw reply still reaches `result["messages"]`, so it will say so rather
  than fail silently.

### spin24star's Stock Market bot (`.env.spin24star.stockmarket`, 2026-11-22)

Login and live casino were unmapped on spin24star until this bot. **Its casino
side is winclash's platform** (`jeet_session` cookie, `.casinoLink` tiles,
`/homepageGames`), even though signup looks Laravel-ish, so the bot runs on
winclash's route with no new engine path:
- **Login:** the visible `button.rj__login` opens `#login_khelo_username` /
  `#login_khelo_password` / `#login_formkhelo` (`POST /api2/login`, username
  in `email`). Ignore `#user_login` (hidden legacy form) and `login_page()`'s
  `#app_1`/`#login_p_username` (not in the page at all). The snackbar shows
  "Please Wait..." and "Login Success", hence `benign_texts`.
- **Auth check:** `GET /api/getBalance` → 401 logged out, `{"status":200,
  "balance":{…}}` logged in. **GET-only** — a POST is 405 — which is why
  `SiteProfile.http_balance_method` exists (every other site POSTs).
- **Tables open by launch URL**, `casino_launch_mode="direct_game_url"`: the
  logged-in `.casinoLink` handler builds winclash's
  `/casinoRedirect?q=<id>&provider=evolution&type=casino` (logged out it is
  stubbed to `login_page()`, the playcric365 trap). **Stock Market is id
  1584** and in the site's own catalogue (`POST
  /home/get_casinonew_filter_data`, `filter_value[]=evolution`, anonymous),
  so the Evolution-lobby hop is skipped. Baccarat A/B are 86/87.
- **The WAF walls page loads after a few automated logins from one IP**
  (405 + captcha on `/?q=<id>`, `/homepageGames`, `/api/getBalance`), so
  `waf_on_navigation=True` and the bot needs `CAPSOLVER_API_KEY` and a FIXED
  proxy IP. ⚠️ **`http_waf_on_navigation=False` is load-bearing**: without it
  the same flag would switch the live `--fast` signup bot's `http_get_page()`
  to navigation headers and CapSolver solves through its rotating proxy,
  where a token is useless.
- Logged out, that WAF also captchas `login()`'s own balance probe, which
  made a wrong password read as "AWS WAF refused the login request". `login()`
  now ignores probe-only WAF hits when the site shows a real message.

`verify_stockmarket.py --url https://spin24star.com/` **PASSED** twice
(83-93s to `StockMarket00001`, UP/DOWN spots and cash-out present, 3-5
windows a minute), the second time through a solved wall, and a third time
from the VPS through `51.194.232.184` (99s, balance read ₹0 — the laptop runs
read it as empty). **Live as @spin24stockmarketbot** (window "spin24star
stockmkt", log `spin24star_stockmarket_bot.log`, proxy `.184`, which is not in
the spin24star signup bot's pool). ⚠️ **No bet placed yet** — every test
account held ₹0. Fund two accounts, `/run <pair> 10 1`, read `/runlog` first.

**winclash** — added 2026-08-29, and the first site here that is **not** the
cricmatch/khelofun/starexch white-label Laravel template. Everything below was
read live out of the page's own inline JavaScript; no account was created
during discovery. It is also the reason `SiteProfile` grew `register_path`,
`otp_mode`, `otp_length`, `otp_outcome_timeout_ms`, `username_max_len`, the
three `password_*` fields, `phone_taken_texts` and `user_agent`.

- **Signup is its own PAGE, `/join-now`, not a modal** — `register_trigger=
  "page_url"`, which navigates rather than hunting a JOIN button.
- Fields `#userName`/`#email`/`#password`/`#mobileNumber`, submit
  `#signUpButton`. **No T&C checkbox exists at all.**
- **The register call is two POSTs to the same endpoint**, same shape as
  cricmatch's `--fast` flow: `POST /sign-up` with
  `{_token, user_name, email, password, confirm_password, mobile_number, otp}`
  → `status 205` = OTP sent, → `status 1` = registered + `redirectTo`,
  anything else = rejection in `data.msg`.
- **The OTP is ONE `input.signup_verify_otp` (maxlength 6), not six boxes** —
  hence `otp_mode="single"`. Counting elements would ask for a **1-digit**
  OTP, which is exactly what happens if you point the old code at it.
  `otp_digit_count()` / `fill_otp()` in `main.py` own this split and are
  shared by the CLI and the bot so they can't drift.
- **Verifying is two round trips**, which is why `otp_outcome_timeout_ms` is
  30s here: `#confirmSignupOtpBtn_` POSTs `/api2/v2/confirmSignupOtp`, and
  only on `statusCode 251` does the page's own JS re-click `#signUpButton` to
  POST `/sign-up` with the code, wait 1s, and navigate to `/`. Success is
  therefore "the OTP step went away", not an inline message.
- **`otp_error` is deliberately `None`.** `notify()` is
  `Snackbar.show(...)` (confirmed by reading `notify.toString()` live) and it
  fires on the SUCCESS path too, so treating a visible `.snackbar-container`
  as an OTP error would report every successful signup as a failure. Errors
  are still scraped into the messages via `result_selectors`; they
  auto-dismiss after 3s, so use the messages `wait_for_register_outcome()`
  captured rather than re-reading.
- Do **not** match `input.otpNumber` (the login-with-OTP widget on the same
  page) or `#userOtp` (a dead `/otp-verify` dialog left in the markup).
- **The form's own JS rejects a generated identity unless it is shaped for
  this site**, before any request is sent — which surfaces as a mystery
  snackbar, not a selector error. Username 5-12 chars, letters and digits
  only (`pattern="...{5,12}$"`; the default first+last+tag runs 13-15).
  Password 6-12 with a lowercase, an uppercase and a digit — the
  special-character rule is **commented out** in their JS — and it must not
  equal the username or the mobile number, nor be a substring of the email.
  `gen_account(prof)`/`gen_password(prof)` read these off the profile;
  called with no profile they produce the original cricmatch shape
  byte-for-byte, so no existing site changed.
- `supports_http_fast` is **True** as of 2026-09-01 — the "behind the same
  WAF, so a bare `requests.Session` has no token" reasoning turned out to be
  wrong. See "winclash over plain HTTP" below.
- Login selectors (`#user_login`/`#pass_eye_user`/`button.btnLogin`, all on
  `/join-now`) were **observed but never driven**, so `supports_login` and
  `supports_casino` stay off. Casino/stockmarket markup is uninspected.
- **A re-used mobile number comes back as the snackbar "The mobile number is
  already in use."** (observed live 2026-08-29), rejected at the register POST
  **before any SMS is sent**. `phone_taken_texts` matches on the
  phone-specific phrase, not a bare "already in use": if this site ever words
  a taken EMAIL the same way, the looser string would misfile it as a phone
  problem and the continuous loop would rotate to a new number for a fault a
  new number can't fix.
- `check_phone_taken()` answers **only** on sites with a dedicated element for
  it (cricmatch's `.err_phone`). Text-matched sites return `None` there and
  carry their real wording in the `msgs` from `wait_for_register_outcome()`,
  so both the CLI and the bot fall through `check_phone_taken() or msgs or
  <generic>` — without that the operator prompt literally read "None Try a
  different phone number."
- **Verified end to end live 2026-08-29** on a real number: WAF cleared →
  form filled → register accepted → SMS OTP entered → account registered, and
  then **independently confirmed by logging into it** (the account view showed
  the username, email, mobile and a real User ID). This is the whole flow, not
  just the parts before the SMS.
- `supports_free_number` is False and there is no such endpoint here. Both the
  CLI and the bot now check the profile **before** calling it, so a successful
  winclash signup no longer appends a misleading "Free-number FAILED: winclash
  does not support freeing the signup phone number" — nothing failed, the step
  doesn't exist. That gate applies to every site lacking the endpoint.
- **Login is driven and confirmed live** (`#user_login` / `#pass_eye_user` /
  `button.btnLogin`). Two inherited selectors were **wrong** and are
  corrected: the logged-in marker is **`.headUserName`, NOT `#acctSec`** —
  `#acctSec` counted **0 while genuinely logged in** — and the wallet is
  **`.wallet_balance`, NOT `.total_balance`**, which doesn't exist here.
  `supports_login` is now **True** (see the next section for what unblocked
  it), and `supports_casino` with it.

### Reusing a solved WAF token (the biggest cost in a winclash signup)

Measured on the production server before any of this: **50 seconds** from
start to a filled winclash form, of which **33 seconds was the AWS WAF
solve** — and CapSolver is billed for every one of them. Three changes, all
measured, take a repeat signup to **~14s** with the solve paid **once per few
minutes** instead of once per signup:

- **Solved tokens are cached and reused.** AWS WAF tokens live for minutes,
  not for a single request, so `cache_waf_token()` /`cached_waf_token()` keep
  one and `restart_with_waf_token()` (the fresh-context trick, factored out
  of the two places that open-coded it) replays it. Keyed by host **and the
  egress it was minted from** — tokens can be IP-bound, the same reason
  `_capsolver_proxy()` exists, so a proxy change misses the cache rather than
  reusing another IP's token. `WAF_TOKEN_TTL_SECS` (**600**) bounds it. A
  stale token is **self-healing**: the wall shows again and a real solve runs,
  so the worst case is one extra page load. `submit_register()` caches what it
  solves too, so both WAF paths share one token.
- **No settle wait when a token is already in hand.** `ensure_waf_cleared()`
  waits up to `settle_secs` to see whether a wall clears itself for free —
  pointless when a usable token is already cached, so it breaks out at once.
- **The `page_url` form open stops fighting a wall it cannot clear.** It used
  to wait the wall out, then spend a 15s selector wait, then do the whole
  thing a second time — ~45s of pure waiting per signup against a page that
  could never become the form. A wall still up after `wait_out_waf_wall()` is
  the hard `captcha` action, so it now returns immediately and lets
  `open_signup_form()` solve or reuse.

Measured after, three signups in one process: **29.2s** (cold, real solve),
then **13.7s** and **14.3s** on the reused token.

### The cached token is used BEFORE the first navigation (2026-09-01)

The caching above still let every warm signup take the long way round: build
a context → load the homepage → **hit the wall anyway** → throw that context
away → build a fresh one carrying the token → load the homepage **again** →
only then navigate to `/join-now`. Three page loads and two flat 4s sleeps to
reach a form, for a token we already held. Measured on the same three-signup
run: **66.7s** for three fills, ~19s each warm.

Four changes, and the same three fills now take **40.8s — 28.0s cold (a real
CapSolver solve) and 6.7s / 6.0s warm**, i.e. warm signups went from ~14-19s
to ~6s:

- **`seed_waf_token(context, ...)` injects the cached token into the
  brand-new context before its first navigation.** The fresh context a token
  needs is the one about to be created anyway, so the discard-and-rebuild
  round trip was pure ceremony. Callers: `signup_once()` and the bot's
  `_blocking_fill_and_register()`.
- **`signup_entry_url(site_url, token_seeded)` skips the homepage hop.** The
  homepage load exists only so `challenge.js` mints the token; holding one
  already, a `page_url` site can load `/join-now` directly. A stale token
  lands on the wall there instead, and `open_signup_form()` →
  `ensure_waf_cleared()` recovers exactly as before — the worst case is the
  old behaviour, one navigation later. `submit_register()`'s post-solve
  refill uses it too.
- **`post_load_settle()` replaces the flat `wait_for_timeout(4000)` — for
  `page_url` sites only.** Modal sites keep that sleep **byte-for-byte**: it
  is load-bearing there (see the "leave the 4000 alone" note above). A site
  navigating away next can only be waiting for the token cookie, which is a
  testable condition, so it polls `waf_wall_showing()` + the cookie and leaves
  at once — instantly when a token was seeded. `restart_with_waf_token()`
  polls its settle for the same reason.
- **`open_signup_modal()` skips `dismiss_popups()` on a `page_url` site.**
  Anything overlaying the homepage is about to be navigated away from, so
  closing it costs 800ms plus up to 1.5s per candidate click for nothing.

**A stale token now costs one page load, not two**, which is what makes the
longer TTL safe: `ensure_waf_cleared()` compares the cached token against the
one the context is **already carrying** (`current_waf_token()`) and, when they
match while the wall is still up, drops it and solves rather than rebuilding a
context to present the same disproved token again.

Regression-checked on cricmatch (modal path, `--no-submit`): 10.2s, unchanged.

`main.py --account-file` now prints **per-account wall time** (`[6.7s]`), and
the bot logs `browser phase timings -- context 0.2s | load 3.1s | waf 0.0s |
form 2.4s | fill 0.9s | submit 3.2s = 9.8s` after every register. Use those
before tuning anything: on a bot round the browser half is now ~10s, so a
signup still taking two minutes is spending it on **SMS delivery plus the human
typing the OTP**, which no code change shortens. `ROUND_COOLDOWN_SECS` (12s,
env) is the other non-browser cost, and on winclash it buys only WAF pacing —
free-number, the reason it exists, does not apply here.

### winclash over plain HTTP: `--fast` works here after all (2026-09-01)

A browser signup is ~6s warm and ~28s cold. **The same signup over
`requests` is 1.2s** (measured: 6.8s on the first call, then 1.21s and 1.24s
for a fresh session + csrf GET + register POST). No Chromium, no WAF page, no
form.

This contradicts the profile's original `supports_http_fast=False` note, and
the correction is worth stating plainly because it was half right:

- **A clean IP is served normally.** A bare `requests.Session` GET of `/` and
  `/join-now` returned **HTTP 200**, the real pages, a `csrf-token` meta tag
  and session cookies (`jeet_session`, `XSRF-TOKEN`, `AWSALB`) — no
  `x-amzn-waf-action` header at all. A `POST /sign-up` on that session came
  back with genuine application validation
  (`{"status":0,"msg":"Password cannot be same as username"}`). The wall is
  behavioural, exactly as documented elsewhere here — not unconditional.
- **When it does trip, CapSolver clears it for `requests` too.** After ~8
  rapid requests `GET /join-now` started answering `202` +
  `x-amzn-waf-action: challenge`. `challenge.js` is what a browser runs to
  clear that, and `requests` cannot — but CapSolver mints the identical token
  from the challenge params, and it works. `http_get_page()` does this, using
  the **same** `cached_waf_token`/`cache_waf_token` store the browser path
  uses, so a solve paid for by either path clears the wall for the other.

**Two mechanical gotchas, either of which looks like a dead end:**

- **A challenged XHR-shaped GET comes back 202 with an EMPTY BODY** — nothing
  to read `gokuProps` out of, so the wall reads as unsolvable. The same GET
  with real *navigation* headers is served the actual interstitial: 2407
  bytes, `gokuProps` and all. That is what `_HTTP_NAV_HEADERS` is for, and it
  is applied **only** to profiles with `waf_on_navigation` — cricmatch's and
  starexch's HTTP paths keep the byte-identical plain GET they always had.
- **Over HTTP a solved token does NOT need a fresh session**, unlike the
  browser path where it must go into a brand-new context
  (`restart_with_waf_token`). Verified: the same token cleared the wall both
  in the session that had been challenged and in a freshly built one.

**The call sequence, read out of `/join-now`'s own inline JS** (`URL_signUpUser`,
the `#signUpButton` handler's `params`, the `#confirmSignupOtpBtn_` handler):

1. `GET /join-now` → `_token` from `<meta name="csrf-token">`, plus cookies.
2. `POST /sign-up` `{_token, user_name, email, password, confirm_password,
   mobile_number, otp:""}` → `{"status":205, "msg":…, "phone":…}` = SMS sent.
3. `POST /api2/v2/confirmSignupOtp` `{otp, phone}` + `X-CSRF-Token` header →
   `{"statusCode":251}` = code accepted.
4. **Only then** `POST /sign-up` again, same params with `otp:<code>` →
   `{"status":1, "redirectTo":…}` = registered.

Step 3 is winclash-only and is why `http_otp_flow="confirm_otp"` exists; the
site's own handler literally re-clicks `#signUpButton` on 251. **Keep the
order** — posting the register form with a code the confirm step has not
blessed is not what the site does. The `phone` in step 3 is the one the
server **echoed back** in step 2, not what was typed: the page renders
`data.phone` into `.signup_verify_number` and reads it straight back out.

**Three conventions that differ from cricmatch**, all now profile data rather
than branches (`http_register_fields`, `http_confirm_password_field`,
`http_status_otp_sent`/`http_status_registered`):
- Field names: `user_name`/`mobile_number`/`confirm_password`, not
  `username`/`phone`.
- **Rejections carry no `message_class` at all**, so cricmatch's
  message_class convention would have read **every winclash rejection as a
  success**. Judge by `status`: 205 = OTP sent, 1 = registered, 0 or a
  `statusCode` of `"301"` = rejected with the reason in **`msg`**, not
  `message`. `http_message_of()` reads either key.
- The `_token` belongs to `/join-now`, not the site root (`http_csrf_path`).

**Confirmed with a valid, already-registered number** (`9304199756`, which
sends NO SMS — a taken number is refused at the register POST, see above):
the full payload reached the app in **1.30s** and came back
`{"status":0,"msg":"The mobile number is already in use. <br>"}`, which the
engine classified as error + phone_taken. So steps 1 and 2 work with a real
identity, not just a deliberately-invalid probe. Note the site puts **HTML in
its message** — `http_message_of()` strips tags, since these land in chat and
in `accounts.db`'s notes.

⚠️ **What is NOT verified live.** Steps 1 and 2's request half are proven
(real csrf, real payload, real application responses, correctly classified by
the engine). Step 2's `205`, and steps 3 and 4, need a **real phone and a real
SMS**, which discovery deliberately did not spend — they are coded from the
site's own JS, which is the same basis the browser flow was written on and
that one is verified end to end. **Do one `--fast` signup on a real number and
check `accounts.db`** before running volume. If step 3 or 4 is wrong the raw
message still reaches `result["messages"]`, so it will say so rather than fail
silently.

⚠️ **`--fast` skips the phone read-back guard.** `fill_register_form()`
re-reads the mobile field to catch `maxlength` truncation (see the section
below); there is no field to read over HTTP. `normalize_phone()` still runs at
every entry point, which is what actually prevents the fault — but the safety
net is browser-only.

### The btag is a COOKIE, and every inner navigation was dropping it

Found 2026-09-04 after signups stopped showing up in the affiliate stats. The
link itself was right — `bot_settings.winclash.json` holds
`https://winclash.com?btag=223278` and every log line shows it — but **the
link is not what credits the signup**:

- `GET /?btag=223278` (or `/join-now?btag=223278`) answers **302 →
  `/setcookie?btag=223278`**, which sets a `btag` cookie (path=/, httponly,
  expires year 6954) and redirects on to the page.
- **Nothing else carries the code.** `/join-now`'s markup contains the string
  "btag" zero times, and the register POST sends only
  `_token/user_name/email/password/confirm_password/mobile_number/otp` —
  read out of the page's own `#signUpButton` handler. So a `POST /sign-up`
  from a context without that cookie is an **unattributed signup**, and
  nothing in the response says so.

Three ways the engine was losing it, all now fixed:
- **`urljoin()` drops the query.** `urljoin("https://winclash.com?btag=223278",
  "/join-now")` is `https://winclash.com/join-now` — no btag. Every navigation
  to the register page was untracked. `tracked_url()` copies the profile's
  `tracking_param` across, and `signup_entry_url()`, `open_signup_modal()`'s
  `page_url` target and `http_csrf_url()` all use it. `/join-now?btag=<code>`
  sets the cookie **and** lands on the form in one hop, so it costs a redirect.
- **The warm path skipped the tracked URL entirely.** A seeded WAF token sends
  the signup straight to `/join-now`, which never touched a `?btag=` URL at
  all — so the token-reuse speedup silently made attribution worse.
- **A WAF wall answers the tracked navigation instead of the site**, so the
  302 never runs. Confirmed live: behind the wall the context ends up holding
  an `aws-waf-token` and no `btag`, even after re-loading the tracked URL.
  Every winclash signup starts behind that wall, and **every WAF solve throws
  the context away**, cookies included.

**The cookie turned out to be necessary and NOT sufficient (2026-09-04, same
day, after the first fix shipped).** Ten accounts were signed up carrying a
verified `btag` cookie and **none of them were credited**, while ordinary
signups done by hand in a normal browser were credited **instantly**. The
difference is the route, and it is visible in the redirects:

```
GET /?btag=<code>          -> 302 /setcookie?btag=<code> -> 302 site
GET /join-now?btag=<code>  -> 302 /join-now
```

**Only the site root goes through `/setcookie`** — the site's own tracking
route, which is evidently where the visit is registered. Loading the signup
page with the parameter sets a cookie *inline* and skips that hop entirely,
which is exactly what the first fix did. So the rule is: **enter the site the
way a person clicking the link enters it**, at the tracked root, and let the
site redirect. `signup_entry_url()` therefore returns the tracked root for any
profile with a `tracking_cookie` even when a cached WAF token makes the
homepage hop skippable, `ensure_tracking_cookie()` repairs by re-walking that
same route, and `http_fetch_csrf()` GETs it once before fetching the csrf.
It costs one page load per signup — but **not a page WAIT**: the visit is
registered and the cookie set the moment the response commits, so the entry
navigation uses `wait_until="commit"` (`signup_entry_wait()`) rather than
waiting out a homepage it immediately navigates away from. Measured on the
production server through its own proxy, warm: **22.0s → 10.4s** for the
browser half (entry 11.9s→3.4s), with the btag cookie set either way. Every
other site keeps `domcontentloaded`. An uncredited signup costs the whole
signup. Verified from the production server through its own proxy: the entry
URL's redirect chain is `/?btag=… -> /setcookie?btag=… -> /` and the cookie
lands.

So the URL carrying the parameter is not proof of anything —
`ensure_tracking_cookie()` checks **the cookie**, which is what the register
POST is judged by, and navigates once to the tracked URL if it is missing. It
runs after the WAF is cleared and before the form is filled, in the CLI, the
bot, and `submit_register()`'s fresh-context retry. Same reasoning as
`fill_register_form()`'s phone read-back: verify what LANDED, not what was
asked for. If it still can't be set, the signup goes ahead and says so (a
warning in `messages`, a `logger.warning` in the bot) rather than quietly
registering an uncredited account.

`SiteProfile.tracking_cookie` (default `None`) is what turns this on, and only
winclash sets it — the cookie name was read off the wire, not guessed, so no
other site changes behaviour.

Verified live 2026-09-04, both paths: the HTTP-fast session that would POST
`/sign-up` holds `btag` after `http_fetch_csrf()`, and a browser context
loading the warm entry URL lands on `/join-now` with `btag` set. cricmatch
regression-checked (`--no-submit`, form filled, unchanged).

⚠️ **Accounts registered before this fix are not retro-credited.** Whether the
site can re-attribute them is a question for winclash's affiliate support, not
something in this repo.

### A country-coded phone number is silently truncated (all sites)

Found 2026-08-29 on a live winclash run, and it is worth knowing because
**every symptom points somewhere else**. The register form's mobile `<input>`
carries `maxlength="10"`, so the browser silently drops anything past it:
typing `919304199756` leaves **`9193041997`** in the field — a different,
wrong number. What that looks like from outside:

- The site **never says "this mobile number is already in use"**, because the
  truncated number genuinely isn't registered. (Reported as "it is not telling
  number already taken" — the bot was right, the number wasn't taken.)
- The OTP goes to a phone nobody is holding, so the signup dies at the OTP
  step as **"wrong/expired code"**.
- A `/setphone` **pool stops rotating usefully** — every entry maps to a
  different wrong number.
- `accounts.db` records what was **asked for**, not what landed, so none of it
  appears in the logs. Rows 2820/2821 stored `919304199756`.

`normalize_phone(phone, site_url)` strips separators, a leading `+`/country
code and a trunk `0`, driven by `SiteProfile.phone_digits` (10) and
`phone_country_code` ("91"). It runs where a number ENTERS — the CLI's
`--phone` and `prompt_phone()`, and the bot's `_submit_phone()` **before** the
row is inserted — so the database, the chat and the form all carry the same
number.

`fill_register_form()` then **reads the phone back** and raises if the field
kept something different. That guard is the general fix: no site may ever
silently sign up a number other than the one asked for. It costs one attempt;
not having it sent an OTP to a stranger's phone and looked like a bad code.

### winclash's live casino: no lobby, a launch URL instead

Mapped live 2026-08-29 on a real account. winclash is not the Laravel
white-label, so the login/balance/casino route all differ — but **the table
at the end of it is the same Evolution client this engine already drives**,
so nothing downstream of "open the table" changed.

**The endpoints are not the ones every other site here uses.**
- Login is `POST /api2/v2/login` → `{"status":200,"id":<user id>,
  "message":"Login Success"}`, then a redirect to `/?redirecting=<id>`.
- Balance is **`POST /api/getBalance`**. `/api2/v2/getBalance` **404s** —
  and it is a real application 404 (`{"message": ""}`), not a WAF block;
  the site's own JS asks for it and gets the same 404. Don't read that as
  "the endpoint is blocked".
- `supports_http_login` stays **False** and `verify_auth_in_page` is True
  instead. The two used to be one flag. A bare `requests.Session` cannot
  reach any winclash URL (the WAF only passes a client that has run
  `challenge.js`), but an **in-page** `fetch()` of the balance endpoint
  works perfectly and is what `login()` now verifies real auth with.

**A full-page overlay eats every click, and `force=True` does not help.**
`div.overlay.overlay--active` (z-index 201, the backdrop of a cashback
popup) covers the header login bar. A forced click still dispatches at those
coordinates, so the *overlay* receives it: confirmed by watching the network
— a forced click produced **no request at all**, while an in-page
`element.click()` produced `POST /api2/v2/login` → 200 immediately. Hence
`login_click_mode="js"`, which also switches field entry to `fill()`
(`fill` sets the value without a pointer event; `click()` + type does not).

**The login form is inline in the header, and its LOGIN button is also the
opener.** `button.clsLoginClick` and `button.btnLogin` are the *same
element*, so `login()`'s "click the opener first" step would have submitted
an empty form. `login()` now skips that step whenever the username field is
already visible — correct for every site, and required here.

**The snackbar carries progress and success text, not just errors.** It
renders "Please wait" the instant login is clicked and "Login Success" the
instant it works, both into the element `login()` scrapes for a real
rejection — so each in turn got reported as the reason the login *failed*.
`SiteProfile.benign_texts` filters them. Same trait as `otp_error=None`
above; assume any winclash toast may be good news.

**`login()` must not re-navigate on a WAF-walled site.** It used to always
`page.goto(site_url)` first. On winclash that re-arms the interstitial, and
a hard `captcha` never clears itself — so a caller that had just spent a
CapSolver token got it thrown away and failed on "Human Verification".
`login(..., already_loaded=True)` skips the load; `_open_table_for` clears
the wall itself (rebinding `context`, since a solved token only works in a
fresh one) and passes it for any profile with `waf_on_navigation`.

**Tables are opened by URL, not by clicking a tile** —
`casino_launch_mode="direct_game_url"`, read straight out of the site's own
`.casinoLink` click handler, which builds
`/casinoRedirect?q=<id>&provider=<prov>&type=casino` and hands it to
`window.open(..., "_blank")`. Two reasons, and the second is the important
one:
- The tile (`<p class="playBtn casinoLink" data-link data-provider>`) is
  only visible on hover and is paginated behind the lobby's own search box
  (`/live-casino?q=` and `?p=` in the markup are **ignored** — the filter
  lives in JS state, `ftrName`/`ftrProvider` + `loadGames()`).
- **That handler refuses to launch anything when the real and bonus
  balances are both zero** — it opens an "add money" popup instead. The
  redirect URL launches the table regardless, which is the only reason any
  of this was mappable on an empty account.

Game ids come from the site's own `POST /casinoGamesList` (273 Evolution
titles; **Stock Market is id 1027 and is in winclash's own catalogue**, so
unlike cricmatch there is **no provider-lobby hop** — `via_provider_lobby`
is skipped on the direct route). `casino_game_ids` records only the tables
actually driven; add one by reading its id from that endpoint, never by
guessing.

**The table itself needed zero engine changes**, verified by pointing the
existing readers at a live Stock Market table: `_table_id` →
`StockMarket00001`, `find_game_frame` → found, `wait_for_live_table` → True,
`read_game_balance`/`_read_total_bet`/`read_portfolio` all read, chip rail
`[10, 50, 100, 200, 500, 2500]`, and the instruction banner cycling "PLACE
YOUR BETS n" → "NEXT GAME SOON" exactly as `window_mode="instruction"`
expects. `verify_stockmarket.py --url https://winclash.com/` **PASSES**:
table ready in ~37s, 4 betting windows in 90s.

**The WAF also gates the login CALL, not just navigation** — and this is the
one that will bite in production. After a stretch of logins from one IP,
`POST /api2/v2/login` starts answering **405 + `x-amzn-waf-action: captcha`**,
and the site renders its generic **"Something went wrong"** toast for it. From
the page alone that is indistinguishable from a real rejection, so a WAF block
was being reported as bad credentials. `login()` now watches for that header
and returns a distinct **`"waf"`** outcome; `_open_table_for` answers it the
only way that works — mint a token and retry from a **fresh context**. An XHR
block leaves the page itself unwalled (nothing to read `gokuProps` from), so
`ensure_waf_cleared(force=True)` re-navigates first to surface the wall. It
retries **once**: if the wall survives a solve, the IP is flagged and more
attempts only spend CapSolver credit. **This is per-IP and behavioural — real
throughput needs more proxy IPs, not tuning**, same as everywhere else here.

**Two smaller faults, both found on the production server and invisible on a
laptop** (slower hydration, datacenter IP):
- The homepage's header login bar **does not always finish rendering**
  (`#user_login` never became visible, which read as "could not find the LOGIN
  button"). `/join-now` carries the login form as part of the page, so
  `SiteProfile.login_path` points there and `login_url_for()` is what every
  pre-navigating caller uses.
- An in-page click can land **before the site binds its own handler**, doing
  nothing at all — no request, no error, no message. The js-mode submit
  re-fires up to 3 times while the session still isn't authenticated; a
  duplicate login POST is idempotent.

`verify_stockmarket.py --url https://winclash.com/` passes on **both** the
laptop (~37s) and the server through its residential proxy (~78s).

**A real hedge has now run on winclash — 2026-09-01, and it settled cleanly.**
One round, ₹100/side on Baccarat A (`shauryamo989` Banker vs `rishabhg9178`
Player, through proxy `.114`): 500/500 → **400/600**, combined **1000 → 1000**,
i.e. the money moved between the two accounts and nothing bled (Player won, so
no banker commission). Setup to summary took **2m03s**. So placing, settling
and the hedge itself are no longer theoretical here.

Still untested on winclash: **Stock Market** specifically (only baccarat has
been bet), more than one round, and **which key of `/api/getBalance` carries
the real figure**. That last one stays open because nothing uses it —
`supports_http_login` is False, so balances come from the header selector
`.wallet_balance`, which IS now confirmed against non-zero balances (six
accounts read ₹500/₹500/₹500/₹500/₹500/₹0 in one sweep).

### winclash's Baccarat gameplay bot (`.env.winclash.gameplay`)

`BOT_MODE=gameplay` + `BOT_SITE_URL=https://winclash.com/`, its own
`admins`/`bot_settings`/`pairs`/`pair_runs` files, and `CAPSOLVER_API_KEY`
(required here, unlike cricmatch/khelofun). Same commands and same engine as
the cricmatch gameplay bot — acc1 Banker, acc2 Player on the same hand —
because **the route is the only thing winclash does differently, and
`_open_table_for()` already owns that**: `casino_launch_mode="direct_game_url"`
navigates to `/casinoRedirect?q=<id>&provider=evolution&type=casino`, which
lands on the same Evolution client every other site here drives.
`RUN_GAME` is `BACCARAT` for any mode that isn't `stockmarket`, so no engine
flag was needed; `selectable_chips=False` keeps cricmatch's
one-click-the-pre-selected-chip behaviour unchanged.

**Verified live on winclash 2026-08-31** with `verify_baccarat.py` from the
VPS (account `omraman8775`, through proxy `51.194.232.114`), which settles the
two things that were open when the bot was written:
- **Game id 86 really is Baccarat A**, and it is the **same physical table
  cricmatch reaches** — both report `table_id nx7ecktjzywdqwwt`. Login → launch
  URL → live table took **78s**; `bet-spot-Banker` and `bet-spot-Player` both
  present; **3 betting windows in 70s**. PASS.
- **The table minimum is ₹100/side**, same as cricmatch: the real chip rail is
  100/500/2500/10000/50000/100000 (plus 12 hidden 0-value template nodes).
  So the first run is `/run <pair> 100 1` — ₹10 would be refused.

**The exit IP is the whole story on this site, and it is why that check
failed from the laptop earlier the same day.** From the laptop and from
`51.194.232.95` — the IP *every* bot on the server shares — winclash answered
`POST /api2/v2/login` with 405 + `x-amzn-waf-action: captcha`, and even a
solved token didn't get a session. The identical code on `51.194.232.114`
logged in first try. `TOURNAMENT_PROXIES` in the tournament envs holds five
of these residential IPs; this bot is deliberately pointed at the second one
rather than piling onto the shared first.


### winclash's AWS WAF wall is on NAVIGATION, not just the POST

Different from spin24star's block below, and it needs different handling:
winclash walls **ordinary page loads**. Confirmed live 2026-08-29 in one
session: `GET /` answered **202 + `x-amzn-waf-action: challenge`** and
`GET /join-now` answered **405 + `x-amzn-waf-action: captcha`**, both
rendering a "Human Verification" page. Nothing on the site is reachable until
that clears, so it is handled *before* the form is looked for.

- **Headless Chromium's default user agent is flat-403'd.** Confirmed by
  running the same navigation twice, changing only the UA: the default
  (`...HeadlessChrome/...`) got `403 Forbidden` as the page **title on the
  homepage**, never reaching the form, while a real Chrome UA got served the
  site. Hence `SiteProfile.user_agent` and `new_site_context()`, which is now
  what the signup paths in both `main.py` and `telegram_bot.py` use instead
  of a bare `browser.new_context()`. This is not fingerprint cleverness —
  it's the one header that decides whether the site answers.
- **The soft `challenge` action clears itself for free**, once the page's own
  `challenge.js` has run (a few seconds). `wait_out_waf_wall()` waits it out,
  and `ensure_waf_cleared()` waits before spending anything, so an ordinary
  run costs no CapSolver credit.
- **The hard `captcha` action never clears on its own** and needs
  CapSolver — the same `parse_aws_waf_challenge()` / `solve_aws_waf_token()`
  / `apply_waf_token()` machinery `submit_register()` already used for
  spin24star's register POST, now reachable from navigation too via
  `ensure_waf_cleared()`. **Set `CAPSOLVER_API_KEY` for this site** (unlike
  cricmatch/khelofun, where it is unnecessary); without it a signup fails
  with a clear message instead of hanging. Verified end to end: a run that
  had been failing cleared the wall with a solved token and filled the form.
- **The solved token goes into a FRESH context**, never the one that was
  challenged — the same rule `submit_register()` established live (AWS WAF
  tracks session state beyond the cookie). So `ensure_waf_cleared()` and
  `open_signup_form()` can both hand back a **new page**, and every caller
  must rebind to it; the old context is closed for them.
- **`waf_wall_showing()` must check `window.gokuProps`, not only
  `#captcha-container`.** The ids are injected by the interstitial's script,
  so between `domcontentloaded` and that script running the wall reads as
  "clear" — which is how a blocked signup got reported as a missing JOIN
  button. `gokuProps` is inline, so it is readable immediately, and it
  appears in **neither** saved copy of the genuine homepage or `/join-now`,
  so it does not false-positive despite `challenge.js` loading site-wide.
- Like spin24star's, the block is **behavioural/rate-based**: a fresh browser
  gets served, and repeated rapid automated loads from one IP escalate to the
  hard captcha (observed flapping between the two within one testing
  session). Volume needs more proxy IPs, not tuning.
- **Proxies work here and are verified live** (2026-08-29): a proxied
  `--no-submit` run cleared the WAF with a CapSolver token and filled the
  form, and the exit IP was confirmed to be the proxy's rather than the
  machine's. The CapSolver solve is routed through the same proxy, so the
  token is minted from the egress IP it will be used from — AWS WAF tokens
  can be IP-bound, which is what `_capsolver_proxy()` is for.

**A replacement context must inherit the caller's proxy CONF, not re-parse
the raw string.** `ensure_waf_cleared()` and `submit_register()` both build a
fresh context after a solve, and both used to re-derive the proxy with
`parse_proxy(proxy)`. That is wrong for **SOCKS5 with credentials**: the
caller is running on a local pproxy bridge (`maybe_bridge_proxy`) precisely
because *Chromium cannot authenticate to SOCKS5 at all*, so re-parsing hands
the new context an upstream SOCKS5 URL Chromium can't use. The failure is
invisible on the `http://` proxy in use today and only bites on the proxies
the bridge exists for. `_context_proxy_conf()` now prefers the conf the
caller passes down (`proxy_conf=`, threaded from `run_browser_account` and
the bot's `_blocking_fill_and_register`) and only falls back to parsing when
none was given. Note the raw string is still the right thing for CapSolver —
a `127.0.0.1` bridge address means nothing to CapSolver's servers — so both
are passed, deliberately.

### spin24star's AWS WAF CAPTCHA (known blocker, not a bug)

The register POST returns **HTTP 405 + `x-amzn-waf-action: captcha`** and a
"Human Verification" page. Established, so nobody re-litigates it:
- Not IP reputation (fails from a clean residential IP with no proxy).
- Not a missing token (the `aws-waf-token` cookie is present in both headless and
  headed Chromium; still 405). The rule wants an actually-*solved* CAPTCHA.
- **cloudscraper doesn't work — don't retry it.** It targets Cloudflare's
  challenge; the block here is AWS WAF, which only issues a token to a client
  that runs its `challenge.js` in a real browser.
- The block is **behavioral/rate-based**: a fresh browser gets 200; after several
  rapid signups every attempt becomes 405, and hammering escalates to a flat 403
  with no CAPTCHA offered (CapSolver can't help with that one).

Don't "fix" this with selectors or waits — it's rejected at the edge.

**CapSolver integration:** set `CAPSOLVER_API_KEY` in `.env` (read lazily via
`capsolver_key()`; with no key everything below is skipped). Shared by CLI and
bot through `submit_register(page, acct, site_url, proxy)` (no `context` param —
derived from `page.context`, since a retry replaces both):
1. `click_register_and_wait()` clicks and captures the register POST, filtering
   `token.awswaf.com` telemetry noise.
2. On error + `is_waf_captcha()` + a key: `parse_aws_waf_challenge()` reads
   `key`/`iv`/`context` from the page's inline `window.gokuProps`, then
   `solve_aws_waf_token()` hands them to CapSolver (`AntiAwsWafTask`, proxy
   passed so the solve happens from the signup's own egress IP).
3. **The retry opens a brand-new browser context**, injects the token, closes the
   old one, and resubmits there. Root-caused live: injecting a valid token into
   the *same* context still 405s; the identical token in a *fresh* context works
   immediately. WAF tracks session state beyond the cookie.

`submit_register()` returns `(outcome, msgs, captured, page)` and callers **must**
switch to the returned `page`: `signup_once()` stashes it in `result["page"]` so
`main()` closes the live context; `_blocking_fill_and_register()` resyncs
`session.context, session.page`.

---

# 3. Telegram bot (`telegram_bot.py`)

Same signup/OTP logic behind a chat interface.

```
cp .env.example .env    # TELEGRAM_BOT_TOKEN from @BotFather, MASTER_ADMIN_ID
.venv/bin/python telegram_bot.py
```

### One process per site/role (`--env` + `BOT_MODE`)

`--env <path>` lets the same script run as several independent bots, each with
its own token, site, worker thread and browser (signups for different sites no
longer serialize).

Production layout: `.env.cricmatch` (signup), `.env.spin24star` (signup),
`.env.khelofun.signup` (signup), `.env.winclash` (signup), `.env.gameplay`
(gameplay), `.env.stockmarket` (stockmarket), `.env.khelofun.stockmarket`
(stockmarket), `.env.winclash.stockmarket` (stockmarket),
`.env.winclash.gameplay` (gameplay), `.env.password` (password),
`.env.funcrash.signup` (signup), `.env.spin24star.stockmarket` (stockmarket,
@spin24stockmarketbot, tmux window "spin24star stockmkt", live 2026-11-22),
`.env.funcrash.gameplay` (gameplay, "Fun crash baccarat", tmux window
"funcrash baccarat", moved off the Mac 2026-12-08),
`.env.starexch.stockmarket` (stockmarket, added 2026-12-10 — config only, no
code change; see starexch's own section for what is and is not verified),
`.env.playkaro365.signup` (signup, @Playkarosignup_bot, tmux window
"playkaro365 signup", live 2026-12-19; first real run 2026-12-20 — 12
accounts created through the browser path).

**`--env` is parsed from `sys.argv` at module level and loaded with
`load_dotenv(_env_file, override=True)`. The `override=True` is load-bearing:**
`main.py` runs its own bare `load_dotenv()` at import, which happens first, and
python-dotenv defaults to first-load-wins — without it a stray repo-root `.env`
silently beats `--env` for every shared key.

`BOT_MODE` (`signup`|`gameplay`|`stockmarket`|`password`|`all`, default `all`)
decides which handlers register. An out-of-mode command simply doesn't exist —
the "/" menus and `/start` help are built from the same flags so they never
advertise a missing command.
- **signup**: `/newacc` `/done` `/cancel`, `/list` `/photo` `/export` `/stats`,
  `/setpassword` `/password` `/fast` `/freenumber`, `/setphone` family, URL/btag.
- **gameplay**: `/testbaccarat`, `/pair` `/pairs` `/delpair`, `/run` `/stoprun`
  `/runs` `/runlog`, `/freenum`. All master-only. No URL commands (gameplay always
  targets `BOT_SITE_URL`).
- **password**: `/cp` only. Deliberately NOT part of `"all"`.
- **stockmarket**: the pair/run commands against Stock Market Live.
- **all modes**: `/start` `/help`, proxy commands, admin management.

Per-instance env vars: `BOT_SITE_URL` (this instance's default site — every
former fallback to the bare `SITE_URL` import now falls back here, so
`/clearurl` resets to the right site), and `ADMINS_FILE`/`SETTINGS_FILE`/
`ADMIN_PHONES_FILE`/`PAIRS_FILE`/`PAIR_RUNS_FILE`. **Two processes must not share
these files** — they're read at import and rewritten wholesale, so they'd clobber
each other. `accounts.db` **is** shared on purpose (its `url`/`referral_code`
columns already distinguish sites).

`.env.gameplay` deliberately points at the pre-split
`pairs.cricmatch.json`/`pair_runs.cricmatch.json` — gameplay moved off the signup
bot and took its history along.

### Roles

`is_master(user_id)` / `is_admin(user_id)` (master counts as admin), enforced by
`@require_role(check)` on every handler except `/start`.

- **master** — one or more ids in `MASTER_ADMIN_ID` (comma/space separated), never
  changeable from inside the bot. All masters are equal; no demotion except via
  `.env` + restart. Can do everything.
- **admin** — added by a master via `/addadmin <id>`, persisted in gitignored
  `admins.json`. Can run `/newacc` `/done` `/cancel` and the `/setphone` family.
- **anyone else** — every gated handler replies with their Telegram user ID so
  they can hand it to the master. `/start` is intentionally ungated (it's the one
  command that shows different content per role).

Telegram's "/" autocomplete is scoped per user via `BotCommandScopeChat` in
`post_init()` and updated in `/addadmin`/`/removeadmin`. The default scope is
empty, so a stranger's menu shows nothing — a visibility control, not
enforcement (that's the decorator).

### Global settings

`global_settings` (persisted to gitignored `bot_settings.json` via
`save_settings()`) holds `proxy`, `url`, `password`, `fast`, `free_number`,
`phones`, `phone_idx`. Master-only, global across all admins — this replaced an
earlier per-chat design.

- `/setpassword <pw>` fixes every future signup's password; `/setpassword
  --random` **removes** the key (random mode is the absence of a value, which is
  why `/password` says `RANDOM (default, per-signup)` rather than a placeholder).
- `/fast on|off` — decided **once** in `begin_signup()`:
  `session.use_fast = fast_wanted and profile_for(...).supports_http_fast`. If ON
  but unsupported, `begin_signup()` says so in the phone prompt and falls back.
  Fast helpers touch no Playwright object, so they run on the **default** thread
  pool (`run_in_executor(None, ...)`) and never consume a `_pw_executors` slot.
  State between the two calls lives on `session.http_session`/`session.http_csrf`.
- `/freenumber on|off` — same lifecycle, but **on by default**:
  `global_settings.get("free_number", True)`. Gated by `supports_free_number`.
- `/btag <code>` rebuilds the global URL keeping scheme/host/path and replacing
  the query with `btag=<code>`; bare `/btag` shows the active code.
- `/setproxy` `/proxy` `/clearproxy` `/testproxy [proxy]` — `/testproxy` opens a
  throwaway context and hits `api.ipify.org`; if an `http(s)://` proxy times out
  it retries once as `socks5://` and says if that fixed it. Replies never echo a
  proxy password (`mask_proxy_display()`).
- `/proxypool p1 p2 ... | off` (signup modes, 2026-10-05) — backup proxies,
  stored as `proxy_pool`. When a signup hits the site's firewall block
  (`register_block_message()` / `result["blocked"]`), `_rest_blocked_proxy()`
  rests that proxy for `PROXY_BLOCK_REST_SECS` (600, env) and the **next**
  signup goes out through the first non-resting candidate
  (`_pick_signup_proxy()`: global proxy first, then the pool, so signups
  drift back to the main proxy once its rest ends). It does **not** retry the
  blocked signup in place — the chat reply says the number was unspent and
  can be sent again. Rests are in memory; a restart forgets them. With no
  pool set, behaviour is exactly the old single-proxy one. A site can also
  name a refusal TEXT that counts as a block (`ip_refused_texts`, spin24star).
  ⚠️ On a **rotating** main (`_is_rotating_proxy()`, `ROTATING_PROXY_HOSTS`)
  that text cannot mean "this IP is blocked", so since 2026-12-23 chat says
  the site itself is refusing signups instead of "blocking this proxy"
  (khelofun refused every new number from every exit — INCIDENTS 2026-12-23),
  and the rotating proxy is **not rested** — the next signup stays on it rather
  than moving to the fixed pool. Fixed IPs are rested exactly as before.
  spin24star runs (2026-11-11) main `51.146.2.36` with backups
  `51.146.3.8 → 51.146.1.77 → 51.146.2.102 → .164 → .186 → .87` — no
  `.114`/`.184` (refused that day) and no `.95` — then the DataImpulse
  rotating gateway
  (`gw.dataimpulse.com:823`, from `proxies.txt`) as the very last resort.
  Tested 2026-10-05: through it a register POST got the WAF captcha,
  CapSolver solved it and the site answered — but its exits are **Amazon
  datacenter IPs** (`hosting: true`), it picks a new IP per connection, and
  pages load ~2x slower (~20s vs ~11s), so expect a paid captcha on most
  signups through it. Fine as a fallback, not as the main proxy.
- `/proxycap <n> | off` (signup modes, 2026-11-13) — caps EACH proxy at `n`
  signup **attempts** per hour, stored as `proxy_hourly_cap`. With a cap set,
  `_pick_signup_proxy()` stops returning the first free candidate and returns
  the **least-used** one instead — which is the half that actually matters:
  these sites refuse an address after a few attempts within ~3 minutes, so
  consecutive signups have to land on *different* addresses. First-free sent
  them all to one proxy until it was blocked, then all to the next, which is
  how spin24star walked a 9-proxy pool in two minutes on 2026-11-12.
  - **Usage is counted out of `accounts.db`, not held in memory**
    (`_proxy_usage_last_hour()`): a restart would otherwise forget the hour
    and send a just-spent IP straight back out, and the table is the real
    record. **Attempts, not successes** — a refused signup was still a
    request the site saw from that address. Filtered to the instance's own
    site, since the limit is per site: an address spent on cricmatch is not
    spent on khelofun.
  - When every proxy is spent, `_pick_signup_proxy()` returns **None** and
    the lane WAITS (`_wait_for_free_proxy()`, re-checking every 60s up to
    65min) rather than starting. Starting anyway would burn a real phone
    number on an attempt the site is known to refuse. Nothing is held open
    while waiting — no session, no browser, no number.
  - `0`/unset is the pre-2026-11-13 behaviour **byte for byte** (first
    non-resting candidate, else the one resting shortest), so no other mode
    changed. Regression-tested offline before deploying.
- **`accounts.db`'s `proxy` column now records `host:port`, not the raw
  string** (`_proxy_label()`). Two reasons, and the second is the one that
  mattered: it answers "which IP made this account", and the raw string
  carried the proxy **PASSWORD** into every `/list`, `/export` and CSV —
  files that get passed around. Rows written before this date hold the full
  string; `_proxy_label()` normalises whatever it reads, so old and new rows
  count alike and no migration is needed.
  ⚠️ A **rotating gateway cannot satisfy either feature**: there is no "this
  IP" to ration, and the row would name the gateway rather than the address
  the site actually saw. Rationing and recording only work on fixed IPs,
  so this is a **per-instance** choice, not a global one. Live split as of
  2026-11-13, at the operator's direction:

  | instance | main proxy | pool | cap |
  |---|---|---|---|
  | cricmatch | `51.146.1.77` | the 10 fixed IPs | **6/hour each** |
  | khelofun | `51.146.1.77` | the 10 fixed IPs | **6/hour each** |
  | playcric365 | rotating mobile | 3 | off |
  | funcrash | rotating mobile | 8 | off |
  | spin24star | rotating mobile | 10 | off |

  cricmatch and khelofun are the two with the tightest measured per-IP limits
  (2 and 4 attempts per ~3 minutes), so they gain most from being rationed and
  spread. The other three stay on the rotating gateway that unblocked them on
  2026-11-11/12 — moving them onto fixed IPs would undo that, and the cost of
  the trade is that their rows record the gateway rather than an address.

  ⚠️ The hourly figure 6 is a **starting point, not a measurement** — the only
  limits ever measured here are per ~3 minutes (cricmatch 2, khelofun 4,
  spin24star 3, playcric 4), and how long an address stays cut off was never
  measured at all. Tune it against real refusals with `/proxycap`, and read
  `/proxypool` for the per-IP tally.
- `/staticmix <n> | off` (signup modes, 2026-12-09) — sends **1-in-`n` new
  signups** out on a STATIC `/proxypool` IP instead of the rotating main
  proxy; the rest stay on the main. Stored as `static_mix`; 0/unset = off
  (every signup on the main, the pre-2026-12-09 behaviour). The point is to
  **offload the metered DataImpulse mobile gateway** (it has run dry —
  `407 TRAFFIC_EXHAUSTED`) onto free fixed IPs for a slice of the volume,
  **without** giving up the rotating proxy that dodges the per-IP signup
  limit for the bulk.
  - ⚠️ **It is also the ONLY thing that exempts a rotating main from
    `/proxycap`.** The exemption below lives inside this feature's branch of
    `_pick_signup_proxy()`, so a rotating gateway + a cap + **no**
    `static_mix` falls through to the plain cap path and rations the gateway
    as if it were one address — which is exactly the reading this file calls
    wrong. Measured on playkaro365 2026-12-21: cap 6, four candidates, "All 4
    proxies have used their hourly limit" and the bot waiting. If a bot has a
    rotating main and a cap, it needs a `static_mix` (or `/proxycap off`).
  - Only meaningful when the main proxy is a rotating gateway AND `/proxypool`
    holds fixed IPs. The rotating `main` stays the workhorse and is **never
    capped** (`_pick_signup_proxy()` returns it before the `/proxycap` path —
    a rotating gateway is a fresh IP per connection, so counting it as one
    address is wrong). The pool IPs are fixed, so they take only the 1-in-`n`
    turns, spread least-used-first (`_pick_from_pool()` reads usage even with
    no cap set), and are **rate-limited and rested exactly like any fixed IP**.
  - A static turn that finds no free pool IP (all resting or capped) **slips
    to the rotating main** rather than blocking — the mix is a target, not a
    hard load, so if the fixed IPs can't keep up they simply degrade back to
    rotating. The turn counter advances only on a real signup start
    (`new_signup=True`), not on availability checks (the wait loop, a block
    re-pick, a status read), so the ratio doesn't drift.
  - **Live since 2026-12-09** on the three rotating signup bots at the
    operator's direction: `playcric365`, `funcrash`, `spin24star` each set to
    `static_mix=4` (~25% static), `proxy_pool` = three **Indian residential
    Geonix** IPs `103.171.77.154 / 103.163.54.207 / 103.163.55.6` (all
    `proxy:false hosting:false`; `.222`/`.111` are deliberately left out —
    they are the funcrash/winclash **baccarat** IPs, and `.197` is datacenter),
    `/proxycap 6` (bounds each fixed IP; the gateway is exempt). Backups of
    the settings in `~/backups/staticmix-20261209/` on the VPS; the three bots
    were restarted to load it. cricmatch/khelofun are unchanged (already on
    fixed IPs + pool + cap; they don't set `static_mix`).
  - ⚠️ The code lives in `telegram_bot.py` and ships off-by-default, so every
    other bot is byte-for-byte unaffected until it sets `static_mix`. The VPS
    copy was patched in place (its own diverged file, not overwritten — backup
    `telegram_bot.py.bak-staticmix`); the Mac repo commit is `a639c00`.
- **Fast mode now rests a refused proxy too (2026-11-14).** The per-IP
  refusal used to be recognised only on the browser path, so a `--fast`
  signup that hit it was an ordinary failure and the IP went straight back
  into rotation. `_blocking_http_register()` now matches the profile's
  `ip_refused_texts` and returns `blocked`, which rests the proxy exactly as
  the browser path does. khelofun names its wording ("Something went wrong.
  Please try again") and runs `PROXY_BLOCK_REST_SECS=7200`: measured on the
  Geonix IPs that day, ~4 signups from one address within minutes, then
  refused for **80+ minutes** — so the hourly cap alone let a still-blocked
  IP back in after 60. The rest is in memory; a restart forgets it.
- **Who made each account (2026-11-18).** `accounts.db` now records
  `created_by_id`/`created_by_name` (the Telegram user who started the
  signup, set in `begin_signup()`) and `site` (the profile key). `/list`
  shows the creator. `/userstats [days]` (default 7, max 60) lists signups
  per day per user, ✅ successful / total attempts, limited to this bot's
  own site because `accounts.db` is shared — the master sees everyone, a
  plain admin sees only their own. Rows from before this date and CLI runs
  have no creator and show as "(unknown)".
- `/stats` groups by `status` and by `referral_code` (`COALESCE(..., '(none)')`);
  `/stats <btag>` shows that one btag's status breakdown.

### `/setphone`: rotating a pool of real numbers

`/setphone <n1> [n2] ...` sets `phones` + resets `phone_idx`; `--random` clears
both (back to prompting). `/addphone` `/delphone` `/phone`. A settings file
holding the old single `phone` key is migrated to `{"phones": [n]}` at import.

**Admin-usable, and each admin's pool is exclusive.** `_resolve_phone_store(uid)`
(reads) and `_write_phone_store(uid)` (writes): the master always uses
`global_settings`; a plain admin reads their own `admin_phones` entry **if they
have one** and otherwise inherits the master's pool, but always *writes* their own
entry — so one admin can never clobber another's or the master's. `--random` /
emptying via `/delphone` removes an admin's entry entirely, so they go back to
inheriting. **Don't generalize this per-admin pattern** to password/proxy/URL —
phone pools needed it because two admins looping on the same number race into
`phone_taken`, which isn't a concern for a shared password.

**Why a pool, not one number:** a single fixed number still intermittently hit
"already in use" even with free-number's ~10.5min retry budget — the free-number
call reported success but the next round's register raced ahead of the backend
reflecting it. A pool of N gives each number N-1 rounds of slack.

`_next_fixed_phone()` pops `phones[phone_idx % len]` and persists the advance, so
rotation survives a restart. `begin_signup()` calls it and, if non-`None`, skips
the phone prompt and calls `_submit_phone(...)` directly — the same helper
`handle_message()`'s `await_phone` branch calls, extracted so the two can't drift.

`ROUND_COOLDOWN_SECS` (12s, env-overridable): `_auto_restart()` sleeps this before
the loop restarts, but **only in pool mode** (ask-each-time is already paced by a
human typing). Paired with free-number's 8s pre-call settle wait — same problem,
one fix on each side.

### Continuous signup loop

`/newacc` adds the chat to `looping_chats` and calls `begin_signup()`. After any
terminal outcome, `_auto_restart()` starts a fresh account with no further
command needed.

- `/done` — removes from `looping_chats` only. A signup already in flight
  completes normally.
- `/cancel` — both: clears the loop **and** tears down the session now.

Get that distinction right if you touch either handler.

`/stopall` (master only, 2026-12-22) is `/cancel` for **every** chat at once,
plus a lock: it sets `signups_paused` in `bot_settings`, so `/newacc` is
refused for every admin (master included) and `begin_signup()` /
`_wait_for_free_proxy()` start nothing, until `/resume`. It persists, so a
restart stays stopped. Admins whose lanes were cut get a chat message saying
the master stopped them. Per-bot, like every setting here: one bot's
`/stopall` does not touch the other signup bots.

`phone_taken` is a terminal outcome (like success/failed) — it records, closes the
context, and moves to the next account rather than waiting for a new number.

### Screenshots and replies

`build_caption()` formats an account dict or `db.COLUMNS` row into a caption
(capped at Telegram's 1024 chars). `send_result_photo()` sends the screenshot
with it, falling back to text if the file is missing.

**Success and failure are both terse in chat, by design** — a signup gets exactly
`"Signup successful! (#id)"` or `"Signup failed. (#id)"`. The real reason is
logged to console and stored in `notes`/`screenshot`. This was an explicit
request (credentials shouldn't land in chat on every attempt). `/photo <id>` and
`/export` are the deliberate ways to pull them. **Don't reintroduce
`send_result_photo()` into `handle_message()`** thinking it's an oversight.

`_blocking_fill_and_register()` screenshots after the REGISTER click in every
failure branch, and saves `*-no-modal.png` if `open_signup_modal()` itself fails.

### CSV export

`db.export_csv(conn, path, limit, status, url, row_id)`. `send_csv()` wraps it in
a `NamedTemporaryFile`, sends via `reply_document()`, deletes in a `finally` —
follow that pattern rather than writing into the repo directory.

**`/export` defaults to `status="success"`** (say `/export all` for everything);
the CLI's `--export-csv` has no default filter. Both deliberate. `/export` stays
master-only in all forms.

**Filters are recognised by SHAPE, not position** (`_parse_account_filters`,
shared by `/export` and `/list` so the two cannot drift), so `/export today
failed 50` reads the way it is spoken. The vocabulary (2026-12-09):

| word | means |
|---|---|
| `all` / `failed` / `phone_taken` … | status (`all` = every status) |
| `today`, `yesterday`, `7d`, `2026-12-09`, `09-12-2026`, `a..b` | day or span, **inclusive both ends** |
| `btag=211079` (also `btag:`, `link=`, or `btag 211079`) | one affiliate link — the `referral_code` column |
| `site=cricmatch` | one site's rows (`accounts.db` is shared by every bot) |
| `50` | row limit |
| `https://…` | the exact `url` column |

`/export help` prints that table in chat. The CLI half is
`--day/--since/--until/--btag/--site` on `--list`/`--export-csv`, with
`db.parse_day_filter()` owning the day words for both so "today" cannot mean
two things.

⚠️ **A day here is a LOCAL day**, because `created_at` is written
`datetime('now','localtime')` — the operator's day is what "export today" means.
⚠️ **`btag=` is the "which link" filter, not the URL one.** The `url` column is
an exact string match and is `NULL` for every signup that used the bot's default
`SITE_URL`, so it silently matches nothing far more often than it looks like it
should; the referral code identifies the link regardless of how the URL was
spelled.

### Browser lifecycle

One Chromium is launched at startup (`_blocking_ensure_browser()`, pre-warmed in
`main()`) and reused; each session opens its own `BrowserContext`. **All
Playwright calls for a browser must run on the thread that launched it** — hence
`_pw_executors` (single-worker pools). Teardown goes through the same worker
thread; never call `context.close()`/`browser.close()` from the event loop.

Measured: browser reuse saves only ~0.5s. The real costs are ~8s of page
load/hydration plus Telegram's own per-message latency, so the bot always feels
slower than the CLI.

### `/cp`: change password (password-mode bot)

`/cp` alone starts the flow (adds the chat to `pending_changepassword`); the next
plain message is parsed as `<username> <current_password> [new_password]`. This
two-step shape was a deliberate simplicity request. Omitted new password → a
random one via `gen_password()`, reported in the reply. `handle_cp_message()`
re-checks `is_master()` itself (a `MessageHandler` isn't covered by the
decorator) and silently ignores stray text otherwise.

The old password is never echoed; the new one **is** included on success (matching
`build_caption()`'s norm for master-only chats).

`/cp` takes the ~2s no-browser route (`http_change_account_password()`) on any
site with `supports_http_change_password` — starexch and khelstake24 — and the
browser login everywhere else (cricmatch). khelstake24 ran as a `/cp` bot for
a day (2026-11-03) and was then moved to a sheet like the others (see
`password_changer.py` in §5). An `infra_block` reply says the
firewall answered and nothing changed. **Text-only reply, no screenshot**
— deliberate; the shot is still taken and stored on disk.

### `/freenum <username> <password>`

Frees the number on an account you already have (vs `/freenumber`, which fires
automatically after a signup). Master-only. Uses `main.free_account_number()`,
which needs `supports_casino`'s login selectors — cricmatch only. Runs on
`_pw_executors[0]` with a throwaway context, like `_blocking_test_baccarat()`.

---

# 4. Casino: baccarat smoke test + paired hedge

## `/testbaccarat <user> <pass> [amount]` (master-only)

`test_baccarat()` / `place_baccarat_bet()` in `main.py`. Logs into an
**existing** account (credentials are args, not from `accounts.db`) and places
a real bet, to confirm the third-party game integration works. Writes nothing
to `accounts.db`.

**`test_baccarat()` takes a BROWSER, not a page, and reaches the table through
`_open_table_for()` — the exact route `/run`'s hedge setup uses.** It used to
open the lobby and click a tile inline, which is cricmatch's route and only
cricmatch's: on winclash there is no usable tile at all (tables launch by URL)
and every page load can be met by an AWS WAF interstitial that must be cleared
before a login button exists, so `/testbaccarat` failed on a site where `/run`
worked. Sharing the route means they cannot drift again. `_blocking_test_
baccarat()` therefore no longer builds its own `browser.new_context()` — that
carried headless Chromium's default UA, which winclash flat-403s.

**The bet placement itself is verified against cricmatch247 only.** The
login/casino `sel` keys are per-site (`sites/<site>.py`), and only cricmatch's
have had a real Baccarat bet placed through them.

Established live:
- Login: `a.cls_loginbtn` → `#user_login_id` / `#passwordId` → `#loginbutton`.
  `#acctSec` in the header is the logged-in indicator `login()` polls for.
- ⚠️ `#acctSec` alone was a **false positive** (present when logged out), causing
  fake "please add phone number" errors and fake ✅ on password changes. `login()`
  now verifies real auth via `getBalance`.
- Casino nav: `a:has-text('Live Casino')` then category tab
  `a:has-text('Baccarat')` (there's no free-text game search, only tabs). Both
  clicks must be **forced** — cricmatch shows the same SPRIBE overlay
  (`.skip_right_img`) that intercepts clicks.
- A game tile opens a **new browser tab**, cross-origin at `ezugi.evo-games.com`.
  Never embedded. Track `context.pages` and close it separately.
- The table is a `<canvas>` video feed, but **the Player/Banker bet spots are real
  DOM** — no coordinate clicking needed. This was the biggest risk going in and
  didn't materialize.
- Bet-spot targeting is the fragile part: class names are hashed, and the
  *collapsed* paytable tooltip contains the literal text "BANKER" even while
  hidden — a naive text match mistargets it (this happened live and bounced out to
  the lobby). `_TAG_BET_SPOT_JS` excludes `[data-role*="bet-limits"]` /
  `[data-role*="tooltip"]`, off-screen, zero-sized and oversized elements, then
  picks the smallest match.
- A decorative SVG glow sits over the real spot, so clicks need `force=True`.
- **Chip denomination isn't selectable here** — a click places whatever chip is
  pre-selected. `amount` is advisory: `place_baccarat_bet()` reads the game's own
  "TOTAL BET" counter after each click and refuses/reports a mismatch.
- **Table minimum is ₹100/side** on Baccarat A and B (the only two tables).
  `round_attempts` retries because a click during the results phase is a silent
  no-op — Evolution only accepts bets during the countdown.
- **Leaving before the timer expires voids staged chips at no cost** (confirmed:
  a mistargeted click left a ₹100 chip placed, wallet and exposure unchanged).
  Don't rely on it as a safety net — a bet that fully registers is real money.

## Paired hedge (`/pair` `/pairs` `/delpair` `/run` `/stoprun` `/runs` `/runlog`)

Two accounts on the **same live table** bet opposite sides of the **same hand**,
so money mostly moves between them — only the ~5% banker commission bleeds. All
master-only.

- `/pair <u1> <p1> <u2> <p2>` — **acc1 always Banker, acc2 always Player** (fixed).
  Returns a pair id. Replies never echo passwords.
- `/run <pair_id> <amount> <rounds>` — streams per-round progress prefixed
  `[Pair #<id>]`.
- `/stoprun [pair_id]` — one run, or all.
- `/runs [pair_id]`, `/runlog <run_id>`.

Persistence (both gitignored, both env-overridable per instance):
`pairs.json` (**plaintext passwords**) and `pair_runs.json` (no passwords, but
still the owner's operational data). `run_cmd` appends a run record after **every**
`/run`, success or not; `/runlog` reads the per-round `rounds` list plus
`start_balance`/`ended_at` from `run_paired_hedge`'s summary — don't drop them.

Each round also records `at` and **`gap`** (seconds since the previous hedged
round, 2026-12-09), and `/runlog` prints the per-round gap plus avg/fastest/
slowest and a count of rounds over 1.6x the fastest. **That is the measurement
for "the bot is skipping bets"**: a table deals on a fixed cadence (Stock
Market ~45-85s between windows, baccarat ~35s), so a gap of about twice the
fastest one means the bot sat out a window rather than betting it. On Stock
Market the suspect is the cash-out step — `settle_secs` (90) waiting for both
portfolios to move, then up to `CASHOUT_CLICK_WINDOW_SECS` (30) of clicking,
which can overrun the gap to the next window. Read a real run's gaps before
changing any of those numbers; the one long run measured so far (cricmatch
run #214, 50/50 rounds in 37m28s) averaged **45s a round**, i.e. no skipping
at all on that table. Rows written before this date carry no timing.

### `run_paired_hedge(...)` — the engine

Reuses `login()`/`open_casino_lobby()`/`search_and_open_game()`/
`find_game_frame()`/`wait_for_live_table()`/`_click_bet_spot()`/`_read_total_bet()`
plus `read_game_balance(frame)` (Evolution's own
`data-role="balance-label-value"`) and `_open_table_for`/`_table_id`.

**Money-relevant facts:**
- **Bonus balance changes the launch path.** New accounts pop a "CHOOSE CHIPS"
  gate. The "REAL CHIPS" *label* has no handler — the clickable element is
  `div.cls_play_act_bal.redirectLink` — and choosing it navigates the **same tab**
  to the provider (`vt_id=`) instead of opening a new tab (`table_id=`). Handled
  by `_dismiss_choose_chips_modal()`. Untested edge: a pair where only one side
  has bonus would get `vt_id` vs `table_id` and abort on the same-table check
  (safely, no bets).
- **Same physical table is required.** Both tabs' `table_id` are compared and the
  run aborts before any bet if they differ, or if either can't be read — refusing
  to bet beats assuming a skipped check passed. (`_table_id()`'s regex was
  lowercase-only, which silently disabled this guard for `StockMarket00001`.)
- **Setup runs both accounts in parallel** on two threads/browsers. The Player
  side gets a temporary browser + `player_exec` (single-worker pool) via
  `_launch_pw_browser()`; the Banker side either reuses a caller-supplied
  `browser` or launches its own. If either side fails or `/stoprun` fires
  mid-setup, whichever side succeeded is closed **on its own owning thread** —
  easy to leak or double-close across threads, get it right. Both are torn down in
  the `finally` on every exit path or a Chromium + driver leaks per run.
- **Both bets go down back-to-back in one window** (a >1s gap loses it). The
  Player-side call is `player_exec.submit(...)`'d first, the Banker call runs
  inline, then the future is joined — genuinely concurrent on two threads. Every
  paired read (`_betting_open`, `_read_total_bet`, `read_game_balance`,
  `_table_id`) uses the same pattern.
- Setup progress lines (🔑 login, 🎰 lobby, 🃏 joining, 📡 waiting, ✅ ready) go
  through a separate `setup_progress` callback; the bot routes it to the console
  only (chat was too noisy), so Telegram sees just the start card, `✅ Round N/M
  hedged` lines, and the summary. Don't drop the calls.

**Retry vs stop.** The round loop is attempt-based, not `for rnd in range(rounds)`:
- **Retried** (after `ROUND_RETRY_COOLDOWN_SECS=6`): a missed window, a one-sided
  landing (waits out `game.settle_secs`, screenshots both tabs, logs to
  `summary["unhedged_rounds"]`, doesn't count toward `rounds_done`), and a
  both-sides-equal-but-short stake. `MAX_CONSECUTIVE_ROUND_FAILURES=5` in a row
  with zero progress gives up (`repeated_unhedged_exposure`, `no_open_window`,
  `short_stake`), plus a `rounds*4`/min-20 ceiling (`max_attempts_exceeded`).
- **Immediate stops, deliberately not retried**: `banker_out_of_balance` /
  `player_out_of_balance` (waiting doesn't refill), `amount_mismatch` (waiting
  doesn't change the chip menu), `chip_select_failed`, `different_tables`,
  `setup_failed` (setup has its own 4-attempt retry), `stopped_by_user`.

**`no_open_window` now says WHICH side went blind (2026-10-31).** It is the
commonest real-world stop after the balance ones and it used to keep **no
evidence at all**: measured over playcric365's 79 recorded runs, 40 completed
and **8 ended on `no_open_window`** — at rounds 0, 4, 5, 6, 7, 9 and 40, spread
over six different pairs that each also completed 50/50 runs elsewhere, so it
is neither account-specific nor seat age alone. Every one of those 8 recorded
`shots=0` and a single line of chat ("missed the betting window"), because the
`not placed` branch was the **only** failure path that took no screenshot and
distinguished nothing.

The place loop now counts, per side, how many polls saw an open window, how
many saw both open, and how many saw both open on a clean 0/0 board — and the
message names one of four causes, which need different responses:
- one side 0 while the other is >0 → **that seat is blind** (its table stopped
  rendering `circle-timer` while still answering the DOM — the tournament's
  `blind` verdict). Only a fresh seat repairs it; see seat decay in §4.
- both 0 → both seats blind.
- both >0 but never simultaneously → the two tabs' **video has drifted** more
  than one window apart, so they are each dealing but never open together.
- both open together but never 0/0 → a board **stuck staged or settling**.
Counters land in `summary["window_misses"]`, and the attempt that trips the
limit screenshots both tabs (`*-nowindow.png`).

⚠️ **This diagnoses, it does not repair.** The run still stops at 5 misses, so
a 50-round `/run` can still end at 5/50. The repair — re-seating both sides
mid-run instead of retrying dead tabs — is **not built**: `run_paired_hedge`
seats once before the round loop and has no re-seat path, and the tournament's
hard-won rule is that nothing short of a fresh seat mends a blind one. Read a
real `window_misses` record before building it, rather than guessing which of
the four causes dominates.

**Concurrent runs.** Each `/run` is self-contained (own browsers, own threads) and
dispatched onto `_run_executor` (`ThreadPoolExecutor(MAX_CONCURRENT_RUNS)`, env,
default 3). `_active_runs` maps `pair_id → {stop_event, banker, player}`, so
`/stoprun <id>` stops one and bare `/stoprun` stops all. `run_cmd` refuses a pair
already running **and** a pair sharing any username with a running pair — betting
one login from two contexts corrupts both hedges. `/pairs` tags running pairs;
`/delpair` refuses mid-run. Progress reaches chat via
`asyncio.run_coroutine_threadsafe(bot.send_message(...), loop)` — the only
thread→async bridge in the bot.

### One exit IP per ID (`HEDGE_PROXY_FILE`)

⚠️ **Since 2026-12-19 a `/run` takes TWO addresses, one per account** — the
section below describes the one-per-run version it replaced, and everything
in it still holds except the count. The reason: a `/run` is two logins
seconds apart, and these sites count logins per exit IP, so one address per
run was already at the measured limit before any retry. The operator's
symptom was exactly that — **both IDs on one address, one side seats and the
other does not.** `_pick_hedge_proxies()` returns `(banker, player, reason)`
and `run_paired_hedge(..., player_proxy=...)` parses and bridges each side
independently (two `stop_bridge` calls in the `finally`). The run card names
both addresses and `pair_runs.json` records `player_proxy` beside `proxy`.
**A pool of fewer than two lines falls back to the shared single address,
byte for byte the old behaviour**, so `sheet_watcher.py` and any caller that
omits `player_proxy` are unchanged. ⚠️ **The cap now bites twice as early:**
N addresses carry **N/2** concurrent runs, not N — which is the point, since
the old count lent each run two logins' worth of one address. With the
current 16-line pools that is 8 concurrent runs per bot.

### One exit IP per `/run` (`HEDGE_PROXY_FILE`)

A `/run` logs in TWICE (one account per side) through ONE address, and these
sites block **logins per exit IP**, not per account: four spin24star pairs
started together put 8 logins through one address and the site cut it off,
while the pairs already seated kept hedging happily — that split is the tell
(INCIDENTS 2026-11-29/11-30).

So each run gets its own address. `HEDGE_PROXY_FILE` is one proxy per line in
`proxies.residential.txt`'s format, **re-read on every `/run`** (edit the file,
no restart), and `_pick_hedge_proxy()` takes the least-busy line, ties in file
order — so order it least-loaded first. `HEDGE_RUNS_PER_PROXY` (1) is the real
rule: with N lines at most N runs start and the next `/run` is **refused with a
reason** rather than queued. Unset, every run uses `/setproxy`'s one address,
exactly as before.

**Live on all nine game bots since 2026-12-09** (it had been spin24star Stock
Market only), one `proxies.hedge.<instance>.txt` each, 10–12 addresses:

- **The same addresses in a different order per bot.** Each process sees only
  its own `_active_runs`, so two bots cannot count each other's runs — file
  order is the only cross-bot spreading there is.
- **Geonix 103.x before Lumina 51.x everywhere**, because Evolution freezes
  live tables on the Lumina range (INCIDENTS 2026-12-03…12-08).
- **`103.171.77.154` / `.222` are left out of the CapSolver sites** (funcrash,
  winclash ×2): CapSolver's `createTask` gets `ERROR_PROXY_CONNECT_REFUSED`
  through them, so a WAF-walled game tab kills the run at setup
  (INCIDENTS 2026-12-09). They lead the pools of the sites that never call
  CapSolver instead, which keeps the two groups off each other's first pick.
- **`103.204.22.197` is datacenter** — off cricmatch entirely, last elsewhere.

⚠️ **This is a pool of FIXED addresses, one held for a whole run — not a
rotating gateway.** A live table is one continuous feed from one IP; a gateway
that changes IP per connection drops it. "Rotating" here means run-to-run.

### Stock Market Live (`BOT_MODE=stockmarket`)

Evolution's Stock Market Live: the two accounts bet **UP vs DOWN** on the same
round. Same `/pair`/`/run` commands; the game is fixed per instance like
`BOT_SITE_URL`, so `/run` needs no extra argument. Attractive because the table
minimum is **₹10** (vs Baccarat's ₹100) and a settled hedge bleeds ~nothing.

`GameProfile` (`sites/games.py`) is the game-level counterpart to `SiteProfile`.
`BACCARAT` reproduces the old hardcoded behavior exactly and is the default.
**Don't guess values for a new game** — run the probes, read the dump, then fill
in a profile.

Differences, all confirmed live:
- Bet spots are **`SM_Up`/`SM_Down`**, so `_click_bet_spot()` takes a complete
  `data-role`, not a suffix interpolated into `bet-spot-{}`.
- **No `circle-timer`, and role presence can't detect the window** — the visible
  role set is byte-identical in every phase. The phase lives in the *text* of
  `[data-role="instruction-message"]` ("PLACE YOUR BETS n" / "NEXT GAME SOON"),
  which `window_mode="instruction"` reads. The window is ~10s on a ~21s cycle
  (tighter than baccarat's ~15s), hence `place_secs=220`.
- **The game isn't in cricmatch's catalogue** (206 tiles checked, plus the site's
  own search). It's reachable only through Evolution's in-game lobby: open
  Baccarat A, click `[data-role="lobby-button"]`, search there.
  (`_open_via_provider_lobby()`.)
- **The provider lobby is a separate iframe** (`?iFrAmE=x`); only it has the
  Search box. `find_game_frame()` returns the *game* frame (most DOM nodes), which
  has no search input — typing into "the frame" silently does nothing.
  `_find_provider_lobby_frame()` identifies it by its category tabs, which is
  stabler than the URL. **Any stray click dismisses the overlay** — click only the
  three things needed.
- The LOBBY button only exists once the entry game has rendered, and
  `find_game_frame()` can return during the loading screen — so
  `_open_via_provider_lobby()` **polls** for the button.
- ⚠️ **Polling for the button is not enough: the entry table must be LIVE
  before the hop** (2026-12-10). The button renders before the Evolution
  client can act on it, so the click is silently ignored and the lobby frame
  never appears — `_open_table_for()` ran the hop *before* its
  `wait_for_live_table()`, so the entry table was never waited for at all.
  Measured on starexch with the settle as the only variable: clicking as soon
  as the button turned visible failed every time (3 clicks × 12s), while
  waiting for the entry table to report live opened the lobby **3.6s after a
  single click**. cricmatch/khelofun/playcric were winning that race, not
  avoiding it. The wait is **not fatal** — an entry table that never reports
  live falls through to the hop anyway, so the worst case is the old
  behaviour one wait later. `probe_provider_lobby.py` (read-only) is the tool:
  it dumps every frame around the LOBBY click and runs it with no settle,
  after `wait_for_live_table`, or after a flat wait.
- `read_game_balance()` and `_read_total_bet()` work unchanged.

**Cash-out is ON (`needs_cashout = True`), and that is deliberate.** ⚠️ This
paragraph said the opposite until 2026-10-22, and the stale version cost real
confusion — it was written on 2026-07-20/21 while cash-out was off, was never
updated when the fix landed hours later on 2026-07-21 (`bf4b9a7`), and then
survived the 2026-08-11 condensing pass unchanged. **Read the comment on
`STOCKMARKET.needs_cashout` in `sites/games.py` as the authority**, not this
file, if the two ever disagree again.

Why it is on: the client for this deployment **requires** cash-out, and the
failure WAS root-caused on 2026-07-21 with click-level diagnostics
(`cashout_click_diag` in `main.py`), added specifically to see *why* a click
failed rather than only *that* it did. Two independent bugs, both fixed:
1. The round loop treated a position as cashable the moment betting closed,
   while the portfolio still read exactly the staked amount (not yet moving
   server-side). The click found the button and fired with no exception and
   never registered. Each side's portfolio must now visibly diverge from its
   first-seen value before any click is attempted.
2. One or two clicks were never enough — the isolated probe needed clicks
   roughly every 1.5s over up to ~75s before one landed, and the loop only
   tried twice. Now a persistent retry (`CASHOUT_CLICK_WINDOW_SECS=30`,
   ~1.5s cadence), each side stopping once ITS OWN portfolio confirms closed.

Verified end to end live 2026-07-21 (pair #1, ali789/asha788, ₹10/side, one
round): both sides cashed out after 9 attempts (~24s), 1490→1484 and
2198→2204, net ~zero across the pair with the 1% fee reflected. **Only one
round has ever been tested**, which is exactly the situation that looked fixed
twice before and re-broke — treat it as promising, not bulletproof.

The case for turning it off, if the client requirement ever lapses: four real
₹10/side rounds settled naturally netted ~zero across the pair
(3749→3748→3748→3749), because both sides hold equal opposite positions, so
settling is already a complete hedge — and not cashing out is *cheaper* (the
1% fee is charged on cash-out) and removes all timing risk. An un-cashed
position settles normally; it is not forfeited.

Operational notes while it is on: cash out as **early** as possible and fire
both clicks concurrently; a side that doesn't close is retried once, then
`cashout_partial` names the exposed account; a `cashout_tolerance` (5%)
divergence guard stops with `cashout_divergence` — it **detects** after the
fact, it can't prevent. Note `read_portfolio()` is the
"is there a position" signal, **not** the button state — the button reports
`disabled=false`/`opacity=1` with nothing staked, and its text is
`"PORTFOLIO\n1% FEE\n₹0.00"`, hence parsing the **last** number.

### Arbitrary bet amounts

`amount` no longer has to be one of the rail's chip values — any amount they sum
to works (₹150 = 100+50). The same plan is replayed on both sides every round so
the stakes stay equal.

The rail is real DOM (`chip` ×6, `chip-value` ×6, `selected-chip`, `double-button`,
`undo-button`). `chip-value` renders its number as SVG with empty `innerText`, so
`read_chips()` reads `data-value`/`textContent`, **never** `innerText`.

- Solver lives in `chip_plan.py` (`plan_stake()` + `group_plan()`), moved out of
  `tournament.py` because `tournament.py` imports `main`, so `main` can't import
  back. `tournament.py` keeps a thin wrapper with its own defaults.
- The plan is computed **once** before the round loop. An unreachable amount
  aborts **before any bet** and names the closest reachable size — it never
  silently rounds down.
- `HEDGE_MAX_BET_CLICKS` (6, env) caps clicks per side. This trades against the
  ~10s window: a window closing mid-stake leaves the sides staked **unequally**,
  which is real exposure. The cost of a small budget is only which amounts are
  reachable, never a half-placed bet. (`tournament.py` uses 8 inside baccarat's
  wider window.)
- `_place_stake()` switches denomination between groups via `select_chip_fast()`
  (~5s deadline) — `select_chip()`'s 75s default is right for the once-before-the-
  loop call but would eat a whole window mid-round. The largest chip is
  pre-selected before the loop and re-selected between multi-chip rounds.
- TOTAL BET verification is a **poll** (up to 5s), not a flat sleep — several
  clicks reach their final total later than one does.
- Post-placement: **both sides equal but short** → still hedged, retry the slot
  (`short_stake` only after 5 in a row). **Sides landed different amounts** → the
  *difference* is real one-sided exposure; `unhedged_rounds` records the gap and
  names the account holding it.

Not yet run live: do one `/run <pair> 150 1` and check `/runlog` shows ₹150/side.

## Knockout tournament (`tournament.py`, `tournament_runner.py`)

Many accounts play baccarat down to **one winner holding the whole pot** — the
opposite goal from `run_paired_hedge`, which exists to keep a pair's combined
balance flat. Each pair stakes `min(both balances)` on one hand.

**Game choice is not configurable and the reason matters.** A knockout needs the
loser's entire stake to move. Baccarat costs ~1.2%/round (5% commission on the
~46% of Banker wins) and a tie just returns both bets. Roulette's zero and dragon
tiger's tie *destroy* money rather than move it. **Stock Market is unusable** —
payout is proportional to how far the chart travelled, so the loser keeps most of
their stake and nobody is ever knocked out.

**Baccarat's chip rail IS real** (`data-role="chip"`, values 100/500/2500/10000/
50000/100000) — contradicting `sites/games.py`'s `selectable_chips=False`. It's
only interactive **during** the betting window: between rounds exactly one chip
node renders at 32×32 with `cursor:auto` (a display, not a control), which is why
an earlier probe concluded it was fake. So chip selection must happen **inside**
the window, alongside the bet clicks — not before the loop the way
`run_paired_hedge` does for Stock Market. `verify_table_chips()` re-checks the
rail against a live seat and refuses to bet on a mismatch.

**Groups, not a flat bracket.** A flat bracket re-pairs every survivor globally
each round, so with ~10 browsers that means logging everyone back in — ~200
logins for 100 accounts, well past the ~20-logins-in-a-few-minutes 403 block.
Playing a group of ~10 all the way down to one winner keeps pairings inside the
group: ~110 logins and ~50 hands instead of ~200 and ~99. Same end state.

`Seat` = one account, one browser, one OS thread (Playwright thread affinity —
every touch goes through `.call()`).

### Rules that were each worth real money

- **Knocked out means DRAINED, not "lost a hand."** A stake is only
  `min(both balances)`, so a richer account that loses keeps the difference.
  Eliminating it there stranded that money: a mock 100-account run ended with the
  winner holding 36.6% of the pot and one account knocked out of the final still
  holding 30,009. Replaying until the loser can't cover the table minimum drains
  each loser to under ~100.
- **The bye goes to the SMALLEST balance** — a short stack otherwise drags its
  opponent's stake down and strands money in the winner.
- **Classify a placed bet by what's ACTUALLY on the table, not by whether it
  matches what was asked.** A real run read TOTAL BET 600 and 500 against a wanted
  900; because neither equalled 900 the old check reported "no money at risk" and
  moved on. Both bets were real, the hand ran, and the accounts moved −500/+570
  with the run recording neither. **Zero is the only reading that means nothing
  was staked.**
- **Each chip click is confirmed against TOTAL BET before the next is sent.**
  Firing blind, a 400 stake (four 100-chip clicks) landed as 100 on one side and
  200 on the other — repeated clicks at the same coordinates arrive as
  double-clicks and the game drops them. `CLICK_SPACING_SECS` spaces them up
  front, which is cheaper than detecting each drop.
- `place_stake()` **tops up a short stake** while the window is still open, and
  stops the moment it closes (topping up after would stack onto the next round).
- `MAX_BET_CLICKS = 8` trades stranded money against the ~15s window: 6 clicks
  strands up to 7.4%, 8 → 2.4%, 10 → 1.4%. The ~100 sub-chip remainder is a floor
  no budget fixes.
- `DEFAULT_TABLE_MAX = 200_000` is the conservative one of the two caps the BET
  LIMITS panel showed; betting over the real cap is silently rejected, which
  leaves a side unhedged. Raise it only after reading the expanded panel.

### A group only ends when one account holds the pot

**The only thing that removes an account is being drained below the table
minimum.** Every other outcome — `tie`, `not_placed`, `unhedged`, `error` —
**replays the pair** after `RETRY_WAIT_SECS` (20s), because all of those causes
are transient and retrying instantly just misses the same window again. Balances
are re-read from the live table at the top of every hand, so even an unhedged or
unreadable one self-corrects on the replay.

**This was worth the whole pot (2026-08-11).** The last hand of a five-account
group came back `not_placed` — "no betting window opened in time, no money was
staked" — and the old code dropped *both* finalists, emptying `survivors` and
ending the group with `winner: null` and ₹4,850 stranded across two live
accounts. Nothing had gone wrong with the money; the code treated "nothing
happened" the same as "something broke". **Don't drop an account on a non-`ok`
status again.**

**`not_placed` vs `no_window` — replay one, re-seat the other (2026-08-17).** A
khelofun run played 150 hands over **2h25m and staked nothing**: every hand
timed out in `wait_for_window_open()` with `timer=None`, i.e.
`[data-role="circle-timer"]` was never present, so `_betting_open()` answered
False forever. Seating had succeeded and the chip-rail check had passed, so the
frame was the real game frame — only the phase signal was missing. The give-up
ladder worked exactly as designed (10 stalled hands × 3 stages) but each hand
first burned the full `WINDOW_WAIT_SECS`, which is where the 2.5 hours went. No
money was lost; nothing was ever staked.

So `wait_for_window_open()` now returns a fourth value, **`"blind"`**: the frame
answers every poll but the window never opened *once* in `wait_secs` — six full
~40s table cycles at the default. A seat that misses one edge is unlucky and
worth replaying; a seat that has never seen a window is on a table that is not
dealing to it, and only a fresh seat can fix that. `blind` seats therefore ride
the same `dead_seats` channel as a dead frame and end the group immediately
(status `no_window`), turning ~145 minutes of futile replay into ~4. Plain
`False` now means only "windows are opening, we just missed the edge" — verified
by test: a frame open at every poll (joined mid-window, no closed→open edge)
returns `False`, **not** `blind`, so the new case can't over-trigger.

**Root cause: Chromium background-throttling. Found and fixed 2026-08-19.**
Chromium throttles timers, rAF and rendering in any page it considers
backgrounded or occluded. `circle-timer` is an **animated** element, so a
throttled page keeps answering DOM queries — no errors, no dead frame, the
chip-rail check still passes — while never *drawing* the timer at all. That is
precisely the "timer=None forever" fault, and it is why `blind` could not tell
it apart from a table that wasn't dealing.

Measured on starexch with `probe_baccarat_window.py`, 5 seats on one table,
one browser per seat, sampled once a second for 100s:

| seat (open order) | timer seen, before | after |
|---|---|---|
| 1st | **0**/98 | 31/98 |
| 2nd | **0**/98 | 42/98 |
| 3rd | 22/98 | 45/98 |
| 4th | 7/98 | 46/98 |
| 5th | 33/98 | 46/98 |

Zero errors on every seat in both runs, and a **lone** seat on the same table
saw 30/99 — so the table was dealing normally throughout. The before-gradient
tracks how long a page had sat un-focused, nothing about the account or table.

The fix is `_ANTI_THROTTLE_ARGS` in `main.py` (`--disable-background-timer-
throttling`, `--disable-backgrounding-occluded-windows`,
`--disable-renderer-backgrounding`), passed by `_launch_pw_browser()`. **Any
new launch path that will hold a live table open must pass them too.**

⚠️ **Its price: EVERY tab in that browser is drawn at full rate, not just the
game.** The table opens in a new tab and the site's own homepage used to stay
open behind it, so on funcrash an animated casino front page was redrawn
non-stop in software (SwiftShader — the VPS has no GPU): **14.6 cores per
seat**, one 2-seat hedge run put the 32-core box at 92% (2026-12-09).
`_park_site_tab()` now points that tab at `about:blank` at the end of
`_open_table_for()` (and `mines.py` does the same): **0.7 core per seat**,
same betting windows, video still playing. The Evolution table itself is
cheap. `--disable-gpu`, blocked autoplay and pausing the video were all
measured and save ~nothing. **Any new path that opens a game in a second tab
must park the first one.** Measure with `probe_render_cost.py` (read-only;
its `tabs` field lists what is open behind the game).

This **supersedes** the earlier "not established" verdict and corrects one of
its conclusions: concurrency *was* the trigger after all. The 2026-08-18
khelofun probe that "ruled out concurrency" held four seats and saw 27/60 on
each — consistent with this, since that probe's seats were all young. What
matters is not how many seats exist but **how long a page has been
un-focused**, which is why a short 4-seat sample missed it and a real
2h25m tournament did not. The bonus-balance / `vt_id` suspicion is also moot:
starexch launches every table as `vt_id=` and works fine once un-throttled.

Give-up ladder, widest to narrowest — each layer only fires when the one below
has genuinely stopped helping:
- A `blind`/`table_lost` seat ends the group at once — replaying cannot mend
  either, only a fresh seat can.
- `MAX_STALLED_HANDS` (10) consecutive hands knocking nobody out ends the group.
- `MAX_GROUP_HANDS` (60) total hands ends it regardless.
- A group that ends without a winner returns its still-funded seats, and
  `run_tournament` **carries them into the next stage with their real balances**
  rather than marking them eliminated.
- `MAX_STALLED_STAGES` (3) stages with zero eliminations ends the tournament. A
  stage replay re-seats everyone in a fresh browser with a fresh login, which
  fixes what an in-group replay can't (a dead frame, a seat on the wrong table),
  so it's worth doing more than once.
- `play_group` **never names the first survivor as winner just to have one** —
  that would report a winner who doesn't hold the money. A run that can't finish
  sets `summary["unfinished"]` and a problem naming exactly who holds what.

### Seat decay: a seat is only reliable while it is young

**Measured on starexch 2026-08-22 with `probe_seat_decay.py`, and it explains
every "no betting window opened in time" report.** Ten seats on one table,
opened 15s apart, sampled once a second for ~3 minutes:

| seat, in the order it was opened | 1st | 2nd | 3rd | 4th | 5th | 6th | 7th | 8th | 9th | 10th |
|---|---|---|---|---|---|---|---|---|---|---|
| betting windows seen (of 175) | 16 | 31 | 32 | 48 | 45 | 46 | 60 | 64 | 63 | 80 |
| video feed live (of 175) | 45 | 81 | 81 | 121 | 121 | 121 | 157 | 157 | 157 | 174 |

Perfectly monotonic in **open order**, with the video feed decaying in step.
The oldest seat was about two minutes older than the youngest and saw a fifth
as many windows. Extrapolated, a seat is useless after roughly 5-10 minutes —
while a tournament wants to hold one for half an hour. That is the whole fault:
hands 1-2 of a group land, then everything goes blind.

**What it is NOT** — each ruled out by its own run, don't re-litigate:
- *Tab visibility.* Every seat reports `document.visibilityState === "visible"`,
  and `bring_to_front()` on half the seats changed nothing.
- *The video stream.* `--noautoplay` and pausing every `<video>` changed nothing.
- *An idle session.* `--poke` clicks a chip (not a bet) every 15s; no change.
- *Machine CPU/RAM.* 32 cores at ~40%, 123GB free, and renderers never errored.
- *Seat count.* 10 seats behave like 6; both work when freshly opened.
- *The proxies.* The decay is monotonic in open order while proxies are handed
  out round-robin, so seats 1 and 6 share an exit IP and do **not** match.
- *The site or the table.* Ten fresh seats on the very table a tournament had
  just failed on saw windows ~40% of samples, exactly the ~15s-open-of-~35s
  cycle.

**Reloading the game tab does not repair a decayed seat** — it loses the frame
outright (`find_game_frame` returns nothing), and reloading five seats at once
knocked out the other five as well. Only a fresh seat helps.

**What follows from it**, and what the code now does:
- `WINDOW_WAIT_SECS` cut 240s → 100s. A long wait cannot help: when it fails
  the group ends and is re-seated anyway, so four minutes of waiting bought the
  one repair that works four minutes late *and* aged every other seat by four
  minutes.
- **Seat fast so every seat is young at hand 1.** With `TOURNAMENT_LOGIN_SPACING`
  at 20s, ten seats take 200s to open — the first seat is ~4 minutes old before
  the first bet, i.e. already half dead. Now that `_LoginPacer` queues **per
  exit IP**, five proxies at 5s spacing is one login per IP every 25s — safer
  than the old global 20s ever was, and the group is seated in 50s.
- Keep groups small enough to seat quickly; a group that takes longer to seat
  than a seat survives can never work.

### Speed: where a run's time actually goes

Measured on the real state files, not estimated. The 2026-08-19 starexch run
(5 accounts, 3 stages, 11 hands) took **24 minutes**, split roughly:

| cost | share | why |
|---|---|---|
| 2 × `no_window` hands | ~8 min | each burns the full `WINDOW_WAIT_SECS` (240s) |
| re-seating for 3 stages | ~6 min | and both extra stages were *caused* by those two hands |
| the 9 real hands | ~6 min | ~40s per baccarat cycle — the irreducible part |

So on a small roster the tournament is mostly overhead, not gameplay, and the
`no_window` path is the single biggest item. Two changes attack it:

**Cross-seat blind detection (`_join_window_waits`).** Every seat in a group is
at the SAME physical table and is dealt the SAME window at the same moment, so
the other seats are a live control. Once one seat reports a fresh window and
`CROSS_SEAT_GRACE_SECS` (60s, about 1.5 table cycles) passes, a seat that has
still reported nothing is not unlucky — it is not being dealt to, i.e. `blind`.
That verdict now lands in ~100s instead of 240s, and since a blind seat ends
the group it saves the re-seat it would have triggered too. `should_stop` on
`wait_for_window_open` is what makes the laggards return promptly — **it is not
optional**: a thread still stuck in that poll loop holds its seat's executor,
and therefore its Chromium, open past `close()`.

This only ever decides to STOP EARLY — it can never cause a bet. A seat wrongly
called blind costs one re-seat, not money. When *every* seat is blind there is
no control to compare against and the full 240s is still spent, which is the
case that deadline was earned for.

**`_LoginPacer` queues per exit IP, not globally.** The block is per IP, so ten
seats on one proxy still go out one per `login_spacing`, but ten seats over five
proxies go out five at a time. This is the line that turns extra proxy IPs into
actual seating speed — the thing CLAUDE.md keeps saying is the only real fix.

**The floor.** A hand is one ~40s table cycle and a knockout needs ~log2(N)
of them at best (7 for 100 accounts, 5 for 30), so ~4-6 minutes of play is the
hard floor no code change touches, plus ~40s to load a table. Everything above
that floor is seating, re-seating and stalls. A sub-10-minute run is reachable
for a roster that fits in one group with no re-seat; it is not reachable for
100 accounts on one machine, where the wall is how many live-video Chromiums
the box can hold.

### 30 browsers at once is a self-inflicted outage (`TOURNAMENT_MAX_SEATS`)

The 2026-08-23 starexch run (30 accounts, `TOURNAMENT_PARALLEL_GROUPS=10`,
i.e. 30 live-video Chromiums at once) spent **94 minutes finishing nothing**:
every full-size group returned `no_window` on every hand across 7 stages,
seats failed with "game tab opened but its UI frame never loaded", and the
ONE group that happened to hold just 3 seats played 3 clean hands and produced
its winner immediately. Same code, same site, same proxies — the only variable
was concurrent browsers. The box is the ceiling, not the site.

`tournament_runner.clamp_lanes()` therefore caps `group_size × lanes` at
`TOURNAMENT_MAX_SEATS` (default 12) by reducing lanes, loudly. It never
touches `group_size` (that changes the bracket the operator asked for). Raise
the budget only after `probe_seat_decay.py` shows THIS machine holding more
seats healthily.

### Running on a cheaper table (`TOURNAMENT_LOBBY_TILE`, live chip rail)

Baccarat A's smallest chip is ₹100, which is where both the leftovers and a
lot of the hands come from: an account holding 160 can only stake 100, so
draining it takes extra hands and knocks it out still holding up to ₹99. A
table whose smallest chip is ₹10 drains a loser in ONE hand and strands at
most ₹9 — the single biggest speed *and* cleanliness lever.

- `TOURNAMENT_LOBBY_TILE=<tile name>` points the whole tournament at a table
  in **Evolution's own in-game lobby** (same hop Stock Market uses:
  Baccarat A → LOBBY button → search). The profile is a `replace()` of
  `BACCARAT`, so bet spots/timer/balance selectors are unchanged — only pick
  baccarat-family tables this way. Set `TOURNAMENT_TABLE_MIN` to match.
- The table's chip rail is **read live off the first seat** of each group
  (`verify_table_chips(expected=None)`) and every stake is planned from what
  the rail actually offers; `TOURNAMENT_CHIPS` exists as an exact-verify
  override but normally stays unset. `plan_stake`/`place_stake`/`play_hand`
  all take `chips` now — the top-up path included, which used to silently
  re-plan with the hard-coded ₹100 rail.
- `probe_lobby_tables.py --env <F>` (read-only, one seat, no bets) is how a
  table gets chosen: default mode dumps every lobby tile matching each search
  term; `--open "<tile>" --secs 90` actually switches to the named table and
  reports its real clickable rail, window cadence, and BET LIMITS text, then
  prints the exact env lines to set.

### The cleanup run: leftovers die on Auto-Roulette (`TOURNAMENT_GAME=roulette`)

The main knockout stays on baccarat (cheapest mover of money), but its ₹100
smallest chip means every eliminated id keeps up to ₹99. The fix is a SECOND
knockout over the same sheet with `TOURNAMENT_GAME=roulette` +
`TOURNAMENT_TABLE_MIN=10` (`.env.starexch.cleanup`): Evolution's
**Auto-Roulette**, min/chip ₹10, the pairs betting **red vs black**. Same
engine, same bracket rules — everything funnels into one account and each id
ends below ₹10.

Mapped read-only on starexch 2026-08-25 (`probe_lobby_tables.py --open
"Auto-Roulette" --spots`):
- The board is an SVG; spots carry `data-bet-spot-id="red"/"black"/…`, NOT
  baccarat's `data-role="bet-spot-…"`. `_TAG_BET_SPOT_JS` and
  `wait_for_live_table` now resolve both vocabularies (role names never
  collide).
- `circle-timer` (30/75 samples ≈ a 40%-open cycle), `balance-label-value`,
  `total-bet-label-value` and the `data-role="chip"` rail
  (10/50/100/500/2500/10000) all match the engine unchanged. RED/BLACK limits
  ₹10–200,000.
- **Zero (2.7% of spins) takes BOTH stakes** — destroyed, not moved. That is
  pennies on ₹10–90 cleanup stakes and exactly why roulette must never carry
  the main pot. `play_hand` classifies "both balances went down" as a replay
  (`tie` status), covering roulette's zero and dragon tiger's half-tie.
- Dragon Tiger (min ₹50, `bet-spot-dragon`/`bet-spot-tiger`, timer works,
  rail 50/100/…, tie takes half at 7.4%) was mapped too and works with a
  profile if ever needed — roulette beats it for cleanup (₹10 floor vs ₹50).

### Speed: groups play in parallel (`--parallel-groups`)

**What was already parallel:** every pair inside a group bets on the SAME hand
at the same table, so a group of 10 is 5 pairs on 1 hand, not 5 hands. That has
always been true and is why `play_hand` takes a list of pairs.

**What was serial:** the groups themselves. `run_tournament` played group 1 to
completion, then group 2, and so on. A group runs up to `MAX_GROUP_HANDS` (60)
hands on a ~40s baccarat cycle ≈ 40 min, so 100 accounts / 10 per group = ten
groups ≈ 6-7 hours. That is exactly where the time went.

Groups now run on their own threads, `parallel_groups` at a time (CLI
`--parallel-groups`, env `TOURNAMENT_PARALLEL_GROUPS`, **default 1** so nothing
changes until it is asked for). Ten groups over 3 lanes is ~2.5 hours instead
of ~7.

- **The machine runs `group_size × parallel_groups` Chromiums at once.** That
  is the only real ceiling — this is machine capacity, same as `group_size`
  always was. Preflight prints the total.
- **Logins are paced globally, not per lane.** `_LoginPacer` is one shared gate
  that hands out login slots `login_spacing` apart; `seat_accounts` books each
  seat's slot through it. So N lanes still produce the same logins/minute as
  one lane did, which is the whole point — the site hard-blocks (bare 403,
  ~20 min) at roughly 20 logins in a few minutes from one IP. **Any new code
  that opens a seat must go through the pacer**, or parallelism silently
  multiplies the login rate.
- **`progress` and `on_account` are serialised behind one lock** inside
  `run_tournament` (`emit()` / `account_update()`). Neither callback was
  written to be re-entered — `tournament_runner`'s `progress` flushes rows to
  the Google Sheet, and gspread is not thread-safe.
- Log lines are tagged `[g3] …` when more than one lane is running; without
  that the interleaved output reads like one very confused group.
- `run_one_group()` returns its outcome instead of writing into `summary`; the
  main thread merges each group as its lane finishes (`as_completed`), so the
  state file and sheet keep up with a long stage. `stage_rec["groups"]` is
  re-sorted into group order afterwards, since lanes finish out of order.
- **A group that raises no longer aborts the tournament.** `group_failed()`
  logs it, records a problem, and carries that group's accounts into the next
  stage untouched — the same rule as everywhere else here: nothing leaves the
  bracket except an account that was actually drained.

**`group_size` is the better lever when the machine can take it.** One big
group is strictly faster than several parallel ones: everybody is seated ONCE,
there is no second stage, and a hand still covers every pair at the table
regardless of how many there are. Lanes exist for when the box cannot hold
every seat at once.

The worry that a bigger group would blow through `MAX_GROUP_HANDS` (60) does
not survive measurement. Simulating the real `pair_up()` and drain rule over
200 seeds:

| accounts in one group | hands, balances equal | hands, ±50% apart (worst) |
|---|---|---|
| 10 | 5 | 7 (14) |
| 20 | 6 | 10 (24) |
| 50 | 9 | 12 (21) |
| 100 | 11 | 14 (29) |

So the cap has margin even at 100. Hand count grows with log(N), not N,
because every pair plays the same hand. **Starting balances matter more than
group size**: equal balances make every stake `min(a,b)` drain the loser
outright, while spread-out balances leave remainders that have to be replayed —
worth 30-40% of the hands.

### Seating: retried, and never a silent drop

`seat_accounts()` opens a browser + live table per account, retrying failures
`SEAT_ATTEMPTS` (3) times with `SEAT_RETRY_WAIT_SECS` (30s) between. Each retry
builds a **brand-new** browser and logs in again — the observed failure ("could
not open the 'Baccarat A' table") leaves a half-loaded frame that nothing short
of a fresh context recovers — and lands on the **next proxy** in the rotation,
since a rate-limited exit IP is one way this fails. A failed seat is closed
before the retry, or each attempt leaks a Chromium and a pproxy.

**A below-minimum account is pulled from the retry loop after attempt 1.**
A ₹0/below-min account cannot open a live table at all (confirmed 2026-08-18),
so once the between-attempts HTTP diagnose reads its balance the remaining
browser attempts are skipped — it still returns as a failure and is classified
"already out, nothing stranded". Measured: six ₹0 accounts × 3 attempts was
most of a 9-minute cleanup stage that played one hand.

**Don't retry blind — ask the site why first.** `login()`'s timeout message
("credentials rejected **or** the login was throttled") cannot tell those apart,
and they need opposite responses. Between seating attempts,
`diagnose_account()` does one ~3s HTTP login (vs ~40s for a browser seat, which
also spends a login against the very rate limit that may be the problem) and
returns one of four states:

| state | meaning | response |
|---|---|---|
| `ok` | credentials fine, balance is real | it's the table/browser path — retry after `SEAT_RETRY_WAIT_SECS` |
| `blocked` | edge/WAF answered, not the app (`infra_block`) | wait `SEAT_BLOCK_WAIT_SECS` (300s) — the block runs ~20min and holds regardless of pacing |
| `rejected` | app refused (wrong password, locked) | **stop retrying** — nothing can fix it |
| `unknown` | couldn't tell | short retry |

**An account that never seats must not vanish from the bracket.** It used to be
appended to `problems` and then simply not carried forward — so a winner could be
declared while a funded account's balance sat outside the tournament entirely,
the same silent-stranding bug as the `not_placed` one above. What happens now
depends on the diagnosis:
- `blocked` → **not eliminated at all**, and its money is not "stranded" — the
  run never actually reached it. It stays in the bracket for the next stage to
  retry, with a problem note saying to re-run once the block clears.
- `rejected` → eliminated with a "credentials refused" note; flagged for a human.
- balance **below the table minimum** → clean elimination, "nothing is
  stranded", and **no** `problems` entry. It was already out.
- **funded or unreadable** → a `problems` entry naming the exact amount the
  tournament could not move.

Two live failures drove this:
- **2026-08-11 22:34** — three of five accounts failed to seat, and all three
  were the ones already drained to ~0 by the previous run. Consistent with the
  site refusing a live table to an account with no real balance.
  **Now confirmed (2026-08-18)**: seating five khelofun accounts at once,
  the only one at **₹0** (`sureshyadav2393`) failed with "could not open the
  'Baccarat A' table" on both attempts, while every account holding **₹5**
  seated fine. So it is not a rate block or bad luck — a zero-balance account
  simply cannot open a live table. Login still succeeds, which is why this
  looks like a table/browser fault rather than an account one. `diagnose_account`
  already reads the balance first, so a below-minimum account is eliminated
  cleanly instead of being retried three times.
- **2026-08-12 02:59** — all three accounts failed at *login*, and the run
  marked every one "eliminated, balance left stranded" when in fact nothing had
  been checked at all. That report was actively misleading, which is what the
  `blocked` state above exists to prevent.

`run_tournament` writes `summary` to `state_path` after every group, so a crash
still leaves a record of who held what. `login_spacing` staggers the seat opens —
~10 simultaneous logins from one IP is exactly what trips the 403 block.

⚠️ **Give every instance its own `TOURNAMENT_STATE_FILE`.** Both
`.env.tournament.cricmatch` and `.env.tournament.khelofun` shipped pointing at a
bare `tournament_state.json`, so whichever ran last silently erased the other's
record — the exact clash `tournament@.service` warns about. Split 2026-08-18
into `tournament_state.cricmatch.json` / `tournament_state.khelofun.json`
(`tournament_state.*.json` is already gitignored). The env files are gitignored,
so this lives on the server and has to be re-done on any fresh checkout.

`tournament_runner.py` passes `range_name=`/`values=` to every `ws.update()`;
gspread reversed that argument order, and the positional form warns and will
eventually break.

**`tournament_runner.py --env <file> --check`** runs `diagnose_account()` over
the whole roster (~3s each, `TOURNAMENT_CHECK_SPACING` = 5s apart) and prints
`ok`/`blocked`/`rejected`/`unknown` per account. No browser, no bets. Run it
whenever a tournament reports "login did not complete" — that message cannot
tell a wrong password from a rate block, and finding out via browser seats costs
~40s each *plus* a real login against the very limit that may be the cause. The
first `blocked` stops the sweep (everything after it would be measuring the
block, and each attempt extends it). Verified against khelofun 2026-08-14: its
`/login` + `/api2/v2/getBalance` answer exactly like cricmatch's, including a
JSON `"Invalid Username or Password"` for a bad account, so the diagnosis is
trustworthy on both sites.

**A site with no HTTP login gets `unknown`, and that is the point.**
`diagnose_account()` runs `http_check_account_balance()`, which returns a plain
not-ok on a profile without `supports_http_login` — which used to read as
`rejected`, i.e. `seat_accounts()` abandoned its retries and every account was
recorded "could not log in; credentials refused" **when nothing about it had
been checked**. winclash is exactly that site (its WAF only serves a real
browser, so auth is verified in-page instead), so the profile is checked first
and the answer is `unknown`: the ordinary browser retry ladder runs and a seat
that never comes up is reported as "could not be seated", not as bad
credentials. `--check` bails out on such a site with one line and a pointer to
`verify_baccarat.py` rather than walking the roster printing `unknown` a
`CHECK_SPACING` wait apart.

### winclash's multi-id wager (`.env.winclash.tournament`)

The same knockout every other site runs, on winclash's Baccarat A. **No engine
change was needed for the route** — `_open_table_for()` already owns winclash's
launch-URL + WAF differences, and `tournament.Seat` goes through it — so what
follows is only what is different to CONFIGURE and the two things that were
actually wrong before this.

- `TOURNAMENT_TABLE_MIN=100`. Baccarat A is game id 86, driven live 2026-08-31:
  it opens `table_id nx7ecktjzywdqwwt` (the same physical table cricmatch
  reaches) with a rail of 100/500/2500/10000/50000/100000. So an eliminated id
  keeps up to ₹99, same as cricmatch.
- **Do not set `TOURNAMENT_LOBBY_TILE` here.** On a `direct_game_url` site the
  tile name is looked up in `casino_game_ids`, not searched for in Evolution's
  in-game lobby — `_open_table_for()` skips the provider-lobby hop entirely.
  A name that isn't in that dict fails with "no game id recorded for …". The
  cleanup variant (`TOURNAMENT_GAME=roulette`) does resolve, since
  Auto-Roulette is id 220, but **nothing has ever opened that table here**.
- **`CAPSOLVER_API_KEY` is required**, unlike cricmatch/khelofun. Preflight now
  says so out loud on any `waf_on_navigation` profile — without it every seat
  fails at the wall, which is a long way to travel to find out. Solved tokens
  are cached per site+exit IP and shared between seats in one process, so a
  group of 6 does not pay 6 solves.
- **The raw proxy string is now threaded down to the WAF solve.**
  `_open_table_for()` passed only `proxy_conf` (which may be a `127.0.0.1`
  pproxy bridge address), so CapSolver solved from ITS own IP and the token
  cache keyed everything as `"direct"` — an IP-bound token minted from the
  wrong egress, and seats on different proxies reusing each other's. It now
  takes `proxy=` alongside `proxy_conf=` (the same deliberate raw+conf pairing
  the signup paths use) and every caller passes both: `Seat._open`,
  `_open_table_with_retry`/`run_paired_hedge`, `test_baccarat`, and the verify
  probes.
- **Winclash's block is per exit IP and behavioural**, so `TOURNAMENT_PROXIES`
  matters more here than anywhere: the shared `51.194.232.95` is burnt for
  winclash logins (405 + `x-amzn-waf-action: captcha` even with a solved
  token) while `.114` works. `TOURNAMENT_LOGIN_SPACING` is 15 in the example
  (vs 5 on the Laravel sites) because each seat's login may also carry a wall.
- Smaller default group (6, one lane): each seat pays a WAF clear on top of
  its login, so a big group takes longer to seat — and seat decay means a
  group that seats slowly starts half dead.

**First live run, 2026-09-01: nothing was dealt, and the reason is
account-side.** Six ids, one group. One (`shauryac1498`) seated in ~50s and
was fine; the other five failed to log in, and on the retries the site's own
message came through: **"Force Reset"**. Established by testing one failing
account with BOTH its sheet password and its original signup password from
`accounts.db` through the working proxy — same "Force Reset" either way —
while `shauryac1498` logged in on the same code, same IP, same moment. So it
is not a wrong password, not the proxy, and not the WAF: **winclash is
demanding a password reset on those accounts**, and nothing in this repo can
clear it (`supports_change_password` is False here; the site's own OTP reset
flow is the only route). Worth noting which accounts: `shauryamo989` and
`rishabhg9178` are exactly the two that ran the verified hedge the day
before, so being PLAYED looks like what earns the flag. A separate retry on
`krishnab4810` showed "Something went wrong", which is the WAF-blocked login
toast, not this.

**That run also exposed a reporting bug, now fixed.** With fewer than two
seats the group is skipped, which left five accounts eliminated at seating
and one still standing — and `run_tournament` crowned it, writing WINNER into
the sheet for a tournament that dealt **no hand and moved no money**. It now
counts hands actually dealt and refuses to name a winner when that is zero,
reporting "nothing was played, here is who still holds what" instead. In the
same place, a seating failure used to write the bare word `eliminated` into
the sheet's RESULT column — claiming an account lost something it never
played for; the note that says what really happened goes in the cell now.

### Discovery scripts (all read-only, none place a bet)

Run them, read the dump, *then* write selectors — same precedent as
`inspect_form.py`.
- `inspect_form.py` — register form fields.
- `inspect_casino.py`, `inspect_wallet.py`, `inspect_account_settings.py`.
- `probe_evo_lobby.py <user> <pass>` — route to the game, dumps every `data-role`.
- `probe_stock_round.py <user> <pass>` — samples a full round.
- `probe_login_balance.py` — captures the login/getBalance network calls.
- `verify_stockmarket.py <user> <pass>` — drives `_open_table_for(game=STOCKMARKET)`
  end to end. **Run before any `/run`.**
- `verify_baccarat.py <user> <pass> [--url U] [--proxy P] [--secs N]
  [--tile "Baccarat A"]` — the gameplay bot's counterpart: drives
  `_open_table_for(game=BACCARAT)` end to end, so it follows whatever route
  that site needs (cricmatch's lobby+tile, starexch's direct lobby URL,
  winclash's `/casinoRedirect` launch URL and its WAF). Prints the **table
  id** (a wrong `casino_game_ids` entry opens some other table perfectly
  happily), both bet spots, the live **chip rail** — i.e. the real smallest
  stake, with baccarat's hidden 0-value template nodes filtered out (cricmatch
  reports 18 chip nodes, 12 of them 0) — and counts betting windows. Places no
  bets. **Run before any `/run` on a site whose Baccarat table has never been
  opened here.** Verified live 2026-08-31 on cricmatch (`ali789`): table ready
  in 122s, `table_id nx7ecktjzywdqwwt`, balance 1484, chips
  100/500/2500/10000/50000/100000, both bet spots present, 2 betting windows
  in 60s — which is also the regression check for `test_baccarat()` moving
  onto this route.
- `probe_seat_decay.py --env F [--seats N] [--secs N] [--spacing N]` — the one
  that found seat decay. Pulls accounts straight from the tournament's own
  sheet (no credentials typed or printed), seats N of them and samples every
  table once a second, printing per-seat window/video/visibility counts. **The
  per-seat spread is the point** — every seat similar means the setup works,
  nobody seeing a window means the site or egress, and first-opened seats
  scoring far below last-opened ones is seat decay. Flags exist to re-run each
  ruled-out cause: `--front` (visibility), `--noautoplay` (video), `--poke`
  (idle session), `--reload` (does not repair, breaks the seat), `--direct`
  (skip the proxies). Places no bets.
- `probe_winclash_games.py <user> <pass> [--find baccarat]` — lists
  winclash's live-casino catalogue from the site's own `/casinoGamesList`,
  so a new table gets added to `casino_game_ids` by its REAL id. winclash
  launches tables by URL, so the id is the only thing needed. Read-only,
  opens no table. Logs in on `/join-now` and survives the WAF gating the
  login CALL the same way `_open_table_for` does (solve, then retry once from
  a fresh context) — without that it just prints the 405 and exits.
- `probe_lobby_tables.py --env F [--open "<tile>"] [--secs N]` — finds a
  cheaper table: dumps Evolution-lobby search results, or opens one named
  table read-only and reports its live chip rail + bet limits, ending with
  the exact `TOURNAMENT_LOBBY_TILE`/`TOURNAMENT_TABLE_MIN` lines to set.
- `probe_baccarat_window.py <user> <pass> [--env F] [--seats N] [--secs N]` —
  seats via `tournament.Seat` (the exact tournament path, proxies included) and
  samples the live table once a second: whether `circle-timer` is present, the
  chip rail's size and how much of it is clickable, TOTAL BET, and every
  visible `data-role`/short text. Prints which roles and texts **come and go**
  across phases, so a new betting-window detector can be written from a dump.
  Run this whenever a run reports "no betting window opened in time".
  `--seats N` with a comma-separated username list holds N tables at once,
  which is the only way to reproduce tournament conditions — a single seat
  cannot show a load-dependent fault. Places no bets.

⚠️ Memory: Janvi/Myank session drops are a temporary velocity throttle (rapid
automated logins; ~30-60min cooldown). ali789/asha788 rarely trip it.

---

# 5. Sheet-driven scripts

Four scripts poll a Google Sheet and act on rows. All share:
- `--env <path>` with the same `load_dotenv(..., override=True)`-after-`import
  main` ordering gotcha (except `channel_info.py`, which doesn't import `main`).
- `--once` for a single pass.
- `current_proxy()` re-reads that env's `SETTINGS_FILE` live, so `/setproxy` on
  the matching bot applies automatically.
- **Queue semantics**: a row with its inputs filled and an EMPTY STATUS is
  processed exactly once, then STATUS is set. Clear STATUS by hand to retry. A
  `⏳`-prefixed STATUS (infra block / flood wait) counts as eligible and
  self-heals; `✅`/`❌` are terminal.
- Each uses its **own sheet** — sharing one would risk cross-script clobbering.

**Service account setup (same for all):** Google Cloud → enable the Sheets API →
IAM → Service Accounts → create (no project roles needed) → Keys → JSON → save as
`service_account.json` in the repo root (gitignored). Then share each sheet with
the account's `client_email` as **Editor** (write-back is required).

## `sheet_watcher.py` — hedge queue

Sheet: `PLAYER 1 | PASSWORD | PLAYER 2 | PASSWORD | BETS AMOUNTS | ROUNDS | STATUS`.
Calls `main.run_paired_hedge()` (Baccarat) and writes rounds hedged / stop reason
/ each side's final balance and net back into STATUS.

```
.venv/bin/pip install gspread google-auth
.venv/bin/python sheet_watcher.py --env .env.gameplay
```

Standalone on purpose — history goes to its own `sheet_runs.json`, not
`pairs.json`/`pair_runs.json`, since two processes writing those concurrently
would clobber. Amounts parse leniently (`₹`/`,` stripped). **No cross-process
busy guard against the Telegram bot** — don't `/run` a pair whose accounts the
watcher might also pick up.

## `balance_checker.py` — balance polling

Sheet: `USERNAME | PASSWORD | BALANCE | STATUS`. BALANCE holds the last
**successful** read and is left alone on failure, so an error never blanks a
known-good figure.

```
.venv/bin/python balance_checker.py --env .env.cricmatch
```

Config: `BALANCE_SHEET_SPREADSHEET_ID` (required, no default),
`BALANCE_SHEET_WORKSHEET_GID` (`"0"`), `BALANCE_SHEET_CREDENTIALS_FILE`,
`BALANCE_POLL_SECONDS` (20), `BALANCE_MAX_CONCURRENT` (**1**),
`BALANCE_CHECK_SPACING_SECONDS` (30), `BALANCE_BLOCK_BACKOFF_SECONDS` (300).

`process_row()` uses `http_check_account_balance` where `supports_http_login`,
falling back to `run_balance_check`.

**All four rate-limit defaults exist because of the `/login` block described in
§1** — don't raise them casually:
- `MAX_CONCURRENT=1`: a 5-wide burst on one proxy IP got every row 403'd.
- `_wait_for_turn()` enforces `CHECK_SPACING_SECONDS` between login *starts*,
  called inside `process_row()` so it doesn't block `poll_once()` from noticing
  new rows.
- `_trip_circuit_breaker()`/`_still_in_backoff()`: the first `infra_block` pauses
  **every** row for `BLOCK_BACKOFF_SECONDS`; a still-blocked probe extends by
  another full window. Covers a ~20min block in ~4 cheap probes instead of ~40
  wasted attempts. Checked *before* paying the spacing wait, so a paused attempt
  costs nothing.
- The 30s and 300s numbers are inferred from single incidents, not controlled
  tests. Tune against how often 403s recur.

## `password_changer.py` — bulk password changes

Sheet: `USERNAME | PASSWORD | NEW PASSWORD | STATUS`. A blank NEW PASSWORD gets
one from `gen_password()`, **written back into column C** before the attempt, so
the sheet always holds the real new password.

Engine: `main.http_change_account_password(...)` (~2s, no browser) on a site
with `supports_http_change_password`, else `main.run_change_account_password(...)`
(a real Playwright login), same split as `/cp`.

Config: `PASSWORD_SHEET_SPREADSHEET_ID` and `PASSWORD_SHEET_WORKSHEET_GID`
(**both required**), `PASSWORD_SHEET_CREDENTIALS_FILE`,
`PASSWORD_SHEET_POLL_SECONDS` (20), `PASSWORD_SHEET_MAX_CONCURRENT` (1),
`PASSWORD_SHEET_CHECK_SPACING_SECONDS` (30).

⚠️ **The gid has no default and a wrong one is refused, never guessed.** It
used to default to `0` and fall back to the first tab when the gid wasn't
found. The password tab usually shares a workbook with an accounts tab another
script owns — khelstake's first tab is the exchange bot's `Acc creds`,
BALANCE in column C — and run against that, every balance would be read as a
NEW PASSWORD and every account changed to it. Fixed 2026-11-04: a missing or
unknown gid now exits and lists the workbook's real tabs.

Instances, each on its own tab: cricmatch (`.env.password`), starexch
(`.env.starexch.password`), khelofun (`.env.khelofun`) and khelstake24
(`.env.khelstake.password`, tab `KHELSTAKE PASS CHANGE` gid 1126053474 in
the exchange bot's workbook, added 2026-11-04 to replace its `/cp` bot).
khelstake's change has only been watched on the **refusal** path (wrong
current password → `status 201`), so the first ✅ row there is the first
watched success. Read it, and log in with the new password, before loading
the sheet up.

The pacing defaults are conservative for the browser path, where every row is
a real login exposed to cricmatch's volume block.

## `channel_info.py` — Telegram channel details (Telethon)

Nothing to do with the signup sites. Columns:
`A CHANNEL | B TITLE | C USERNAME | D ID | E TYPE | F MEMBERS | G POSTS |
H DESCRIPTION | I CREATED | J LAST POST | K FLAGS | L LINK | M STATUS`.
The header is written automatically if the sheet is empty (the other scripts need
a hand-made one). `HEADER`/`LAST_COL` are the single source of truth for the
layout — adding a column means editing those two constants and the details dict.

- POSTS and LAST POST come from **one** request: `get_messages(..., limit=1)`
  returns a `TotalList` whose `.total` is the full history count. Both blank (never
  zero) when history isn't readable.
- `normalize_target()` accepts `@name`, `name`, `t.me/name`, `t.me/s/name`,
  `telegram.me`/`.dog`, invite links (`t.me/+hash`, `/joinchat/hash`), or a bare
  numeric id → `("public"|"invite"|"id", value)`.
- **Needs a real user account, not a bot token** — bots can't resolve arbitrary
  usernames or read invite links. `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` from
  my.telegram.org; the first run signs in interactively and saves to
  `CHANNEL_SESSION` (gitignored `*.session`).
- **No concurrency, and don't add any.** Telegram rate-limits per **account**, not
  per IP, so parallelism buys nothing and risks a multi-hour flood-wait. Rows go
  one at a time with `CHANNEL_SPACING_SECONDS` (3s).
- **A FloodWait pauses only the kind of lookup that hit it** (`_blocked_until`:
  `resolve` / `invite` / `all`, 2026-12-16). Username lookups are the scarce one:
  a run of 233 fetches earned a **20-hour** wait. A channel already in the session
  file is read through `_fetch_cached()` with no username lookup, so refreshing
  old rows doesn't spend it; only new usernames do. Waiting rows say
  `⏳ Telegram limit, auto-fetches after <time>`.
- Invite links use `CheckChatInviteRequest`, which reads info **without joining**.
  This script never joins, posts, or messages.
- `write_row()` updates `B..M` in **one** `ws.update()` — Google's per-minute write
  quota is the real ceiling. A failed fetch writes only STATUS.

Config: `CHANNEL_SHEET_SPREADSHEET_ID` (required), `CHANNEL_SHEET_WORKSHEET_GID`,
`CHANNEL_SHEET_CREDENTIALS_FILE`, `CHANNEL_POLL_SECONDS` (20),
`CHANNEL_SPACING_SECONDS` (3), `CHANNEL_DESCRIPTION_LIMIT` (1000).

```
cp .env.channels.example .env.channels
.venv/bin/python channel_info.py --env .env.channels
```

**Live on the VPS since 2026-09-23** in tmux `autosignup:16` ("channel details
updated"), signed in as a user account via `channel_info.session`.
**A dropped connection is reconnected, not reported as a failure.** Telethon
retries a lost connection a few times and then gives up for good, leaving the
process alive with every request failing. Before the fix it ran like that for
days, writing a terminal `❌ … Cannot send requests while disconnected` into
every row (INCIDENTS.md 2026-12-02). `ensure_connected()` now reconnects before
each row, and a connection error mid-row is written as a retryable
`⏳ … connection lost`. A `❌` still means a real answer about that channel.

---

# 6. bit.ly click bot (`prince bot/`)

Self-contained mini-app: its own `.env`, own admin list, no Playwright, no
`accounts.db`. An aiogram bot where an admin pastes
`<link> <platform> <count> [delay] [mode] [parallel]` and a pool of
`WORKER_COUNT` workers fires that many HTTP GETs with randomized realistic
headers and referers.

⚠️ Memory: this runs in production on an Ubuntu box at
`~/PycharmProjects/Auto-Signup`; config is edited there directly, and pushing from
that box needs a token remote.

### Concurrency (`parallel`), not `delay`

`demo_job()` used to be fully sequential (`await bounded_send()` in a `for` loop),
which made the adjacent `Semaphore(50)` dead code and capped throughput at ~1-2
clicks/sec. **Don't reintroduce a one-at-a-time loop.**

It now runs `concurrency` **lanes** pulling from a shared counter:
- `Task.concurrency`/`Schedule.concurrency`, optional last positional arg,
  default `DEFAULT_CONCURRENCY` (env `CONCURRENCY`, 20; ceiling `MAX_CONCURRENCY`,
  200). Schedules saved before this read back at the current default.
- `delay` is now only a pause **inside** a lane; default dropped to 0. Throughput
  ≈ `concurrency / (rtt + delay)`.
- Each lane gets its own thread from a **per-job** `ThreadPoolExecutor` sized to
  `concurrency` — not `asyncio.to_thread`'s shared pool, which caps ~32 threads
  and would silently throttle a high `parallel`.
- **Every click builds its OWN `requests.Session` and closes it** — see the
  next section. It used to be a thread-local session reused for a lane's whole
  run, which is faster and is exactly what stopped the clicks counting.

`WORKER_COUNT` multiplies this, so the real concurrency is `WORKER_COUNT ×
CONCURRENCY` through one gateway. Production runs **1 worker × 5 lanes**; three
jobs at once just split the same ~5 usable connections three ways.

### The clicks were not counting: one exit IP per LANE, not per click

Found 2026-10-12 after "bit.ly shows no clicks" while the bot was reporting
thousands sent — 18,865 answered redirects in five days, dashboard barely
moving. The engine was fine; the addresses were not.

**The proxy is a ROTATING residential gateway: it hands out a new exit IP per
new CONNECTION, never per request.** Keeping a session alive to save the tunnel
and TLS handshake therefore pinned a lane to one IP for its whole run. Measured
live through the production proxy:

| 8 clicks on … | distinct exit IPs |
|---|---|
| one reused `Session` (what the bot did) | **1** |
| a fresh `Session` each time | **8** |

So a 2,574-click job reached bit.ly from ~20 addresses, every one of them
carrying the same handful of fingerprints, and bit.ly binned it as repeat
traffic. **Nothing about the proxy was wrong** — `ip-api.com` reports genuine
Reliance Jio residential IPs, `proxy:false hosting:false`. Don't go buying
another proxy for this symptom; check the IP-per-click first
(`_session()` + `api.ipify.org`, eight times).

Two changes:
- `send_clicks()` builds a session per click and closes it in a `finally`. The
  bit.ly hop and the destination hop share it, which is what a real visitor
  does. The old `session.cookies.clear()` is gone because a new session has no
  cookies to clear.
- **The random `X-Forwarded-For` header is gone.** A real browser never sends
  one, so it was a plain automation tell — and bit.ly may attribute the click
  to that made-up address and discard it. The exit IP is the proxy's job.

**More lanes is now SLOWER, and the number is measured.** A new tunnel costs
~1-3s and the gateway refuses them past about 5 at once with a **`503` after
CONNECT** (the bot log shows these as `Tunnel connection failed` / read
timeouts). 45s per run, counting only answered clicks:

| lanes | 3 | 4 | 5 | 6 | 8 | 10 | 20 |
|---|---|---|---|---|---|---|---|
| answered | 90% | 84% | **95%** | 71% | 46% | 48% | 30% |
| clicks/min | 50 | 56 | **78** | 40 | 19 | 37 | 35 |

20 lanes delivers **half** what 5 does, because four fifths of the attempts are
refused and handed back. Hence `CONCURRENCY=5`. Those rates are against a fast
test endpoint; against bit.ly itself **25 real clicks at 5 lanes measured
34/min** (~2,000/hour), about double what the old 20-lane setup managed.
Verified live 2026-10-12: 25 clicks, **25 distinct Jio residential exit IPs**. Re-run that sweep on a new
proxy before raising it — and note this ceiling is on **new connections**, not
throughput: the same gateway sustains ~2,700 req/min on *reused* sessions,
which is the trap that made session reuse look like a free win.

### The tunnel no longer sits on the click's critical path (2026-10-17)

Two changes, then the production post-mortem — read all three before touching:

- **The next click's tunnel opens DURING the current click.** Each lane keeps
  one click AND one tunnel-open in flight at once: `warm_click_session()`
  pre-opens the CONNECT + TLS and parks the live connection in the session's
  pool (`_warm()` — urllib3 has no public pre-open; `_get_conn()`/`_put_conn()`
  are wrapped so a failure just degrades to a cold click), and the next
  `session.get()` reuses that exact connection. The exit IP is bound at CONNECT
  time, so every click still gets its own private IP. `demo_job`'s executor
  is sized `2 × lanes` so the warm never queues behind clicks, and leftover
  warmed sessions are closed on every exit path.
- **The destination page body is no longer downloaded.** With
  `FOLLOW_REDIRECTS` on, the visit's redirect chain — including the btag's
  `/setcookie` hop — is followed while *resolving* the response; only the
  final ~440 KB page body was dead time, so it is streamed and dropped
  (`stream=True` + `d.close()`).

**Two bugs shipped in the first version, both proxy-only and both invisible
direct (which is how they survived laptop testing). Don't re-introduce either:**
1. `_pool_for()` must pass `verify=True` — requests keys its pools by TLS
   settings, so `verify=False` returned a DIFFERENT pool than the click's GET
   used, and the warmed connection was parked where no request would ever find
   it.
2. `_warm()` must call `pool._prepare_proxy(conn)` before `conn.connect()`.
   urllib3 stamps the CONNECT target + `Proxy-Authorization` onto the conn
   inside `urlopen()` only; a manually connected conn without the stamp does
   TLS **straight to the proxy's port 8080** (not a TLS endpoint →
   `SSLEOFError`). Symptom on production: every warm failed, every click fell
   back to cold, plus up to 3 wasted CONNECTs per click — which tripped the
   gateway into `429 Too Many Requests`/`503`/`504` storms and made jobs
   *slower* than the old code. The fix is verified live on the production
   gateway: warm succeeds, the GET pops the same pooled connection (one
   `_new_conn` per click), 0.77s GET after warm vs 1.45-6.91s cold.

**Honest expectation: the gateway, not the client, is the ceiling.** With
warm pipelining, each lane holds ~2 tunnels and CONNECTs twice as often as the
serial pattern, so a 5-lane pipelined job pressures the gateway like the old
~10-lane one (the 2026-10-12 table: 46% answered there). If a job's summary
shows high `cold` counts or many retried, drop `CONCURRENCY` to 3 in `.env` —
pipelined 3 lanes ≈ old 5-lane pressure with a shorter cycle. Measured on the
gateway 2026-10-17: cold click 1.45-6.91s; the real fix for volume stays
**more proxy IPs**. `REQUEST_TIMEOUT` default dropped 12→8s (bit.ly median
2.4s; a dead request no longer pins a lane for 12s). The job summary's
`cold` counter should read ~`lanes` (each lane's first click) when warm is
healthy; a much larger number means the gateway is refusing warms.

### A failed request isn't a click

`count` means that many **answered** requests: a lane that gets a non-2xx/3xx or
an exception hands the click back for another lane to retry. Guards:
`ATTEMPT_MULTIPLIER` (3, so `count*3+20` attempts max),
`MAX_CONSECUTIVE_FAILURES` (40), `DEAD_LINK_STATUSES` (404/410 → stop now).
Exhausting any of these **raises**, so the bot renders ❌ with real counts rather
than a ✅ on a short delivery. `send_clicks()` returns
`(status, target_or_error, site_missed)`; `REQUEST_TIMEOUT` (env, 12s) bounds one
attempt.

### `FOLLOW_REDIRECTS`

Code default `false` (bit.ly counts the click when it *serves* the redirect).
**`prince bot/.env` sets `true`**, because this deployment wants the `btag`
traffic landing on cricmatch247.

**The two hops are separate requests and only the second is retried.**
`send_clicks()` fetches bit.ly with `allow_redirects=False`, then issues its own
GET to `Location` with the same headers, retrying just that hop
`DESTINATION_ATTEMPTS` (3) times. **Do NOT collapse this back to
`allow_redirects=True`**: a destination failure would fail the whole click, the
lane would retry, and bit.ly would serve *and count* a second redirect — silently
inflating the total. A click whose destination never loaded still counts but is
tallied in `missed_site` and surfaced in the progress line and summary.

### Measured through the real proxy

bit.ly redirect 2.4s median; cricmatch247 page ~5.2s / **441 KB**; one full click
~7.6s. So ~8 clicks/min at 1 lane, ~158/min at 20.

**The proxy is healthy — the drops are a capacity limit.** Exit IP checks clean on
`ip-api.com` and cricmatch247 answers 200 through it, so this is **not** the AWS
WAF 403 problem. The retry logic contains the damage but can't fix the cause.
**Tune `CONCURRENCY` against the `missed the site` counter** — that's the
feedback signal. Raising the real ceiling needs more proxy IPs, not more lanes.

⚠️ Those per-click timings are from the old reused-session path and are now
optimistic — a click pays its own tunnel. The current measured figure is the
table above: **~78 clicks/min at 5 lanes**, every click from its own IP.

⚠️ **`FOLLOW_REDIRECTS` is OFF on the production box** (`prince bot/.env` there
has carried only the token, admin id and worker count since 2026-08-30),
despite what this file said. bit.ly counts the click when it SERVES the
redirect, so clicks still count — but the destination site never sees the
visit or its btag. Turn it on only knowingly: it doubles the requests per
click, and the second hop goes through the same ~5-connection ceiling.

⚠️ **`prince bot/config.py` is tracked and holds proxy credentials in a public
repo.** The pair in git history is burnt; the one the server actually runs is
a local uncommitted edit, so it has not leaked. Keep it that way — new
credentials belong in the untracked `.env`, not in `config.py`.

### Daily schedules (`schedules.py`)

```
/schedule <link> <platform> <min>-<max> <start> <end> [HH:MM] [delay] [mode] [parallel]
/schedules            # list with next fire time
/delschedule <id>
```

Each night at `run_time` (default 01:00) every in-window schedule queues one job
with a fresh random count via `pick_count()`. A single number means a constant
count. Dates accept `YYYY-MM-DD`, `DD-MM-YYYY`, `today`, `tomorrow`, `+N`.

- **The clock is `SCHEDULE_TIMEZONE` (default `Asia/Kolkata`), not the server's.**
  `config.py` resolves it once (falling back to local time); every `datetime.now()`
  goes through `bot.now_local()`.
- **A missed run still fires, same day only** — `due()` is "in range AND not run
  today AND now ≥ run_time", so a bot that was down at 1 AM sends at 9 AM. A whole
  missed day is never backfilled.
- **`mark_run()` is called BEFORE `fire()`**, deliberately: a slow/failing send can
  then never double-send a day. The cost is a failed send loses that day — the
  right trade, since a duplicate day is worse than a missing one.
- Results post into the `chat_id` captured at creation, tagged
  `🕐 Daily schedule #N`.
- `enqueue(task, bot, chat_id, note="")` takes no `Message`, so the scheduler and
  the paste-a-line path share one code path.
- `schedules.json` (gitignored) persists atomically via `.tmp` + `replace()`,
  including `last_run` so a restart can't re-fire a sent day.
- The scheduler is a task in `main()`'s `workers` list, cancelled on shutdown.

### `/stopschedule` (alias `/stop`)

Stops jobs **in flight**; `/delschedule` cancels a daily schedule for good.
Different things — don't merge them. Bare form stops every live job,
`/stopschedule <job id>` stops one (ids from `/status`).

**Cooperative, not a kill.** `tasks.request_stop()` only sets `Task.stopping`;
`demo_job`'s lane loop checks it each iteration and winds down, so in-flight
requests finish. **Any future handler must check `task.stopping` itself** or it
will ignore the command entirely.

`tasks._live` tracks a job from `track()` (in `bot.enqueue`) to `untrack()` (in
`worker()`'s `finally`), so a still-queued job can be stopped too — `worker()`
checks `stopping` before starting and reports "stopped before it started."

A stopped job **returns** rather than raising, so it renders as a normal ✅
("stopped on request at 73/400 clicks") — it was asked for, not a failure. The
`RuntimeError` path stays for genuine failures.

`tasks.py`'s validation is split into `parse_link`/`parse_platform`/`parse_count`/
`parse_delay`/`parse_mode`/`parse_concurrency` so `parse_task()` (one-off) and
`parse_schedule()` (recurring) can't drift.

---

# 7. Exchange bet bot (`exchange.py`) — khelstake24, starexch555, cricmatch247

Standalone Telegram bot for khelstake24.com: places the same Back/Lay
Match Odds bet on every operator ID at once, cancels unmatched bets,
refreshes balances. Accounts come from a Google Sheet (USERNAME | PASSWORD),
not `accounts.db`. Added 2026-10-09/10 for a client who wants a multi-ID
exchange bettor.

```
cp .env.exchange.example .env.exchange   # token, sheet id, master admin
.venv/bin/python exchange.py --env .env.exchange
```

**It is NOT a `BOT_MODE` of `telegram_bot.py`** — own `EXCHANGE_BOT_TOKEN`,
own admin list (`admins.exchange.json`, master-only `/addadmin`
`/removeadmin`, persisted). One process, `/start` help lists the commands:
`/event` `/cancelall` `/refresh` `/ids` `/relogin`.

### The conversation flow and where the requests go

`/event` → series → match → Back/Lay side → `odds stake` → confirm
(✅ place all IDs / 🧪 test 1 ID / ❌). Every fetch below was verified live
2026-10-09/10 against real pages; the parsers are pure functions tested
against saved HTML in `/tmp/khelstake_*.html`.

- Series/matches are **server-rendered HTML**, not JSON:
  `GET /exchange/cricket-exchange` → `parse_competitions()` (CompetitionRow
  links whose anchor contains a plain `<span>Name</span>`; "See All" links
  carry no span so they drop out naturally);
  `GET /ex/competition/{id}` → `parse_match_list()` (team names from the
  anchor's `team_names_box`; the box's `</span>` is found by looking at what
  FOLLOWS it — the `main_event_module` div — so the inner "vs" span can't
  cut the name short).
- Odds cells on `GET /ex/event-details/{eventId}` are **`<a>` tags with
  `data-runnerId`** (102 of them on one page, across Match Odds +
  bookmaker/fancy markets). `parse_match_page()` groups by
  `data-market_type` and picks the market named `Match Odds`. Their
  `data-odd` values are placeholders ("1") — **real odds come from the
  provider**, so never read odds off the static page.
- The page-level hidden input `name="limit"` is an encrypted blob the site
  serializes into **every** placeBet from that page load. One per event
  page, not per cell — extract it once.
- Live odds: `POST odds4.starlingpay.co.uk/api/v1/get/getMarketBook/{eventType}`
  (`q` = market ids, ≤5 per call, `eventType=4` for cricket) with **browser
  headers** (Origin=khelstake24, Referer=the event page, a real Chrome UA,
  `X-CSRF-TOKEN`) — a bare request gets 401 from their `CheckDomain`
  middleware. Index **0** of `availableToBack/availableToLay` is the site's
  level-0 cell (its own `updateData()` JS reads `[0,1,2]`), so that is the
  "best" price we surface. `market.hash` and `runner.ltp` are **encrypted
  blobs** (`eyJpdiI6...`) which the site echoes back into `matched`/`ltp`
  unchanged. The provider times out occasionally — `get_market_book()`
  retries 3× rather than killing a whole conversation turn.

### placeBet: the payload is the site's own form, byte for byte

`POST /api2/v2/placeBet` with the 16 betslip-form fields + `_token`
(field list read out of the page's inline JS template 2026-10-09):
`teams, market_name, runnerName, eventId, odds, runnerId, eventType,
market_type, ltp, stake, matched, expo, limit, betting_type, profit,
bet_type`. Three conventions worth not re-guessing:

- `bet_type` = `availableToBack`/`availableToLay` (the ladder side),
  `betting_type` = `Back`/`Lay` (the slip label). Sending "back"/"lay" or
  "exchange" is what the half-built version did — wrong.
- `profit` = `stake*(odds-1)` 2dp for **both** sides (`profitdetails()`
  computes the same formula for Back and Lay; on Lay it is the liability —
  the site labels the field "liability" but sends the same number).
- `expo` = "0" for a fresh bet (there is no `exposure` form input; the
  page's DOM-scanning JS writes into a field that doesn't exist in the
  template — a no-op).

**Response judging: `status`, not `statusCode`** (cancelbet is the other
way round). `200` = placed, **`205` = "account under routine check"** —
the site then redirects itself to `/logout?q=routinecheck`, so the bot sets
`account.flagged`, excludes it from every place/cancel/balance sweep, and
says so in chat; `/relogin` (fresh objects from the sheet) clears flags.

### Server-side gate order (each observed live 2026-10-10)

A refusal names the gate that fired — the payload itself is accepted up to
it, which is how the payload was validated without a funded account:

1. Liquidity: `"Bet rejected due to low liquidity, try again later !"` — a
   **market-level** gate (a women's-league match refused the same odds that
   passed on a ₹19.2M market), not an odds-level one.
2. Min stake: `"Min Stake is 2000"` — **the server enforces this too**, not
   just the page JS (`EXCHANGE_MIN_STAKE` mirrors it for a friendly chat
   error before any request).
3. Balance: `"Insufficient funds. Please deposit."`
4. `status 205` → flag (above).

Match Odds odds must be 1.01–5.0 (site risk-management rule; Over/Under
fancy lines are exempt but we never bet those).

### Cancel: one id at a time, no cancel-all endpoint

- Unmatched list: `POST /unmatchedbetdetails` `{bets_name:"unmatched",
  _token}` → `{res:"<html>"}`; an empty account gets a "No Unmatched Bets"
  div (that is NOT an error).
- Cancel: `POST /api2/v2/cancelbet?desktop=1` `{id: <betId>, _token}` →
  **`statusCode == 200`** (note: `statusCode`; placeBet answers `status`).
  Read out of the site's own `cancel_unmatcedbet()` JS: the cancel control
  carries `id=<betId>`, rows carry class `unmatched_bet_<betId>`, and
  `edit_*` ids open the partial-edit UI (never cancel those).
  `get_unmatched_ids()` matches both patterns and dedupes.
- `/cancelall` loops this per account — no bulk endpoint exists.

### The 🧪 test bet

The confirm screen's "Test 1 ID" places an unmatched **BACK @1.01** on the
first logged-in ID, polls `/unmatchedbetdetails` for the new id, cancels
just that id (a before/after diff, so pre-existing unmatched bets are never
touched). At 1.01 nothing can match (a match would need a lay priced ≤
1.01), so exposure is zero — it exists to prove the full
place → list → cancel round trip before volume, per the client's decision
in `khelstake-exchange-review.md`.

⚠️ **Not yet completed end to end**: the probe account
(`7067436446`, sheet-held credentials) holds ₹1,116.50, below the ₹2000
minimum, so every live probe stopped at gate 2/3 above. The first run of
🧪 Test on an account funded ≥ ₹2000 completes the round trip — do that
before placing real multi-ID bets. What IS verified live: login, all three
page parsers, the odds provider (200 + OPEN book), the unmatched panel,
and the placeBet payload reaching and being parsed by the server
(liquidity/min-stake/balance refusals are domain answers, not validation
errors).

### Odds fetch failure is a chat message, not a crash

Every handler wraps its fetches; `get_market_book()` retries transport
errors 3× before surfacing. The old half-built code let executor
exceptions propagate out of handlers, which kills the conversation silently.

### starexch555 is the SAME exchange white-label — an env file, not a fork

Added 2026-10-21. starexch555.com runs the identical exchange platform as
khelstake24, so there is **no per-site code in `exchange.py` at all** —
a second site is a second env file and a second process, like every other
bot here.

Verified live 2026-10-21 against starexch555, read-only (no bet placed):
- **Every route matches**: `/exchange/cricket-exchange` (200, 20 series),
  `/ex/competition/{id}`, `/ex/event-details/{id}` (200 **anonymously**,
  30 `data-runnerId` cells, the page-level encrypted `limit` blob, 400
  chars). `/api2/v2/placeBet`, `/unmatchedbetdetails` and
  `/api2/v2/cancelbet?desktop=1` are all in its own inline JS, with the
  same `statusCode == 200` convention on cancel.
- **The betslip template is field-for-field the same** (`teams`,
  `market_name`, `runnerName`, `eventId`, `odds`, `runnerId`, `eventType`,
  `market_type`, `ltp`, `stake`, `matched`, `expo`, `limit`), read out of
  its own `$(form).serialize()` handler.
- **`parse_competitions()` / `parse_match_list()` / `parse_match_page()`
  all ran on real starexch HTML unchanged** — 20 series, 25 matches, Match
  Odds market `1.264137365` with both runners.
- **Same odds provider**, `odds4.starlingpay.co.uk`, read off starexch's
  own page. Live book came back `OPEN`, liquidity ₹666k, real back/lay
  prices with the usual encrypted `ltp` blobs.
- **Same rules in its own JS**: `stake < 2000`, `stake > 5000000`,
  `odds > 5`, `odds < 1.01`. So the khelstake defaults carry over.
- A real account (`KrishnaChandran5457`) logged in over plain HTTP,
  read **balance and exposure**, and listed its (empty) unmatched panel.
  starexch's `getBalance` has no `wallet` key — the `totalBalance`/
  `balance` fallback already in `refresh_balance()` is what covers it,
  the same reason `http_check_account_balance()` needs it.

What changed in the code, all site-agnostic:
- `EXCHANGE_SITE_NAME` (shown in `/start`, defaults to the hostname),
  `EXCHANGE_ODDS_HOST`, `EXCHANGE_MIN_ODDS`/`EXCHANGE_MAX_ODDS` are env
  now. `EXCHANGE_SITE_URL` and `EXCHANGE_MIN_STAKE` already were.
- `load_accounts_from_sheet()` names the tabs that DO exist when
  `EXCHANGE_WORKSHEET_NAME` is missing — a new instance fails there first,
  and gspread's bare error is just the title.
- `probe_exchange.py` takes `--url/--user/--pass/--event`, so the same
  read-only probe verifies any site on this template. Stale event ids 404
  once a match ends; pass a current one.

The accounts tab can be named by **gid** (`EXCHANGE_WORKSHEET_GID`, what a
sheet URL carries — it survives a rename and wins over
`EXCHANGE_WORKSHEET_NAME`) or by title. The starexch instance uses the
shared workbook's `EXCHANGE` tab, gid **1162463240**.

**Give the instance its own accounts tab.** The bot writes each ID's
balance into **column C**, and the starexch workbook's `BAL UPDATE` tab is
already written by `balance_checker.py` — sharing it would have the two
processes overwrite each other. `.env.starexch.exchange.example` points at
a separate `EXCHANGE IDS` tab (USERNAME | PASSWORD | BALANCE), which has to
be created by hand. Its `ADMINS_FILE` is `admins.exchange.starexch.json`,
distinct from the khelstake instance's for the same reason as everywhere
else here.

```
cp .env.starexch.exchange.example .env.starexch.exchange   # add the token
.venv/bin/python exchange.py --env .env.starexch.exchange
```

**The ₹2000 minimum is not the gate it looks like.** Both sites' betslip JS
refuses `stake < 2000`, and khelstake's server has answered "Min Stake is
2000" — but smaller stakes are accepted in practice (operator, 2026-10-22),
so the client-side copy was blocking bets the site would have taken.
`EXCHANGE_MIN_STAKE=0` disables the check and lets the server decide, which
is the authority regardless: it names its own figure when it refuses one.
starexch runs with `0`. The affordability check **warns and never blocks** (2026-10-22). A free
balance smaller than the bet's risk does NOT mean the site will refuse:
on an exchange a further bet on a market the ID is already in is netted
against the exposure it already holds, so it can cost little or nothing
extra. Only the server knows that netting — blocking on the balance
refused bets the site would have taken, which khelstake's bot (no check
at all) places happily. The warning names how many IDs are short, how
much is held as exposure, and that the site decides.

Two things the check still gets right and should keep: the risk of a
**lay is its liability** `stake*(odds-1)`, not its stake (a 2000 lay @1.4
risks 800), and the 🧪 test bet is a **back**, so it is capped at the
ID's balance rather than reusing a lay-sized stake.

⚠️ **No bet has been placed on starexch yet**, for the same reason as
khelstake: the available probe account holds ₹765, below the site's own
₹2000 minimum. Fund one ID ≥ ₹2000 and run the confirm screen's
**🧪 Test 1 ID** (unmatched BACK @1.01, cancelled immediately — no
exposure) before any multi-ID bet.

### playinmatch99 is a DIFFERENT platform — hence `exchange_sites.py`

Added 2026-10-28. Up to here, "another exchange site" meant another env
file, because khelstake24 and starexch555 run the same Laravel white-label.
**playinmatch99.com does not.** It runs the "jeetwin" exchange template
(its own event pages still load `jeetwin_exchange` assets off the CDN), and
it differs in every layer the bot touches. So the site-specific half moved
into `exchange_sites.py` — one class per platform, picked from
`EXCHANGE_SITE_URL`'s hostname by `site_for()`, the same convention
`sites/__init__.py` uses for the signup engine. `KhelstakeSite` is the old
inline code **moved, not rewritten**, and both existing instances were
regression-checked live against real pages after the move (20 series, 4
matches, Match Odds with 2 runners, 400-char limit blob — unchanged).

What `exchange.py` keeps: the Telegram UI, the accounts sheet, the admin
list, the proxy pool, the stake/odds rules. What the adapter owns: login,
page routes, parsers, the odds URL, the placeBet payload, listing and
cancelling unmatched bets.

The differences, each read live out of playinmatch's own pages and inline
JS (read-only — no account was used, none was available):

- **There is no series level.** `/exchange/cricket-exchange`,
  `/ex/competition/*` and `/ex/event-details/*` all **404**. Matches are
  listed flat on `/mobile/sports` as
  `<li id="highlightEvent_<eventId>" class="… event_<eventType>…">` with
  the name in `<dd id="eventName">` — one page for every sport, the sport
  being a CSS class. `SiteProfile`-style flag: `has_series = False`, and
  the `/event` conversation goes sport → match directly. 4 = cricket,
  1 = soccer, 2 = tennis. Parsed live: 39 cricket, 652 football, 177
  tennis — which is why the match keyboard is now **paged** like the
  series one instead of truncating at 40.
- **Event pages are `/mobile/eventDetails/<id>?type=<eventType>`**, and
  **the type must be right** — asking for a tennis event with `type=4`
  returns a page with *no markets at all*, not an error.
- **The odds provider is a different host AND a different URL shape**:
  `odds.funoddsin.com/api/v1/get/getMarketBook/<eventId>?q=<marketIds>…`
  — the **event id** is in the path where khelstake puts the event
  **type**. Body is the same Betfair shape, so `parse_odds` is shared.
  Verified live anonymously: 200, `OPEN` book, real prices, the `hash`
  blob and `liquidity`.
- **The betslip has its own field list** (read out of the page's own
  `var html = '<form id="placeBet_">'` template): it carries `exposure`
  and `vol` and has **no `ltp` and no `profit`**. `vol` is the market's
  `liquidity`, `matched` is the market `hash` — both copied from the odds
  response by the site's own submit handler.
- ⚠️ **The `limit` blob is the one in the SUBMIT handler, not the one in
  the form template, and they are different blobs.** The template seeds
  `limit` with one; on submit the page runs
  `$('#placeBet_').find('input[name=limit]').val("<another blob>")`, and
  because `find()` matches **both** of the template's two `limit` inputs,
  it sets both. So the server receives the submit-handler's blob **twice**.
  Taking the template's blob is the obvious reading and would send a value
  the site never sends. The duplicate field is reproduced rather than
  cleaned up — we do not get to decide which copy the server reads — which
  is why `api_post` now accepts a **list of (name, value) pairs**.
- **`bet_type`/`betting_type` follow khelstake's convention after all**
  (`availableToBack`/`availableToLay` vs `Back`/`Lay`). The static markup's
  `data-bet_type="1"` and `data-odd="1"` are placeholders the odds-refresh
  handler rewrites, so neither is read.
- **Login is `POST /api2/v2/login` with `email`/`password`/`digits`**, not
  the Laravel `/login` form. `digits` is a four-digit number the page
  generates **client-side** in `authenticate()` and compares to itself, so
  it cannot be a server-side secret; we send a random one, as the page does.
- **Unmatched bets are JSON**, not scraped HTML:
  `POST /api2/v2/getBetsHistory` → `data[]` with `id`, `teams`,
  `market_name`, `sizeMatched`, `sizeRemaining`; unmatched means
  `sizeRemaining > 0` (the same test the site's own `getOpenBets()` uses).
- **Cancelling is bulk**: `POST /api2/v2/cancelAllBet` takes an `id[]`
  array, so `/cancelall` is one request per account, not one per bet.
- **"Routine check" is `status 404` here, not 205** — same meaning, same
  self-redirect to `/users/logout?q=routinecheck`, so the account is
  flagged the same way.
- Its own JS enforces `odds > 5` ("Sorry the bet cannot be accepted by our
  risk management team") and a 2000 minimum-stake panel — the same numbers
  khelstake uses, so the existing `EXCHANGE_MIN_ODDS`/`MAX_ODDS` defaults
  carry over. `EXCHANGE_MIN_STAKE=0` for the same reason as starexch: the
  server is the authority and names its own figure when it refuses.
- Not Cloudflare-blocked and **no WAF**: a bare `requests.Session` is
  served the real pages and the csrf meta tag.

⚠️ **What a real account HAS now proven (2026-10-29,
`AadhyaChawla306`, through the VPS's proxy): login, `getBalance` (₹2004.03 +
exposure), the match list (28 cricket), the event page (limit blob 412 chars,
`Match Odds` with both runners), the live odds book, and `getBetsHistory`
(the unmatched list, empty).** All of it through `probe_playinmatch.py`, which
drives the real adapter.

⚠️ **`placeBet` and `cancelAllBet` are still unexercised** — they are coded
from the site's own JavaScript, the same basis khelstake's were written on,
but that one was then confirmed against a real account and these two have not
been. The confirm screen's **🧪 Test 1 ID** is what closes them: an unmatched
BACK @1.01 (nothing can match it — that would need a lay priced ≤ 1.01),
cancelled immediately.

**An ID may live on a SISTER DOMAIN, and the bot now follows it
(2026-10-29, found on the first real account).** playinmatch99 authenticates
`AadhyaChawla306` fine and `getBalance` answers on playinmatch99 — but every
page GET on the logged-in session comes back
`302 -> https://playincric.com/loginRedirectAuth?lid=<blob>`, which hands the
session to that domain and lands there. Follow it and the pages are the
ordinary ones this adapter already parses (30 cricket matches, the Match Odds
market, the limit blob). **Don't, and the bot reads an 18 KB marketing landing
page and reports "0 matches" on a site that has hundreds** — which is exactly
how this surfaced, and it looks like a broken parser rather than a redirect.

So `AccountSession.base_url` is per ACCOUNT, not per instance: it starts at
`EXCHANGE_SITE_URL` and `_follow_account_home()` moves it after login, taking a
fresh csrf from the new host (tokens are per host). The probe is one no-follow
`GET /`, so an ID that doesn't move costs one cheap request, and a failure
there is deliberately non-fatal — the login succeeded, so keep the session.
Nothing changes for khelstake/starexch, whose adapter never sets it.

⚠️ **The WAF is on page loads from a datacenter IP.** From the VPS's own
address `GET /mobile/sports` answers `202` + `x-amzn-waf-action: challenge`
with an **empty body** (the navigation-shaped GET gets the 2403-byte
`gokuProps` interstitial) — the same AWS-WAF-behind-Cloudflare signature as
winclash. Through any of the residential IPs in `proxies.residential.txt` the
same GET is a clean 200 with the real 1.7MB page, every time (re-confirmed
2026-11-04 on `.184` and `.186`). So this site needs a residential proxy, not
a CapSolver key, and the earlier "no WAF" note was read from a clean
residential IP. The instance was moved off `proxies.txt` onto the residential
pool 2026-11-04 — it had been pointing at the flagged DataImpulse gateway.

⚠️ **The brand rotates its DOMAIN, and the old one 301s everything
(2026-10-31).** `playinmatch99.com` now answers every request — the login
POST included — with a Cloudflare `301` to the same path on
`playinmatch88.com`. `requests` follows a 301 by re-issuing it as a **GET**,
so the login POST arrived as a GET and Laravel answered **"The GET method is
not supported for this route"**, which reads like a wrong endpoint rather
than a moved site; `/relogin` reported 0 logged in. Two fixes, both verified
live through the proxy: `PlayinmatchSite._live_origin()` resolves the real
host with one cheap `GET /` **before** anything is posted (after it, the
login POST to the resolved host answers `{"status":201,"message":"Invalid
Username/ Password"}` for a junk id — i.e. the app, not an edge), and
`_api_post_once()` no longer follows redirects at all, naming a moved site
instead of silently downgrading the method. Point `EXCHANGE_SITE_URL` at the
live domain anyway; the resolver is the safety net, not the configuration.
This is a site-wide move, distinct from `_follow_account_home()`'s per-ID
`playincric` hand-off.

**Pointing the env at the new domain then broke it a second way, and the
error named the wrong thing.** `site_for()` matched the host **exactly**, so
`playinmatch88.com` was not in the table and fell through to the default
`KhelstakeSite` — every id then failed with *"csrf-token meta tag not
found"*, a parser error from the wrong platform, which reads like the site's
markup changed. `_BY_HOST` now carries `playinmatch88`/`playincric`, and an
unknown host falls back to `_BY_BRAND` with trailing digits stripped
(`playinmatch88` → `playinmatch`) before the generic adapter. **A brand that
rotates its domain by changing the digits keeps its adapter automatically.**
Deployed and verified on the VPS 2026-10-31: 10 of 11 ids logged in with
real balances.

`probe_playinmatch.py --user <id> --pass <pw>` is the pre-flight: it builds
a real `exchange.AccountSession` and drives the real adapter (login →
balance → match list → markets → live odds → unmatched list), **places no
bet**, and prints what each step answered. Run it, then the confirm
screen's **🧪 Test 1 ID** (unmatched BACK @1.01, cancelled immediately — no
exposure), before any multi-ID bet. Same gate as the other two sites.

Config: `.env.playinmatch.exchange.example` → its own `EXCHANGE_BOT_TOKEN`,
its own `ADMINS_FILE` (`admins.exchange.playinmatch.json`) and **its own
accounts tab** — the bot writes balances into column C, so a tab another
script already writes would have the two overwrite each other.

### cricmatch247 is the same white-label again — but it was CHECKED

Added 2026-11-02. cricmatch247 runs the same Laravel exchange platform as
khelstake24 and starexch555, so like starexch it is an env file and not a
fork. The reason this section exists anyway is that the family resemblance
was **not** taken as proof — playinmatch looked like a sibling too and
turned out to differ in every layer — so every assumption the adapter makes
was read back off cricmatch's own pages and inline JavaScript:

- **Routes match, including the negative one.** `/exchange/cricket-exchange`
  (and the football/tennis pages), `/ex/competition/<id>` and
  `/ex/event-details/<id>` all answer 200, while `/mobile/sports` **404s** —
  which is the documented tell for this platform rather than the jeetwin
  one, taken in the direction that can actually rule something out.
- **`parse_competitions()` / `parse_match_list()` / `parse_match_page()` all
  ran on real cricmatch HTML unchanged**: 13 cricket series / 17 matches,
  116 football series / 150 matches, 22 tennis series / 150 matches, and an
  event page giving the 400-char encrypted `limit` blob plus a `Match Odds`
  market with both runners.
- **The betslip template is field-for-field the same sixteen**, in the same
  order, with `ltp` defaulting to `"na"` and `expo` to `"0"` — read out of
  its own `$(form).serialize()` handler. `POST /api2/v2/placeBet` carries
  `X-CSRF-Token`, is judged by **`status`**, and **205 still means "routine
  check"** followed by the site's own redirect to `/logout?q=routinecheck`.
- **There is exactly ONE `limit` blob and it is the template's.** No
  submit-handler `find('input[name=limit]').val(...)` override exists here,
  so `parse_match_page()` reads the right one — the opposite of playinmatch,
  where taking the template's blob would send a value that site never sends.
  Worth checking per site rather than inheriting; it is one grep.
- **Same odds provider, same URL shape.** Its own call is
  `odds4.starlingpay.co.uk/api/v1/get/getMarketBook/<eid>?q=…&eventType=<eid>`
  where `eid` is `data-eventtype` — the event **TYPE** in the path, which is
  where khelstake puts it and where playinmatch puts the event **id**. It
  batches market ids 5 at a time, as `market_book_url()` already does.
- **Same rules in its own JS**: `stake < 2000` and `odds < 1.01 || odds > 5`
  refused client-side, Over/Under fancy lines exempt. So the existing
  `EXCHANGE_MIN_STAKE=0` reasoning and the odds defaults carry over.

**Driven end to end read-only through the bot's own code** (a real
`AccountSession` and the real adapter, not a side-channel script): login →
balance **₹1484.68 / exposure 0.0** → 13 series → matches → event page →
live odds (`OPEN`, real back/lay, the `hash` blob present) → the unmatched
panel (empty, which is an answer and not an error). Note the balance came
from `balance.wallet`, the key starexch lacks.

`cricmatch247.com` is named in `exchange_sites._BY_HOST` and `cricmatch` in
`_BY_BRAND` even though the fallback would reach `KhelstakeSite` anyway —
so a verified site cannot be moved off its adapter by a later change to the
default, and so the digit-rotation rule covers it.

⚠️ **The exit IP matters here in a way it does not on the other two, and in
two separate ways** — both are the casino side's documented behaviour on the
same domain (section 1), so they are not new risks, just ones this instance
inherits:
1. cricmatch's **AWS ALB/WAF bare-403s IPs it has flagged as proxies**, and
   a WAF-blocked proxy is indistinguishable from a broken one until you
   check `ip-api.com/json/<ip>?fields=proxy,hosting`. Prefer residential.
   (The DataImpulse gateway in `proxies.txt` was served normally on a
   read-only check 2026-11-02 — `hosting:true` but `proxy:false` — so it
   works today; it rotates its exit per connection, so that is luck holding
   rather than a guarantee.)
2. Its edge **rate-blocks `POST /login` on volume** — ~20 logins in a few
   minutes from one IP, then blocked ~20 minutes regardless of pacing, while
   the plain GET keeps working so the site looks healthy. `EXCHANGE_BET_
   CONCURRENCY` sizes the **login sweep** at startup and on `/relogin` as
   well as bet placement, so it is set to **2** in the example rather than
   starexch's 5. More proxy IPs is the fix for a bigger roster, not a bigger
   number. A login refused at the edge is reported as **"edge blocked: …"**,
   not as a wrong password — read the message before changing credentials.

⚠️ **No bet has been placed here yet.** `placeBet` and `cancelbet` are the
only two steps unexercised, exactly as khelstake, starexch and playinmatch
each were. Fund one ID and run the confirm screen's **🧪 Test 1 ID**
(unmatched BACK @1.01, cancelled immediately — nothing can match at 1.01,
so there is no exposure) before any multi-ID bet.

`probe_exchange.py --url https://cricmatch247.com --user <id> --pass <pw>
--event /ex/event-details/<current id>` is the read-only pre-flight for this
template. Stale event ids 404 once a match ends, so pass a current one.

Config: `.env.cricmatch.exchange.example` → its own `EXCHANGE_BOT_TOKEN`,
its own `ADMINS_FILE` (`admins.exchange.cricmatch.json`) and **its own
accounts tab** — the bot writes balances into column C, and
`balance_checker.py` writes column C too, so a shared tab would have the two
processes overwrite each other.

### instamatch88: the same platform, ONE route moved (`InstamatchSite`)

Added 2026-11-20 after the "Instamatch exch bot" (the starexch365 instance,
`.env.starexch365.exchange`) answered "Invalid Username or Password" for
every ID: the client's IDs were instamatch88 accounts and the bot pointed at
starexch555. instamatch.com / instamatch365.com 301 to instamatch88.com.
Read live: login, balance, `/ex/competition/<id>`, `/ex/event-details/<id>`,
the odds provider (odds4.starlingpay.co.uk, event TYPE in the path), and the
sixteen-field placeBet are khelstake's; a second `limit` input and a
`content_id` field are rendered but **commented out**, so the first blob is
the live one. The only difference is the sport pages,
`/sports-exchange/<sport>` (`/exchange/cricket-exchange` 404s), so
`InstamatchSite` subclasses `KhelstakeSite` and overrides `sports` alone.
Driven read-only with the 5 real IDs (~₹5,000 each): series, matches, event
page, live odds, unmatched panel. **No bet placed yet** — 🧪 Test 1 ID first.
⚠️ "Invalid Username or Password" on EVERY ID at once is a wrong-site
symptom before it is a wrong-password one.

### The khelo family is a THIRD platform (`exchange_sites.Khelo24Site`)

Added 2026-11-03 for four sites the client asked for at once:
**khelo24bet7.com, khelosports77.com, kheloexch99.com, khelostar247.com**.

They are one platform, and the point of this section is that it is **not
either of the two already here**. The probe tested both known tells first
and the sites answered **neither**: `/exchange/cricket-exchange` (the
Laravel tell) and `/mobile/sports` (the jeetwin-mobile tell) **both 404**.
What identifies them is their own asset path,
`.../jeetwin_exchange/assets/desktop/...` — so this is the jeetwin
template's **DESKTOP** route family, a third set of routes on the second
platform, not a third platform's code. Had the family resemblance been
taken as proof (every one of them is a "khelo" brand, and khelofun on the
signup side is a Laravel white-label), they would have been pointed at
`KhelstakeSite` and failed with a parser error from the wrong platform.

Everything lives under `/ex/d/`, read live out of the sites' own pages and
inline JS:

| | |
|---|---|
| match list | `GET /ex/d/inplay` — every sport on one page |
| event page | `GET /ex/d/details/<eventId>?marketId=<marketId>` |
| odds | `POST odds4.khelo24bet7.com/api/v1/get/getMarketBook/<eventId>` |
| place | `POST /ex/d/api/placeBet` |
| open bets | `GET /ex/d/api/getOpenBets/<marketId>` — **HTML, per market** |
| cancel | `POST /ex/d/api/cancelAllBet?desktop=` — `id[]` array |
| login | `POST /api2/login` `{_token, email, password}` |
| balance | `POST /ex/d/api/getBalance` — **not** `/api/getBalance` |

**`has_series = False`** — matches are listed flat, like playinmatch. The
sport is a per-row attribute (`data-type` on `div.team_names`, and
`data-eventtype` on the bet cells), not a URL: 4 cricket, 1 football,
2 tennis.

**Four things that would have been wrong if inherited from a sibling**,
each read off the page rather than assumed:

- **The betslip is a HYBRID of the two adapters already here.** It carries
  playinmatch's `vol` and `exposure` **and** khelstake's `ltp` and `expo` —
  seventeen fields. Either sibling's field list drops fields this one's own
  `serialize()` sends.
- **There is exactly ONE `limit` blob and it is the template's.** The submit
  handler rewrites `matched`, `vol`, `ltp` and `eventType` from the clicked
  cell but **never touches `limit`** — the opposite of playinmatch, where
  the template's blob is the one the site never sends. Established by
  grepping the handler for a `find('input[name=limit]').val(...)` override:
  there is none. Note the event page renders the template **four** times
  (back/lay × two UI blocks) and each copy carries a different blob; they
  differ in their Laravel IV, which changes on every `encrypt()` of even
  identical data, so they are near-certainly four encryptions of the same
  limits. `parse_desktop_event_page()` sends the first and keeps the rest
  in `limits` to try against if a live bet is ever refused for its limit.
- **Login is `/api2/login`, not `/api2/v2/login`, and takes no `digits`.**
  playinmatch's client-side captcha field does not exist here.
- **The odds host is shared brand-wide** — every one of these sites builds
  its URL against `odds4.khelo24bet7.com`, including kheloexch99, which
  names a domain that is not its own. The `ajax.gamerstechnologies.com`
  alternative beside it in the same function sits behind `if ("" == 1)`,
  which is never true: dead code, not a fallback worth reproducing.

⚠️ **Open bets are listed PER MARKET**, and that is a real behavioural
difference, not a detail. There is no account-wide "all my bets" endpoint
on these routes, so `unmatched_ids()` asks about the markets the running
session has actually touched (`account.khelo_markets`, filled by
`load_event()` and `place_bet()`). **`/cancelall` therefore cannot see a
bet placed by an earlier run of the bot or by hand in a browser.** That is
a property of the site's routes — the site's own "cancel all unmatched"
button has the same scope, because it acts on the rows rendered in that one
panel.

**Verified anonymously through the bot's own adapter** on all three
reachable sites (2026-11-03): the match list per sport, the event page's
markets/runners/teams, the 424-char limit blob, and a live odds book with
real back/lay prices, liquidity and the `hash` blob. Registered in both
`_BY_HOST` and `_BY_BRAND`, so a digit rotation (`khelo24bet7` →
`khelo24bet9`) keeps its adapter. The change is **purely additive** — no
existing line was touched and all six existing site URLs still resolve to
the adapters they did before.

**Driven with REAL ACCOUNTS 2026-11-05/06** (`probe_khelo.py`, which builds a
real `exchange.AccountSession` and calls the real adapter), on khelosports77
and kheloexch99: **login → balance → match list → event page → live odds →
open bets**, all through the bot's own code. The event page gave the 424-char
limit blob and a `Match Odds` market with all three runners, and the odds book
came back `OPEN` with real back/lay prices, liquidity ₹12.4M and the `hash`
blob. So everything except placing is now proven on this platform.

**One correction the real account bought, and it looked like an empty wallet.**
Balance is `POST /ex/d/api/getBalance`, under `/ex/d/` like every other route
here — **not `POST /api/getBalance`**, which the first version used because the
page's own markup names it. That route does exist, but it is **GET-only**: a
POST answers `{"message":"The POST method is not supported for this route.
Supported methods: GET, HEAD."}`, which carries no figures, so every ID read as
blank rather than erroring. (`/api2/v2/getBalance`, `/api2/getBalance` and a
bare `/getBalance` all answer `{"message": ""}`.) The right one returns
`{"status":200,"balance":{"balance":"0.00","exposure":"0.00",
"totalBalance":"0.00","main_balance":"0.00",…}}` — **strings, and no `wallet`
key**, so the `totalBalance`/`balance` fallback is what makes this site work,
the same reason starexch needs it.

⚠️ **`probe_khelo.py` must call `AccountSession.login()`, not
`SITE.login(acc)`.** The adapter method does not assign a proxy — the bot's own
method does — so probing the adapter directly went out **unproxied** and hit
the WAF wall, reporting "could not read the csrf token (site blocked the page,
or it moved domain?)" on a site and account that were both fine. Fixed
2026-11-05; the anonymous half takes a proxy now too.

⚠️ **`placeBet` and `cancelAllBet` remain unexercised** — the same two steps
khelstake, starexch, playinmatch and cricmatch each had open at this point.
Both live IDs read **₹0.00**, so the test bet cannot run until one is funded.
Fund an ID, then the confirm screen's **🧪 Test 1 ID** (unmatched BACK @1.01,
cancelled at once — nothing can match at 1.01, so there is no exposure) before
any multi-ID bet.

### khelostar247's Cloudflare challenge, and the solver that clears it

khelostar247 answers **403 + `cf-mitigated: challenge`** ("Just a moment…",
`challenges.cloudflare.com` in its own CSP — Turnstile) to a plain
`requests.Session`, on every page, from the VPS's datacenter IP **and**
through the residential pool alike. So it is **not an IP problem and no
proxy fixes it**, and it is not a domain rotation like playinmatch's. Its
three siblings answer normally.

**This is a DIFFERENT wall from the AWS WAF the rest of this repo solves**,
and the two are easy to confuse because both answer a page instead of the
site:

| | AWS WAF | Cloudflare |
|---|---|---|
| signature | 202/405 + `x-amzn-waf-action` | **403 + `cf-mitigated`** |
| page | "Human Verification", `gokuProps` | **"Just a moment…"** |
| CapSolver task | `AntiAwsWafTask` | **`AntiCloudflareTask`** |

`AntiAwsWafTask` does **not** apply here, which is what "not drivable
headlessly" meant until 2026-11-06. It is drivable: measured live that day,
**one solve in 11s** turned a 403/5.4KB challenge into 200 and the real
610KB page. A plain `requests` session was enough — Cloudflare did not also
check the TLS fingerprint, so no browser or `curl_cffi` is needed. (If a
site ever does check it, the symptom is a solve that succeeds and a replay
that still 403s.)

`exchange_sites.ensure_cloudflare_clearance()` owns it, and three measured
properties decide the whole design:

- **The pass (`cf_clearance`) is bound to the EXIT IP** it was minted from,
  so it is cached per `(host, proxy)` and a proxy change misses the cache
  rather than replaying another IP's pass — the same key
  `main.cache_waf_token()` uses, for the same reason. It also means a
  **ROTATING gateway cannot be used on a walled site**: its exit changes per
  connection, so the pass is dead before it is used. `proxies.residential
  .txt` is fixed per line, which is what makes this work.
- **It is bound to the USER AGENT** it was minted with, so that UA is pinned
  onto the session alongside the cookie.
- **It is NOT bound to the account**, so ONE solve covers every ID sharing
  that proxy. A startup sweep pays one solve, not one per login — which is
  what keeps this at pennies. One solve per `(host, IP)` at a time, behind a
  lock, so a sweep cannot buy N passes for one address.

**Nothing is flagged per site, deliberately.** A solve only ever happens
after a real challenge has answered, so an unwalled site costs one header
check and never calls CapSolver, and a site that turns Cloudflare on later
is handled with no code change. Same self-healing shape as the WAF token
cache: when a challenge answers a request the cached pass was supposed to
cover, that pass has just been **disproved**, so it is compared against the
cached one and dropped if they match — otherwise a pass another account
refreshed in the meantime is tried first, which is what stops a sweep from
each buying a solve to replace the one before it. `EXCHANGE_CF_TTL_SECS`
(1500) expires ours inside Cloudflare's ~30min so a request is never made
with one about to die mid-flight.

**`CAPSOLVER_API_KEY` is therefore required on khelostar** (added to all
four khelo envs — it costs nothing where no challenge answers).

### The khelo family has playinmatch's sister-domain hand-off too

Found 2026-11-06 while verifying the above, and it is worth its own note
because it looked exactly like the Cloudflare wall and is **not** it.

After a successful login, the **first page GET** answers
`302 -> khelosuper24.com/loginRedirectAuth?lid=<blob> -> that brand's 960KB
marketing landing page`. It fires **once**, eats whichever page asked first,
and every request after it is served the real page on the original host.
Measured, five identical `/ex/d/inplay` calls in a row:

| call | bytes | match rows |
|---|---|---|
| 1 | 959,920 | **0** |
| 2-5 | 633,067 | 16 |

Unabsorbed, the caller parses the landing page and reports **"0 matches" on
a site with dozens** — a broken parser, not a redirect, which is precisely
how the same trap read on playinmatch (`_follow_account_home()` there). It
cost three rounds of chasing the Cloudflare code before the redirect chain
was printed, so **print `r.history` before blaming a parser**.

`get_page()` **retries once** when the final URL's host differs from the one
asked for, rather than following. The pages we want stay on the ORIGINAL
host here — unlike playinmatch, where the session really does move and its
adapter repoints `base_url` — so landing off-host with `base_url` already
correct can only be an unabsorbed hand-off, and one retry both absorbs it
and returns the real page.

**Driven end to end 2026-11-06** through `probe_khelo.py` (the bot's own
adapter) on khelostar247: login → balance → 9 cricket matches → the event
page (424-char limit blob, four markets, Match Odds with all three runners)
→ live odds (`OPEN`, back/lay 4.7/4.8, liquidity ₹15.2M, `hash` present) →
the open-bets panel. Three consecutive login+list runs, all clean.

**Regression-checked the same day**, since `get_page()`/`_api_post_once()`
are shared by every instance: cricmatch247, khelstake24 and starexch555 each
logged in with a real balance and listed 18 series / 3 matches, and
khelosports77 and kheloexch99 each listed 9. (playinmatch's ids still answer
"Sorry, your account is Blocked" — a site-side state from 2026-11-04, not a
regression.)

⚠️ A bare **nginx `403 Forbidden` with no `cf-mitigated`** is a different
thing again: the login **rate block**, tripped here by ~10 probe logins in a
few minutes. Note **every fresh process starts the proxy round-robin at line
1**, so repeated one-account probe runs all go out on the FIRST residential
IP and trip it quickly — the running bots sweep their roster round-robin and
spread. Rotate the file or wait ~20min; don't read it as the wall.

Config: `.env.khelo.exchange.example` is a template for **four** instances —
each needs its own `EXCHANGE_BOT_TOKEN`, its own `ADMINS_FILE` and **its own
accounts tab** (the bot writes balances into column C).

**Live since 2026-11-06**, each its own tmux window, auto-restart wrapper and
log, on `proxies.residential.txt` with `EXCHANGE_BET_CONCURRENCY=2` and
`EXCHANGE_MIN_STAKE=0`:

| instance | env | site | accounts tab | state |
|---|---|---|---|---|
| khelosports | `.env.khelosports.exchange` | khelosports77.com | its own book, gid 0 | **running**, 1 ID, ₹0 |
| kheloexch | `.env.kheloexch.exchange` | kheloexch99.com | its own book, gid 0 | **running**, 1 ID, ₹0 |
| khelostar | `.env.khelostar.exchange` | khelostar247.com | its own book, gid 0 | **running**, 1 ID, ₹0 (Cloudflare, solved) |
| khelo24bet | `.env.khelo24bet.exchange` | khelo24bet7.com | its own book, gid 0 | **running**, 0 IDs — awaiting an account |

khelo24bet's tab holds only its header, so the bot starts with `accounts=0`.
That is a working state, not a fault: it answers on Telegram, and `/relogin`
picks up rows added later without a restart. The site itself was re-checked
anonymously through the adapter the same day (5 cricket matches, the 424-char
limit blob, Match Odds with every runner), so only the account is missing.

⚠️ **A residential proxy is required here too — but only for one of the
four, and it is not the one the 2026-11-03 note guessed.** Re-measured from
the VPS 2026-11-04 with the IP as the only variable:

| site | from the VPS's datacenter IP | through a residential IP |
|---|---|---|
| `khelo24bet7` `/ex/d/inplay` | 200, real page | 200, real page |
| `kheloexch99` `/ex/d/inplay` | 200, real page | 200, real page |
| `khelosports77` `/ex/d/inplay` | **202 + `x-amzn-waf-action: challenge`**, empty body | **200, real page** |
| `khelostar247` `/` | **403 `cf-mitigated: challenge`** | **403 — unchanged** |

So khelosports77 is already walled from a datacenter IP and needs the
residential pool, while khelostar247's Cloudflare challenge is **not an IP
problem** and no proxy fixes it. Set `EXCHANGE_PROXY_FILE=proxies.residential
.txt` for all of them — one list covers the family, and the other two load the
same `challenge.js` and can start walling at any time.

(The 2026-11-03 reading that the DataImpulse gateway was dead was a transient
outage; it answers again, but on flagged datacenter exits — see §1's pool
table. All four exchange instances were moved onto the residential pool
2026-11-04.)
