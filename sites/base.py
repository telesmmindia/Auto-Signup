"""Per-site profile: everything that differs between the sites this driver
supports, so the shared engine in main.py stays site-agnostic. One profile
lives in sites/<site>.py; the registry in sites/__init__.py selects one by URL.

To add a site, copy an existing sites/<site>.py, capture its selectors with
inspect_form.py, and register it in sites/__init__.py -- no engine edits. See
the "Multi-site support" section of CLAUDE.md."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SiteProfile:
    """Site-specific selectors + behavior flags. The engine reads these instead
    of hardcoding per-site markup."""

    key: str                       # short id, e.g. "cricmatch"
    hostnames: list                # host substrings that map a URL to this site
    sel: dict                      # this site's selectors (single values)

    # Redirect-only domains: {alias host: real host}. A URL on an alias is
    # rewritten to the real host before anything is sent (canonical_url()),
    # because a 301 turns the register POST into a GET -- starexch365 ->
    # starexch555 failed every signup with "Register rejected: {'message':
    # ''}" (INCIDENTS 2026-12-22). The alias must also be in `hostnames` so
    # the URL still resolves to this profile (and /userstats to this site).
    host_aliases: dict = field(default_factory=dict)

    # Register trigger: "modal" (a JOIN button opens an in-page modal, e.g.
    # cricmatch) or "forced_join" (Khelo: several REGISTER buttons, one visible,
    # force-click it -- a game overlay intercepts a plain click).
    register_trigger: str = "modal"

    # Does the register form have a real T&C checkbox to tick? (Khelo renders it
    # pre-checked and it isn't a real <input>, so there's nothing to click.)
    has_terms_checkbox: bool = True

    # Path the signup form lives at, used only when register_trigger ==
    # "page_url" (winclash: /join-now). Navigated to from the already-loaded
    # homepage rather than fetched cold -- see open_signup_modal().
    register_path: str = "/join-now"

    # How the signup OTP is entered.
    #   "digits" -- cricmatch/spin24star: N single-character boxes, one
    #               element per digit, so the DOM itself says how long the
    #               code is (len == locator.count()).
    #   "single" -- winclash: ONE <input maxlength=6>. The element count is
    #               1 regardless of code length, so otp_length below is the
    #               only thing that knows how many digits to ask for.
    otp_mode: str = "digits"

    # How many digits the signup OTP has. Only consulted when
    # otp_mode == "single" (in "digits" mode the box count is authoritative
    # and this is ignored, so existing sites are unaffected).
    otp_length: int = 6

    # How long to wait for the OTP screen to resolve after clicking Verify.
    # cricmatch verifies in ONE call, so 10s is ample. winclash needs two
    # round trips (POST /api2/v2/confirmSignupOtp, then the page's own JS
    # re-clicks SIGN UP to POST /sign-up with the code) plus a 1s timer and a
    # full navigation to "/", so it gets a wider window.
    otp_outcome_timeout_ms: int = 10000

    # The URL path the page POSTs the signup OTP to, when its JSON reply is
    # worth reading. Set, submit_otp() judges the OTP step by that reply's
    # `statusCode` (otp_verify_ok_codes = registered, anything else = refused,
    # with the site's own message) instead of by whether the OTP screen went
    # away. None (the default) keeps the screen-based judgement every other
    # site has always had. spin24star needs it: its Verify is a SYNCHRONOUS
    # XHR that freezes the page while the server thinks, so the click itself
    # times out and the screen stays up -- both read as a failure for an
    # account the server had in fact just created.
    otp_verify_endpoint: str | None = None
    otp_verify_ok_codes: tuple = (201,)

    # Longest username the site's register form accepts, or 0 for "no limit
    # worth enforcing here". winclash's #userName carries
    # pattern="...{5,12}$", so gen_account() has to build a SHORTER username
    # than the first+last+tag default, which runs 13-15 characters.
    username_max_len: int = 0

    # Password rules, enforced by gen_password() so a generated password is
    # never rejected by the form's own JS before a request is even sent.
    # The defaults reproduce the original cricmatch policy (5-60 chars, at
    # least one digit, one special, both cases) exactly, so every existing
    # site keeps generating byte-identically shaped passwords.
    # winclash caps the field at 12 characters and dropped its
    # special-character rule (the check is commented out in its own JS), so
    # it takes a shorter, letters+digits-only password.
    password_min_len: int = 5
    password_max_len: int = 60
    password_needs_special: bool = True

    # User-agent string every browser context for this site must send, or
    # None to leave Playwright's own default in place (which is what every
    # site here used before, so none of them change).
    #
    # winclash needs one. Headless Chromium announces itself as
    # "...HeadlessChrome/..." in navigator.userAgent, and winclash's AWS WAF
    # flat-403s that string outright -- confirmed live 2026-08-29 by running
    # the same navigation twice, once with the default UA and once with a
    # real Chrome UA: the default got "403 Forbidden" as the page title on
    # the HOMEPAGE, never even reaching the signup form, while the real UA
    # got served the site. This is not fingerprint-evasion cleverness; it is
    # the one header that decides whether the site answers at all.
    user_agent: str = None

    # Lower-cased substrings that identify a "this mobile number is already
    # registered" rejection when the site has no dedicated element for it
    # (phone_taken_selector=None) and only says so through a toast. A match
    # promotes a generic `error` to the distinct `phone_taken` outcome, which
    # the continuous-signup loop treats as terminal-but-expected (record it,
    # move to the next number) rather than as a failure. Empty -> the
    # promotion never fires, which is every site that had this behaviour
    # before.
    phone_taken_texts: list = field(default_factory=list)

    # Lower-cased substrings of a register REJECTION that in fact means "the
    # SMS is on its way, slowly". funcrash answers a valid signup with
    # "Something went wrong. Please try again after sometime" -- and the OTP
    # still arrives about a minute later, while the number is now held, so a
    # retry only gets "already in use". A match makes
    # wait_for_register_outcome() open the page's own OTP step (what its
    # success handler would have done) and wait for the code instead of
    # failing. Empty -> never fires, which is every other site.
    otp_maybe_sent_texts: list = field(default_factory=list)

    # Lower-cased substrings of a register REJECTION that mean "this site is
    # refusing signups from this exit IP", not anything about the number. The
    # bot treats a match like a firewall 403: it rests the proxy and the next
    # signup goes out through a /proxypool backup. spin24star, 2026-11-11: 3
    # signups landed on one IP, then 4 different numbers in a row got
    # "Something went wrong. Please try again", then the firewall 403'd that
    # IP. Empty -> never fires, which is every other site.
    ip_refused_texts: list = field(default_factory=list)

    # Selector for the inline "mobile number already taken" error, or None if
    # the site surfaces it (if at all) through the generic result scrape instead
    # of a dedicated element (Khelo). Drives the distinct `phone_taken` status.
    phone_taken_selector: str = None

    # Selectors read_result() scrapes after submit (toasts / snackbars / inline
    # validation). Differs per site: Khelo errors are a top-right snackbar.
    result_selectors: list = field(default_factory=list)

    # Query-string param carrying this site's affiliate/referral code
    # (cricmatch: "btag"). Drives extract_referral_code().
    tracking_param: str = "btag"

    # The COOKIE the site sets when it is visited with that param, if it
    # credits the affiliate that way. Set it only where it has been read off
    # the wire -- it is what makes a signup count for the btag, and the
    # engine will navigate an extra time to make sure it is present.
    #
    # winclash: GET /?btag=223278 answers 302 -> /setcookie?btag=223278,
    # which sets `btag` (path=/, httponly, effectively permanent) and
    # redirects on to the site. Nothing else carries the code: /join-now's
    # markup contains the string "btag" zero times and the register POST
    # sends only the six form fields, so the COOKIE IS THE ONLY CHANNEL --
    # a register POST from a context without it is an unattributed signup.
    # None (the default) leaves every other site's behaviour untouched.
    tracking_cookie: str = None

    # Whether the live-casino selectors below are present/inspected for this
    # site. False -> casino/hedge/tournament commands refuse cleanly instead
    # of mis-clicking uninspected markup.
    supports_casino: bool = False

    # How to reach the Live Casino lobby.
    #   "nav_click"  -- cricmatch/khelofun: click the sidebar Live Casino
    #                   link. A hard page load is NOT safe there (confirmed
    #                   live: it lands on a logged-out-looking homepage).
    #   "direct_url" -- starexch: page.goto(casino_lobby_path). Confirmed
    #                   live 2026-08-19 that the session SURVIVES the load
    #                   there, and that no nav click works at all (every
    #                   candidate times out or silently no-ops).
    casino_lobby_mode: str = "nav_click"

    # Path used only when casino_lobby_mode == "direct_url". starexch groups
    # the lobby by PROVIDER, and the provider matters: "?p=All" surfaces a
    # third-party "Baccarat" whose table markup the engine cannot drive,
    # while "?p=evolution" lists the real Evolution tables (Baccarat A/B).
    casino_lobby_path: str = "/live-casino/?p=evolution"

    # How to open a game tile in that lobby.
    #   "text_click"         -- cricmatch: click a category tab, then the
    #                           tile's text.
    #   "go_to_casino_live"  -- starexch: the tile's clickable element is
    #                           div[onclick="goToCasinoLive(this)"] on the
    #                           tile IMAGE; the <p class="game__name"> label
    #                           is inert (clicking it silently does nothing).
    #                           There are no category tabs to click either --
    #                           the provider is already in the lobby URL.
    casino_tile_mode: str = "text_click"

    # How many digits this site's mobile field holds. Its <input> carries
    # maxlength, so anything longer is SILENTLY TRUNCATED by the browser --
    # typing a country-coded 919304199756 into winclash's 10-character field
    # leaves 9193041997, a different and entirely wrong number. The site then
    # (correctly) never says "already in use", and sends the OTP to a phone
    # nobody is holding, so the signup dies at the OTP step with no clue why.
    # normalize_phone() uses this to strip a leading country code / trunk 0
    # before anything is typed. 10 suits every site here (all Indian).
    phone_digits: int = 10

    # Country dialling code stripped from an over-long number, without the +.
    phone_country_code: str = "91"

    # Path the login form reliably lives on, relative to the site root, or
    # "" for "the homepage has it" (every site but winclash).
    #
    # winclash renders a login bar in the homepage header, but NOT
    # dependably: on a slower machine/link the same homepage load sometimes
    # finishes without #user_login ever becoming visible, which read as
    # "could not find the LOGIN button" and made the login look rejected.
    # /join-now carries the login form as part of the page itself, so it is
    # there every time. Confirmed live 2026-08-29 on both a laptop and the
    # production server.
    login_path: str = ""

    # How the login form's submit button is clicked.
    #   "click" -- an ordinary Playwright click (every site but winclash).
    #   "js"    -- call the element's own .click() from inside the page.
    # winclash needs "js" and force=True is NOT a substitute: a full-page
    # <div class="overlay overlay--active"> (the backdrop of its cashback
    # popup, z-index 201) sits over the header login bar, and a forced click
    # still dispatches at those coordinates, so the OVERLAY receives it and
    # the login silently never fires -- confirmed live 2026-08-29 by watching
    # the network: a forced click produced no request at all, while an
    # in-page .click() produced POST /api2/v2/login -> 200 immediately.
    login_click_mode: str = "click"

    # Whether an in-page fetch() of http_balance_path is a trustworthy proof
    # that the browser session is really logged in. This is deliberately
    # SEPARATE from supports_http_login, which means something stricter --
    # "a bare requests.Session can do this too". winclash's balance endpoint
    # answers perfectly from inside the page but is unreachable to `requests`
    # (its AWS WAF walls any client that hasn't run challenge.js), so it needs
    # exactly one of the two flags and not the other. login() accepts either,
    # so no existing site changes.
    verify_auth_in_page: bool = False

    # Lower-cased substrings that appear in this site's result/snackbar
    # elements but are NOT failures -- progress text the site shows while a
    # request is in flight. login() scrapes those same elements to surface a
    # real rejection ("Invalid Username or Password") promptly, so without
    # this a loader would be reported as the reason the login failed.
    # winclash renders "Please wait" the moment the login button is clicked,
    # which made every login fail with that as its message. Empty everywhere
    # else, so no existing site's judgement changes.
    benign_texts: list = field(default_factory=list)

    # Whether the LOGIN selectors alone are inspected. Split out from
    # supports_casino 2026-08-19: starexch's login is verified live while its
    # casino navigation is not (different markup), and the two used to be one
    # flag, so login() refused on a site whose login demonstrably works.
    # login() accepts either flag, so every existing site keeps working
    # unchanged with just supports_casino set.
    supports_login: bool = False

    # Whether this site walls ordinary page NAVIGATION behind an AWS WAF
    # interstitial (winclash: a plain GET of the homepage answers 202 with
    # x-amzn-waf-action: challenge, and /join-now can answer 405 + captcha).
    # When True, every flow that drives a browser here clears the wall before
    # looking for anything on the page -- otherwise login() spends its whole
    # timeout hunting a LOGIN button on an interstitial and reports "could not
    # find the LOGIN button", which is true but useless. False everywhere
    # else, where the check would be a pointless page evaluation.
    waf_on_navigation: bool = False
    # Override of waf_on_navigation for the no-browser page fetch
    # (main.http_get_page) only. None = follow waf_on_navigation, which is
    # every site but one. spin24star sets waf_on_navigation for its LOGIN /
    # casino path (its WAF escalates to a hard captcha on page loads after a
    # few automated logins, measured 2026-11-22) while its live --fast signup
    # bot runs through a per-connection ROTATING proxy, where a solved token
    # is bound to an exit IP that is already gone -- so that path must keep
    # its plain GET and never buy a solve. False keeps it byte for byte.
    http_waf_on_navigation: bool = None

    # How a live-table game is launched.
    #   "lobby"            -- cricmatch/starexch: open the Live Casino lobby,
    #                         then click the game's tile.
    #   "direct_game_url"  -- winclash: navigate straight to the site's own
    #                         launch redirect, skipping the lobby entirely.
    # winclash uses the direct route for two reasons, both confirmed live
    # 2026-08-29. First, its lobby tile is a <p class="playBtn casinoLink">
    # that only becomes visible on hover and is paginated behind a search box,
    # so clicking it is far more fragile than a URL. Second -- and this is the
    # money one -- the tile's own click handler REFUSES to launch anything
    # when the account's balance is zero (it opens an "add money" popup
    # instead), while the redirect URL below launches the table regardless.
    casino_launch_mode: str = "lobby"

    # URL template used only when casino_launch_mode == "direct_game_url".
    # Formatted with {id} and {provider}; read straight out of winclash's own
    # .casinoLink click handler.
    casino_launch_path: str = "/casinoRedirect?q={id}&provider={provider}&type=casino"

    # Provider slug and per-table numeric ids for the direct route above, as
    # the site's own /casinoGamesList returns them. Only the tables this
    # engine actually drives are listed -- add one by reading its id out of
    # that endpoint, never by guessing.
    casino_provider: str = "evolution"
    casino_game_ids: dict = field(default_factory=dict)

    # Per-table overrides of the two things above, for a site that carries
    # more than one GAME PROVIDER behind the same launch redirect. funcrash is
    # the first: its Baccarat tables are Evolution, but Mines is Spribe, which
    # launches with provider=spribe and lands on a completely different host.
    # Empty by default, so a single-provider site is unaffected.
    casino_game_providers: dict = field(default_factory=dict)

    # The host the launch redirect is expected to REACH. _open_game_direct
    # waits for it, and treats still being on the operator's own domain as a
    # refused launch. This used to be the literal string "evo-games.com" in
    # main.py, which made every non-Evolution client structurally unreachable
    # no matter how the profile was configured. Per-table overrides go in
    # casino_game_hosts (Spribe's Mines lands on spribegaming.com).
    casino_game_host: str = "evo-games.com"
    casino_game_hosts: dict = field(default_factory=dict)

    # Per-table override of casino_launch_path, for a site whose SLOTS launch
    # differs from its live-casino one. playcric365 is the first: its own
    # goToCasinoLive() (readable only from a logged-in session -- logged out
    # every site in this family stubs it to open the login modal) builds
    #   /playNow?q=<id>&provider=<prov>&type=<data-gametype>
    # i.e. a different PATH from winclash/funcrash's /casinoRedirect and
    # type=slots rather than type=casino. Empty by default, so every existing
    # site keeps casino_launch_path byte for byte.
    casino_game_launch_paths: dict = field(default_factory=dict)

    # Whether this site's register endpoint has been confirmed (live, via a
    # captured network trace + a raw curl replay -- see CLAUDE.md) to be a
    # plain JSON POST with no browser-only requirement (no JS challenge, no
    # WAF captcha), so --fast can skip Chromium entirely and hit it with
    # `requests`. False (e.g. spin24star, whose register POST is gated by an
    # AWS WAF CAPTCHA that only a real browser can solve) -> --fast falls
    # back to the normal Playwright flow for that site.
    supports_http_fast: bool = False

    # Path (relative to the site's origin) the register form's JS actually
    # POSTs to, used only when supports_http_fast is True.
    http_register_path: str = "/register"

    # Number of OTP digits the SMS code has, used only when supports_http_fast
    # is True (there's no DOM to count digit boxes in without a browser).
    http_otp_digits: int = 6

    # The register POST's WIRE FIELD NAMES, keyed by what this engine calls
    # them. cricmatch's Laravel form and winclash's differ purely in naming
    # (user_name vs username, mobile_number vs phone), so this is data rather
    # than a per-site branch in http_register_call(). Read off each site's own
    # form handler, never guessed.
    http_register_fields: dict = field(default_factory=lambda: {
        "username": "username", "email": "email", "password": "password",
        "phone": "phone", "otp": "otp", "token": "_token",
    })

    # Name of an extra field that carries a second copy of the password, when
    # the site's own form sends one (winclash: confirm_password). None -> not
    # sent, which is every site that predates this.
    http_confirm_password_field: str = ""

    # How the SMS code is redeemed over HTTP.
    #   "single_post" -- cricmatch: the SAME register POST, now carrying the
    #                    code, both requests the OTP and verifies it.
    #   "confirm_otp" -- winclash: the code goes to http_confirm_otp_path
    #                    first, and ONLY on its go-ahead is the register POST
    #                    repeated with the code. Read out of the site's own
    #                    #confirmSignupOtpBtn_ handler, which literally
    #                    re-clicks #signUpButton on statusCode 251.
    #   "verify_endpoint" -- spin24star: the code goes to the site's own
    #                    otp_verify_endpoint (the SAME one the browser path
    #                    already judges by) and THAT call completes the
    #                    registration -- there is no second register POST at
    #                    all. Read out of the page's own otpVerify(), which
    #                    redirects to / on statusCode 201.
    http_otp_flow: str = "single_post"
    http_confirm_otp_path: str = "/api2/v2/confirmSignupOtp"

    # "verify_endpoint" only: the wire name of the field carrying the code, and
    # any extra CONSTANT fields the site's own call sends alongside it.
    # spin24star sends path:'rg' -- one endpoint serves the registration, login
    # and forgot-password OTP flows, and that field is what picks the right
    # one, so omitting it would redeem the code against the wrong flow.
    http_otp_verify_field: str = "otp_input"
    http_otp_verify_extra: dict = field(default_factory=dict)

    # Path to GET for the csrf token and the session cookies. Empty -> the
    # site root, which is where cricmatch's register form lives. winclash's
    # signup is its own page, and that page is what its _token belongs to.
    http_csrf_path: str = ""

    # Lighter pages that carry the SAME session's csrf token, tried in order
    # only when the page above errors or times out. Empty -> no fallback, the
    # error is raised exactly as before. Added 2026-12-04: cricmatch's,
    # starexch's and playcric's homepages all answered 500 to every
    # connection, so every fast signup died at "Couldn't load the site" --
    # while /append/loginpp (the signup popup's own partial, whose inline JS
    # carries `_token: '<token>'`) answered 200 and POST /register worked
    # normally with its token.
    http_csrf_fallback_paths: tuple = ()

    # JSON `status`/`statusCode` values this site's register endpoint uses,
    # since they are not a shared convention:
    #   ok_otp_sent   -- the SMS went out, move to the OTP step
    #   ok_registered -- the account now exists
    # Empty lists -> judge by message_class, which is what cricmatch does.
    http_status_otp_sent: list = field(default_factory=list)
    http_status_registered: list = field(default_factory=list)

    # Whether this site's mobile-number field can be overwritten post-signup
    # by POSTing a new number to `free_number_path` on the now-authenticated
    # session -- confirmed live (manual request interception) that this
    # updates the account's registered mobile with NO further OTP entry
    # required, unlike the OTP-gated number used at signup time. Lets a
    # single real phone number be reused across many signups: right after an
    # account registers, its number is swapped to a random throwaway one,
    # freeing the real one for the next signup. False (e.g. spin24star, not
    # inspected) -> the free-number step is skipped for that site.
    supports_free_number: bool = False

    # Path (relative to the site's origin) that accepts the new phone number
    # for the free-number swap above. Same endpoint the signup OTP itself
    # goes through, but called on an authenticated session instead of an
    # anonymous one.
    free_number_path: str = "/send_otp"

    # Whether logging into an EXISTING account and reading its wallet balance
    # can be done with plain `requests` (no browser) -- confirmed live for
    # cricmatch by capturing a real Playwright login's network traffic, then
    # replaying it with a bare requests.Session and getting byte-identical
    # JSON. False -> balance checks fall back to the Playwright login() path.
    supports_http_login: bool = False

    # Path the login form's JS POSTs to, used only when supports_http_login.
    http_login_path: str = "/login"

    # The form field the login POST carries the username in. The cricmatch
    # family sends "username"; spin24star's /api2/login sends it as "email"
    # (read out of its own #login_formkhelo handler 2026-11-19).
    http_login_user_field: str = "username"

    # Confirm a signup whose OTP step never answered by logging in with the
    # new credentials (main.http_verify_signup_otp). supports_http_login
    # already implies it; this turns on ONLY that check, for a site whose
    # HTTP login works but whose HTTP balance read has not been mapped.
    http_signup_login_check: bool = False

    # Path that returns the logged-in account's wallet balance as JSON, used
    # only when supports_http_login.
    http_balance_path: str = "/api2/v2/getBalance"
    # How that path is called. Every site here POSTs it except spin24star,
    # whose /api/getBalance is GET-only: a POST answers 405 "The POST method
    # is not supported for this route" (measured 2026-11-22), which carries
    # no balance, so login()'s in-page auth check could never pass there.
    # Used by both login()'s check and http_get_balance().
    http_balance_method: str = "POST"

    # Whether an EXISTING, logged-in account's password can be changed via a
    # direct POST to change_password_path (oldPassword/newPassword/_token) --
    # confirmed live via a captured real request/response (see CLAUDE.md).
    # False -> /changepassword refuses cleanly instead of guessing an
    # unconfirmed endpoint.
    supports_change_password: bool = False

    # Path (relative to the site's origin) that accepts oldPassword/
    # newPassword/_token and changes the logged-in account's password. Used
    # only when supports_change_password is True.
    change_password_path: str = "/changePassword"

    # Whether the change_password_path POST above works on a bare
    # requests.Session (no browser at all), i.e. the endpoint needs nothing
    # the login POST didn't already give the session. This is NOT implied by
    # supports_change_password: cricmatch's own change-password call is
    # fired as an in-page fetch() precisely because an out-of-band client
    # misbehaves there (same reason http_free_phone_number() is believed
    # broken -- a requests.Session never receives the login-only cookies the
    # in-page path relies on). Confirmed live per site before flipping this
    # on. True -> password_changer.py takes the ~2s HTTP route instead of a
    # ~30s Playwright login, which also keeps it off the /login volume block.
    supports_http_change_password: bool = False

    # ---- deposit / withdrawal ("bank-account whitelisting" chain) ----
    # Read live off cricmatch247's own inline JS 2026-11-17 with
    # probe_deposit.py. OFF by default, so a site keeps today's behaviour
    # until its own routes have actually been read -- the family resemblance
    # between these white-labels is NOT proof (playinmatch looked like a
    # sibling of khelstake and differed in every layer; see CLAUDE.md §7).
    supports_deposit: bool = False

    # Step 1 of the gateway deposit: POST the serialized #payNow form
    # (hashed/amount/coupon/userid) with an X-CSRF-Token header. Answers
    # {"status":200,"key":<hash>}; the page then puts `key` into the form's
    # `hashed` field and submits it to the EXTERNAL payment gateway, whose
    # checkout page is where the QR actually lives. So the QR is the PSP's,
    # not the site's -- two hops, not one.
    deposit_store_path: str = "/pay/v3/store"

    # Step 2 of the MANUAL deposit: the player pays by their own means and
    # submits the bank reference. POST depositvalue/utr/coupon/_token.
    # 200 = accepted (carries order_id), 201 = refused, 205 = routine check.
    # NOTE the manual path's own JS refuses amount < 101, so a Rs100 deposit
    # only goes through the gateway path.
    deposit_amount_path: str = "/depositamount"

    # UTR (the payment reference the player types in) must match this: the
    # site's own validation is 8-24 chars, letters and digits only.
    deposit_utr_pattern: str = r"^[a-zA-Z0-9]{8,24}$"

    # Withdrawal. POST amount/name/ac_number/ifsc/_token.
    #   205 -> an SMS OTP was sent; the bank account is NOT yet saved
    #   200 -> accepted outright (an already-verified bank account)
    #   201/301/302 -> refused, reason in `message`
    #   206 -> account under routine check
    supports_withdraw: bool = False
    withdraw_amount_path: str = "/withdrawAmount"

    # The OTP that VERIFIES a new bank account, which is what actually
    # whitelists it. POST otp/ac_num/_token -> 200 carries withdraw_amount,
    # orderId and the saved bank id. Until this succeeds there is no
    # withdrawal to cancel: the order is created HERE, not by the call above.
    withdraw_verify_otp_path: str = "/verify_withdraw_otp"
    withdraw_resend_otp_path: str = "/resend_withdraw_otp"

    # Cancelling a pending withdrawal. POST id/_token -> 200 = cancelled,
    # 205 = routine check. The id comes from the transaction-history row.
    cancel_withdraw_path: str = "/api2/v2/cancelWithdraw"

    # Transaction history, which is where a withdrawal's cancellable id and
    # its status are read from. POST page/type/from_date/to_date/
    # date_fitler/_token (the site's own misspelling of "filter" -- keep it).
    # Answers rendered HTML in data.html plus last_page.
    transaction_history_path: str = "/transhistory"

    # Saved bank accounts can be deleted again: POST card_id/_token.
    remove_bank_path: str = "/removecarddetails"

    # Where the #payNow form is submitted once deposit_store_path has handed
    # back its key. This is a THIRD-PARTY payment gateway, not the site, and
    # its checkout is where the QR lives -- cricmatch's own JS sets
    # action="https://stipepay.com/pg/stipeyWNO/checkout", which then
    # auto-submits on through truelayerpayments to a page carrying a plain
    # upi:// string. Read it off the site's own deposit JS per site; the
    # merchant slug in the path is the operator's, so it is never guessable.
    deposit_gateway_url: str = ""
