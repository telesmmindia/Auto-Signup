"""cricmatch247.com -- the original site. Selectors captured live via
inspect_form.py; login + live-casino selectors captured live 2026-07-16."""
from .base import SiteProfile

# Generic toast / SweetAlert / inline-validation selectors, shared as the base
# result-scrape set (a site can extend this -- see spin24star's snackbar).
GENERIC_RESULT_SELECTORS = [
    ".toast", ".toast-message", ".swal2-title", ".swal2-html-container",
    ".error_msg", ".invalid_msg", "[class*=toast]", "[class*=alert]",
]

PROFILE = SiteProfile(
    key="cricmatch",
    hostnames=["cricmatch247.com"],
    register_trigger="modal",
    has_terms_checkbox=True,
    phone_taken_selector=".err_phone",
    result_selectors=GENERIC_RESULT_SELECTORS,
    tracking_param="btag",
    supports_casino=True,
    # Confirmed live 2026-07-19: /register is a plain Laravel JSON endpoint,
    # CSRF via a static per-session token (meta[name=csrf-token] + cookies),
    # no WAF/JS challenge -- see the "HTTP-fast signup" section of CLAUDE.md.
    supports_http_fast=True,
    # Read out of the register handler in cricmatch's own /append/loginpp
    # popup (2026-11-16): `response.status == 200` -> registered, `== 205` ->
    # show the OTP popup, anything else is a refusal. These MUST be listed:
    # cricmatch's refusals now carry no message_class (a validation refusal
    # is a bare {"status":201,"message":{...}}), so the old message_class
    # judging read every refusal -- the per-IP one included -- as "OTP sent",
    # and the bot asked for a code that was never texted. Same fix khelofun
    # and playcric365 got; all three are one operator's template.
    http_status_otp_sent=[205],
    http_status_registered=[200],
    # The homepage 500'd site-wide on 2026-12-04 while the signup popup's own
    # partial kept working -- see SiteProfile.http_csrf_fallback_paths.
    http_csrf_fallback_paths=("/append/loginpp",),
    # Required since 2026-12-09: cricmatch's AWS ELB answers the default
    # `HeadlessChrome` user agent with a bare 403, so every BROWSER path
    # (gameplay, Stock Market, tournament, balance fallback) died at the
    # homepage, while a real Chrome UA is served. Same fix as winclash and
    # playcric365. Only browser contexts read it (main.new_site_context);
    # the --fast HTTP path already sends its own real UA. INCIDENTS 2026-12-09.
    user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"),
    # Confirmed live via manual HTTP request interception (Kiwi browser +
    # its request-editor extension, 2026-07-19-ish): on an authenticated
    # session, POSTing a new phone to /send_otp_touser overwrites the
    # account's registered mobile immediately, no OTP re-entry needed -- see
    # the "Freeing the signup phone number" section of CLAUDE.md. NOTE: an
    # earlier version of this guessed the path as "/send_otp" (misread off a
    # small phone screenshot -- the field visually truncates at "send_otp",
    # the "_touser" suffix was scrolled out of view) -- that guess was
    # confirmed WRONG live (405, route only supports GET/HEAD) before the
    # real path was given directly.
    supports_free_number=True,
    free_number_path="/send_otp_touser",
    # Confirmed live 2026-07-30 by capturing a real Playwright login's network
    # traffic then replaying it with a bare requests.Session (see
    # http_check_account_balance() in main.py / CLAUDE.md's "Sheet-driven
    # balance checking" section): POST /login (username/password/remember_me
    # + csrf _token) -> {"status":200,"message":"Login Successfully",...},
    # then POST /api2/v2/getBalance (just the csrf _token) ->
    # {"status":200,"balance":{"wallet":1484.68,...}}. No WAF/JS challenge on
    # either endpoint, same as the register flow.
    supports_http_login=True,
    http_login_path="/login",
    http_balance_path="/api2/v2/getBalance",
    # Confirmed live 2026-07-30 via a real, user-captured HTTP request/response
    # (manual request interception, same investigative method used for
    # send_otp_touser): on an authenticated session, POST /changePassword with
    # oldPassword/newPassword/_token changes the login password immediately --
    # verified end-to-end by logging in with the NEW password afterward and
    # confirming the OLD one no longer works. Response shape is its OWN
    # convention, NOT the message/message_class shape most other endpoints
    # here use: {"status":200,"msg":"Password updated successfully"} -- note
    # the key is "msg", not "message", and there is no "message_class" field,
    # so http_is_error() does not apply to this endpoint.
    supports_change_password=True,
    change_password_path="/changePassword",
    # Deposit / withdrawal routes, read live out of cricmatch's own inline
    # JS 2026-11-17 with probe_deposit.py (read-only: one login POST, then
    # GETs). The forms are NOT in the homepage source -- they ship in the
    # /append/depositpp and /append/withdrawpp partials, the same convention
    # that keeps the signup form in /append/loginpp.
    #
    # The chain the deposit bot needs, in order:
    #   deposit : POST /pay/v3/store -> {"status":200,"key":...} -> the
    #             #payNow form is submitted to the EXTERNAL gateway
    #             (stipepay.com/pg/<merchant>/checkout) which renders the QR.
    #   confirm : the site pushes "Deposit successful" over a Pusher private
    #             channel (private-notify.<player_number>, app key in the
    #             page, cluster ap2) -- so a deposit can be WAITED ON rather
    #             than polled, though polling the balance still works.
    #   withdraw: POST /withdrawAmount -> 205 + an SMS OTP for a NEW bank
    #             account, 200 outright for one already verified.
    #   verify  : POST /verify_withdraw_otp -> 200, and ONLY now does the
    #             withdrawal order exist (it returns orderId + the saved
    #             bank id). Verifying the OTP is what whitelists the bank.
    #   cancel  : POST /api2/v2/cancelWithdraw with the id from
    #             /transhistory -> 200.
    #
    # NOT yet established, and both need one real run to settle:
    #   * whether the 3-minute cancel cooldown is server-enforced or only a
    #     UI countdown -- the history row is server-rendered, so the rule
    #     cannot be read from the markup.
    #   * whether cancelWithdraw wants the orderId from verify_withdraw_otp
    #     or the row's own data-id. The history row is the authority.
    supports_deposit=True,
    # The merchant slug is cricmatch's own, read off its deposit partial.
    deposit_gateway_url="https://stipepay.com/pg/stipeyWNO/checkout",

    supports_withdraw=True,
    sel={
        # ---- signup ----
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
        # Signup OTP screen (NOT the "Login with OTP" widget -- input.otp__digit
        # without the _signup suffix, which must not be matched).
        "otp_popup": ".signup_otp_popup",
        "otp_digits": "input.otp__digit_signup",
        "otp_verify": ["a.get_user_otp", ".vf_otpBtn a", ".vf_num_otpSec a.mb-button",
                       ".signup_otp_popup a:has-text('Verify')"],
        "otp_error": ".otp_error",
        # ---- login + live-casino (cricmatch only) ----
        "open_login": "a.cls_loginbtn",
        "login_username": "#user_login_id",
        "login_password": "#passwordId",
        "login_submit": "#loginbutton",
        "logged_in_indicator": "#acctSec",
        # Sidebar Live Casino link with a real href (NOT the top-nav
        # href="javascript:;" tab, which no-ops under the SPRIBE overlay).
        "casino_nav": "a:has-text('Live Casino'):not([href=\"javascript:;\"])",
        # Header "My Wallet" balance -- verified live 2026-07-30 (ali789).
        # Both spans hold the same figure (My Wallet total / Available); the
        # raw HTML has them EMPTY at page-load, only filled in later by the
        # site's own onload getBalance() call (see read_wallet_balance() in
        # main.py, which polls rather than reading once).
        "wallet_balance": "span.total_balance, span.wallet_balance",
    },
)
