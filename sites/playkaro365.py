"""playkaro365.com -- the winclash/funcrash "rjm"/jeet white-label again, so
this file is a copy of sites/winclash.py with every value RE-READ off
playkaro365's own pages rather than inherited. Mapped 2026-12-19, read-only;
no account was created and no SMS was spent.

Same family resemblance, checked rather than assumed (the playinmatch lesson
in CLAUDE.md -- a sibling that looked identical and differed in every layer):

  * Signup is its own PAGE at /join-now, not a modal -- register_trigger
    "page_url". Fields #userName / #email / #password / #mobileNumber /
    #confirmPassword, submit #signUpButton, no T&C checkbox.
  * The OTP is ONE <input maxlength=6> (input.signup_verify_otp), and
    verifying is winclash's two round trips: #confirmSignupOtpBtn_ POSTs
    /api2/v2/confirmSignupOtp {otp, phone} with an X-CSRF-Token header, and
    only on statusCode 251 does the page's own JS re-click #signUpButton to
    POST /sign-up again with the code.
  * The register call, out of the #signUpButton handler's own `params`:
        POST /sign-up {_token, user_name, email, password, confirm_password,
                       mobile_number, otp}
          -> status 205 = OTP sent (the page then shows .regStepTwo and
                          renders data.phone into .signup_verify_number)
          -> status 1   = registered, redirect to data.redirectTo
          -> anything else = rejection, reason in `msg`, NO message_class
    so the statuses must be listed explicitly, exactly as on winclash --
    the cricmatch message_class convention would read every rejection here
    as a success.
  * Password rules from the handler itself: lowercase + uppercase + digit,
    and not equal to the username or the mobile number nor a substring of
    the email. The special-character check is COMMENTED OUT in their JS, so
    password_needs_special is False. Username carries
    pattern="^((?!\\.\\.)[0-9A-Za-z._](?!\\.\\.)){5,12}$", hence the 12 cap.

THREE differences from winclash, each measured here:

  * THE SAME AWS WAF, and it is BEHAVIOURAL -- which cost a wrong reading
    here, so it is written down. The first cold requests.Session was served
    normally: Apache 2.4.41, 200, the real 307KB homepage and 173KB
    /join-now with a csrf-token meta tag, and a POST /sign-up that came back
    with genuine application validation ({"status":0,"msg":"Password cannot
    be same as username"}) rather than an edge answer. That looked like "no
    WAF". After ~8 rapid requests the same GET /join-now answered
    `server: awselb/2.0` + `x-amzn-waf-action: challenge`, with winclash's
    two exact signatures intact:
        XHR-shaped GET         -> 202 with an EMPTY BODY (nothing to read
                                  gokuProps out of, so the wall looks
                                  unsolvable)
        navigation-shaped GET  -> 202 with the 2407-byte gokuProps
                                  interstitial
    So waf_on_navigation is True and **CAPSOLVER_API_KEY is required**, the
    same as winclash and funcrash. _HTTP_NAV_HEADERS is what makes the
    fast path solvable, and it is applied only to profiles carrying this
    flag. Do not "simplify" this back to False on the strength of one clean
    fetch -- a cold IP proves nothing about this wall.
  * There is a #fullName input on the form, which winclash has no counterpart
    for -- and it is INERT: the handler's `full_name: fullName` line is
    commented out, so the site itself never sends it. Deliberately not in
    the payload; filling it would be sending a field the site does not.
  * The homepage sets jeet_session (confirming the platform) but no
    .headUserName / .wallet_balance / #acctSec appear logged out, same as
    winclash -- those render only once authenticated.

The btag route is winclash's, confirmed on the wire here: GET /?btag=<code>
answers 302 -> /setcookie?btag=<code> -> 302 -> the site, leaving a `btag`
cookie in the jar. So tracking_cookie is set; without it signups would go
uncredited exactly as winclash's did on 2026-09-04, and the URL carrying the
parameter is not proof of anything -- the COOKIE is what credits the
affiliate.

NOT VERIFIED LIVE, and the same two gaps winclash shipped with: step 2's
`205` and steps 3-4 need a real phone and a real SMS, which discovery did not
spend. They are coded from the site's own JavaScript, which is the basis
winclash's flow was written on and that one is verified end to end. DO ONE
--fast SIGNUP ON A REAL NUMBER AND CHECK accounts.db BEFORE RUNNING VOLUME.
If a status is wrong the raw reply still reaches result["messages"], so it
will say so rather than fail silently.

Login (button.clsLoginClick / #user_login / #pass_eye_user / button.btnLogin)
and the casino (.casinoLink tiles, 12 mentions of evolution, 3 of spribe) are
PRESENT in the markup but have never been DRIVEN here, so supports_login and
supports_casino stay False -- winclash's precedent: a flag goes on when a
real account has gone through it, not when the selectors are visible.
"""
from .base import SiteProfile
from .cricmatch import GENERIC_RESULT_SELECTORS

