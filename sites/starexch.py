"""starexch555.com -- same white-label Laravel platform as cricmatch247 and
khelofun (identical login modal, wallet header and JSON API), added 2026-08-19.

Everything flagged True below was confirmed live against a real account on
2026-08-19, not inferred from the family resemblance:

  * login       -- probe_login_balance.py drove a real browser login: the
                   cricmatch login selectors (a.cls_loginbtn -> #user_login_id /
                   #passwordId -> #loginbutton) matched byte for byte, and
                   read_wallet_balance() read the header wallet correctly.
  * HTTP-fast   -- POST /login (username/password/remember_me/_token) ->
                   {"status":200,"message":"Login Successfully","url":"?uid=..."},
                   then POST /api2/v2/getBalance (_token) -> status 200 with the
                   figure in balance.balance / balance.main_balance /
                   balance.totalBalance. NOTE there is no balance.wallet key
                   here (cricmatch has one); http_check_account_balance()'s
                   totalBalance/balance fallback is what makes this site work.
                   Measured 1.8s end to end vs ~20-30s for a browser login.
  * changePassword -- POST /changePassword (oldPassword/newPassword/_token)
                   answers the same {"status":..,"msg":..} shape cricmatch
                   uses. Confirmed with a deliberately wrong current password:
                   {"status":201,"msg":"Please enter the valid current
                   password"}, i.e. 200 = changed, 201 = refused. Unlike
                   cricmatch this endpoint answers a bare requests.Session
                   (no browser, no login-only cookies needed).

A first bare POST /login from this machine came back as a flat edge 403, which
looked like cricmatch's rate block -- it was not. The field is "username", and
sending "userName" is refused at the edge before the app sees it. Don't read a
403 here as a rate block without checking the field names first.

Casino: VERIFIED 2026-08-19, but only via a different route (see the two
casino_* flags below and probe_starexch_casino.py). The site carries BOTH an
Ezugi-client baccarat, whose table markup the engine cannot drive at all, and
the real Evolution tables it can -- picking the wrong provider silently lands
on the wrong one, which is why casino_lobby_path pins ?p=evolution.

Signup: CHECKED 2026-11-20, for the starexch365.com?btag=230853 client link.
starexch365.com is not a separate site -- every path on it 301s to the same
path on starexch555.com, and the btag then goes through starexch555's own
/?btag= -> 302 /setcookie route and lands as a `btag` cookie. The signup form
ships in /append/loginpp exactly as cricmatch's does, and with the hostname,
logos, customer-care number and session token masked the two popups are
IDENTICAL, register handler included: POST /register {username, email,
password, phone, otp, _token}; status 200 = registered, 205 = OTP sent (show
the popup), 201 = refusal as a {field: reason} object, anything else = a
refusal in `message`. So the selectors below are cricmatch's verified ones and
the fast path uses cricmatch's explicit statuses.

NOT verified, deliberately left False:
  * supports_free_number -- /send_otp_touser never probed here.
"""
from .base import SiteProfile
from .cricmatch import GENERIC_RESULT_SELECTORS