PROFILE = SiteProfile(
    key="playkaro365",
    hostnames=["playkaro365.com"],
    register_trigger="page_url",
    register_path="/join-now",
    has_terms_checkbox=False,
    otp_mode="single",
    otp_length=6,
    # Two round trips to verify, same as winclash -- widened for the same
    # reason: the register POST is re-sent after the confirm blesses the code.
    # 60s, not 30s: the verdict now comes from the site's own replies and
    # returns the moment one lands, so the ceiling only costs anything when
    # the site is genuinely slow -- and on 2026-12-20 it was, with correct
    # codes reported as "wrong/expired" while the accounts were created.
    otp_outcome_timeout_ms=60000,
    # JUDGE BY THE SITE'S REPLY, NOT BY THE SCREEN. The screen-based verdict
    # called three correct codes wrong in one morning (#10762 #10771 #10773,
    # 2026-12-20) -- proved by the very next signup on the same number coming
    # back "The mobile number is already in use." submit_otp() watches this
    # endpoint AND the register POST, because only the second creates the
    # account: 251 here means the code is GOOD, not that the signup is done.
    otp_verify_endpoint="/api2/v2/confirmSignupOtp",
    otp_verify_ok_codes=(251,),
    username_max_len=12,
    password_min_len=6,
    password_max_len=12,
    # Commented out in the site's own validation -- see the docstring.
    password_needs_special=False,
    # No dedicated element: every rejection comes back through notify() as a
    # snackbar toast.
    phone_taken_selector=None,
    # Required, same as winclash: this is the one header that decides
    # whether an awselb/2.0 edge answers at all. A default HeadlessChrome UA
    # is flat-403'd by winclash's edge and by Spribe's config CDN, and the
    # failure reads as a broken launch rather than a UA problem.
    user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"),
    # The phone-specific phrase only, never a bare "already in use": if this
    # site words a taken EMAIL the same way, the looser string would misfile
    # it as a phone problem and the continuous loop would rotate to a new
    # number for a fault a new number cannot fix. Both spellings this family
    # uses are listed. NOT yet observed on this site -- carried from
    # winclash, whose register handler is byte-identical bar the hostname.
    phone_taken_texts=["mobile number is already in use",
                       "mobile number has already been taken"],
    # A per-IP signup limit, not a fault. CONFIRMED live on the first real
    # run (2026-12-20): "Something went wrong. Please try again after
    # sometime" -- 6 of the first 33 attempts, concentrated on whichever
    # address had just been used (43.247.29.58 took 8 failures to 3
    # successes), while the same number went through on another IP seconds
    # later. The profile shipped without this, so the bot read it as an
    # ordinary failure and sent the next signup straight back into the
    # refused address. Listed here, it rests that proxy and picks another,
    # on BOTH the browser and the --fast path. The refusal comes before any
    # SMS, so the number is unspent. Same wording and same handling as
    # khelofun and spin24star; the "after sometime" suffix is matched by
    # substring.
    ip_refused_texts=["something went wrong. please try again"],
    result_selectors=GENERIC_RESULT_SELECTORS + [".snackbar-container"],
    tracking_param="btag",
    tracking_cookie="btag",
    # This family's snackbar carries progress and success text, not only
    # errors, so neither of these is a reason a login failed.
    benign_texts=["please wait", "login success"],
    # Markup is present but undriven -- see the docstring.
    supports_login=False,
    supports_casino=False,
    # Every page load here can be met by an AWS WAF interstitial -- the wall
    # is behavioural, not unconditional, so a clean fetch is no evidence
    # against it. See the docstring: CAPSOLVER_API_KEY is required.
    waf_on_navigation=True,
    supports_http_fast=True,
    http_register_path="/sign-up",
    http_otp_digits=6,
    # This family's wire names for the same six values cricmatch sends.
    http_register_fields={
        "username": "user_name", "email": "email", "password": "password",
        "phone": "mobile_number", "otp": "otp", "token": "_token",
    },
    http_confirm_password_field="confirm_password",
    # The code is blessed by its own endpoint before the register POST is
    # repeated with it -- exactly what the page's own JS does. Keep the
    # order; posting the register form with a code the confirm step has not
    # blessed is not what the site does.
    http_otp_flow="confirm_otp",
    http_confirm_otp_path="/api2/v2/confirmSignupOtp",
    # The _token belongs to /join-now, not the site root.
    http_csrf_path="/join-now",
    # 205 = OTP sent, 251 = confirmSignupOtp go-ahead, 1 = registered.
    # Non-empty is load-bearing: rejections here carry no message_class.
    http_status_otp_sent=[205, 251],
    http_status_registered=[1],
    # No such endpoint on this platform.
    supports_free_number=False,
    supports_change_password=False,
    sel={
        "close_popup": [".modalClose", ".mnPopupClose", ".pgSoftClsBtn",
                        ".support_popup_close", ".areSurecancelBtn",
                        "button:has-text('Close')"],
        "username": "#userName",
        "email": "#email",
        "password": "#password",
        "phone": "#mobileNumber",
        "submit": "#signUpButton",
        # The SIGNUP OTP step only. Not input.otpNumber (the login-with-OTP
        # widget on the same page) and not #fpUsername's forgot-password
        # dialog -- neither must ever be matched.
        "otp_popup": ".regStepTwo",
        "otp_digits": "input.signup_verify_otp",
        "otp_verify": ["#confirmSignupOtpBtn_"],
        # Deliberately None: notify() fires on the SUCCESS path too
        # (statusCode 251), so treating a visible snackbar as "the OTP was
        # rejected" would report every successful signup as a failure.
        "otp_error": None,
        # ---- login: present in the markup, NOT driven. Recorded so the
        # first person to try it starts from what the page actually carries.
        "open_login": "button.clsLoginClick",
        "login_username": "#user_login",
        "login_password": "#pass_eye_user",
        "login_submit": "button.btnLogin",
        "logged_in_indicator": ".headUserName",
        "wallet_balance": ".wallet_balance",
    },
)