PROFILE = SiteProfile(
    key="starexch",
    # starexch365 is only a 301 to starexch555 on every path (2026-11-20).
    # Listed so a starexch365 URL is still THIS profile -- unlisted, it fell
    # back to cricmatch and /userstats showed cricmatch's numbers -- and
    # aliased so nothing is ever posted to it.
    hostnames=["starexch555.com", "starexch365.com"],
    host_aliases={"starexch365.com": "starexch555.com"},
    register_trigger="modal",
    has_terms_checkbox=True,
    phone_taken_selector=".err_phone",
    result_selectors=GENERIC_RESULT_SELECTORS,
    tracking_param="btag",

    supports_login=True,
    # Enabled 2026-08-19 after driving the whole route live: the Evolution
    # tables here (Baccarat A = data-id 85, B = 86, under ?p=evolution) open
    # at ezugi.evo-games.com -- the SAME host and the SAME markup cricmatch
    # uses. find_game_frame(), read_game_balance(), _read_total_bet() and
    # _betting_open() were each verified working against a live starexch
    # table, and all 11 data-roles the hedge/tournament engine needs
    # (bet-spot-Banker/Player, circle-timer, balance-label-value,
    # total-bet-label-value, chip, chip-value, selected-chip, double-button,
    # undo-button, lobby-button) are present. Only the ROUTE to the table
    # differs, which is what the two flags below express.
    supports_casino=True,
    # No nav element responds to a click here; a direct load keeps the
    # session. See _open_casino_lobby_direct() in main.py.
    casino_lobby_mode="direct_url",
    # ?p=All lists a third-party "Baccarat" whose table the engine cannot
    # drive. Pinning the provider is what keeps the tournament on a real
    # Evolution table.
    casino_lobby_path="/live-casino/?p=evolution",
    casino_tile_mode="go_to_casino_live",
    # Same register code as cricmatch (see the module docstring), so the same
    # three-request flow: GET the tracked root (btag cookie + csrf) -> POST
    # /register with otp="" -> POST /register with the code. The statuses MUST
    # be explicit: refusals carry no message_class, so the message_class
    # convention would read every refusal as "OTP sent".
    supports_http_fast=True,
    http_status_otp_sent=[205],
    http_status_registered=[200],
    # The homepage 500'd site-wide on 2026-12-04 while the signup popup's own
    # partial kept working -- see SiteProfile.http_csrf_fallback_paths.
    http_csrf_fallback_paths=("/append/loginpp",),
    supports_free_number=False,

    # Confirmed live 2026-08-19.
    supports_http_login=True,
    http_login_path="/login",
    http_balance_path="/api2/v2/getBalance",
    supports_change_password=True,
    change_password_path="/changePassword",
    # Confirmed live 2026-08-19: a bare requests.Session that has only done
    # POST /login can change the password -- no browser, no in-page fetch()
    # needed (unlike cricmatch). Verified on both the refusal path (wrong
    # current password -> status 201) and a real change.
    supports_http_change_password=True,

    sel={
        # ---- signup: identical to cricmatch's /append/loginpp markup and
        # register handler, checked 2026-11-20 (see the module docstring).
        "open_modal": [".registerUserData", "button.headerjoinBtn",
                       "button.cls_reg_btn", ".join__btn"],
        "close_popup": [".mnPopupClose", ".pgSoftClsBtn", ".support_popup_close",
                        ".areSurecancelBtn", "button:has-text('Close')"],
        "username": "#userNameid",
        "email": "#userEmailid",
        "password": "#pass_log_id",
        "phone": "#phoneNumber",
        "terms": "#remChck2",
        "submit": "button.cls_register_new",
        "otp_popup": ".signup_otp_popup",
        "otp_digits": "input.otp__digit_signup",
        "otp_verify": ["a.get_user_otp", ".vf_otpBtn a", ".vf_num_otpSec a.mb-button",
                       ".signup_otp_popup a:has-text('Verify')"],
        "otp_error": ".otp_error",

        # ---- login: confirmed live 2026-08-19 (the modal is fetched from
        # /append/loginpp on demand, so these ids are absent from the static
        # page source -- don't conclude they're wrong by grepping the HTML).
        "open_login": "a.cls_loginbtn",
        "login_username": "#user_login_id",
        "login_password": "#passwordId",
        "login_submit": "#loginbutton",
        "logged_in_indicator": "#acctSec",

        # ---- casino: NOT inspected (supports_casino is False). starexch's
        # Live Casino tile is a div[data-href], not an <a>, so this cricmatch
        # selector is known NOT to match -- it is a placeholder, not a guess
        # worth trying.
        "casino_nav": "a:has-text('Live Casino'):not([href=\"javascript:;\"])",

        # Header wallet -- confirmed live 2026-08-19 (read ₹180.00, matching
        # the getBalance JSON). Empty at page load, filled by the site's own
        # getBalance call, so read_wallet_balance() must keep polling.
        "wallet_balance": "span.total_balance, span.wallet_balance",
    },
)
