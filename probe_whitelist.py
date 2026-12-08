#!/usr/bin/env python3
"""Whitelist a withdrawal bank account on ONE real account -- end to end.

Why this exists
---------------
Before the signup bots can "add a withdrawal bank account on the same IP right
after signup", two things have to be KNOWN rather than guessed, and this walks
one real account through the chain to settle them:

  1. Does a fresh / near-empty account whitelist a bank at all, or does the
     site refuse it for "insufficient funds" until a deposit has landed?
     (Whitelisting happens by CREATING a withdrawal order, which needs money
     behind it -- so this is a real open question, not a detail.)

  2. How does the bank-add OTP arrive -- to which number, and in what shape --
     so the eventual bot can collect it the way it collects the signup OTP.

What it does, step by step
--------------------------
  login -> read balance -> read which phone the OTP goes to ->
  request_withdraw (205 = OTP texted) -> you type the OTP ->
  verify_withdraw (THIS whitelists the bank AND creates the order) ->
  cancel the order again (so nothing actually leaves), then re-read the
  pending list to PROVE it was cancelled.

The whole flow runs on ONE requests.Session, so on a FIXED-IP proxy (cricmatch
today) every call leaves from one address with no extra machinery -- which is
the "same IP for signup and withdrawal" property, demonstrated. On a ROTATING
proxy this is where sticky.StickySession would wrap the site's own calls; that
is the next step, not this test.

It is NOT read-only: verify_withdraw creates a real withdrawal order and
deposit mints a real payment request. It cancels the order before exiting
unless --keep is passed, and it never pays a deposit itself.

Usage
-----
    .venv/bin/python probe_whitelist.py \\
        --user U --pass P --amount 100 \\
        --name "ACCOUNT HOLDER" --ac 1234567890 --ifsc HDFC0001234 \\
        [--url https://cricmatch247.com] [--proxy host:port:user:pass] \\
        [--deposit 110] [--cooldown 185] [--keep]

Only sites with supports_withdraw=True can run it (cricmatch today).
"""
import argparse
import sys
import time

import main as engine
import money
from sites import profile_for


def mask_proxy(p):
    if not p:
        return "(no proxy)"
    bare = p.split("://")[-1].split("@")[-1]
    parts = bare.split(":")
    return ":".join(parts[:2]) if len(parts) >= 2 else bare


def balance_of(session, csrf, url):
    """The wallet figure as a float, or None if it can't be read."""
    bal = engine.http_get_balance(session, csrf, url)
    if bal.get("status") != 200:
        return None, bal
    b = bal.get("balance") or {}
    raw = b.get("wallet", b.get("totalBalance", b.get("balance")))
    try:
        return float(str(raw).replace(",", "")), bal
    except (TypeError, ValueError):
        return None, bal


def step(n, title):
    print(f"\n=== {n}. {title} ===")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user", required=True)
    ap.add_argument("--pass", dest="password", required=True)
    ap.add_argument("--url", default="https://cricmatch247.com",
                    help="default: cricmatch247.com (the only site mapped today)")
    ap.add_argument("--proxy", default=None,
                    help="host:port[:user:pass] -- use the SAME one a signup uses")
    ap.add_argument("--name", required=True, help="bank account holder name")
    ap.add_argument("--ac", required=True, help="bank account number")
    ap.add_argument("--ifsc", required=True)
    ap.add_argument("--amount", required=True, type=int,
                    help="withdrawal amount to request (cancelled afterwards)")
    ap.add_argument("--deposit", type=int, default=0,
                    help="if balance < amount, mint a UPI deposit QR for THIS "
                         "amount and wait for it to land before withdrawing")
    ap.add_argument("--cooldown", type=int, default=185,
                    help="seconds to wait before cancelling (server-side "
                         "cooldown is ~3min; default 185)")
    ap.add_argument("--keep", action="store_true",
                    help="do NOT cancel the withdrawal -- let the money leave")
    args = ap.parse_args()

    prof = profile_for(args.url)
    if not prof.supports_withdraw:
        sys.exit(f"{prof.key} has no withdrawal route mapped yet. Only sites "
                 f"with supports_withdraw=True can run this (cricmatch today). "
                 f"Map the routes first with probe_deposit.py.")

    print(f"Site: {args.url}   proxy: {mask_proxy(args.proxy)}   account: {args.user}")

    # ---- 1. login (starts the ONE session every later call rides) ----------
    step(1, "login")
    try:
        session = engine.http_session_for(args.proxy)
        csrf = engine.http_fetch_csrf(session, args.url, args.proxy)
    except Exception as e:
        sys.exit(f"  could not reach the site (check url/proxy?): {str(e)[:200]}")
    print(f"  csrf token: {csrf[:16]}...")
    resp = engine.http_login_call(session, csrf, args.user, args.password, args.url)
    if resp.get("status") != 200:
        status = resp.get("status")
        kind = ("the edge/firewall answered, not the site -- try another proxy "
                "or wait ~20min" if status is None else "the site refused it")
        sys.exit(f"  LOGIN FAILED ({kind}): {resp.get('message') or resp}")
    print(f"  logged in: {resp.get('message')}")

    # ---- 2. balance --------------------------------------------------------
    step(2, "balance")
    bal_val, bal_raw = balance_of(session, csrf, args.url)
    print(f"  wallet: {bal_val if bal_val is not None else '?'}   (raw: {bal_raw.get('balance')})")

    # ---- 3. which phone gets the OTP --------------------------------------
    step(3, "which phone the withdrawal OTP goes to")
    phone = money.registered_phone(session, args.url)
    if phone:
        print(f"  OTP will be texted to: {phone}")
        print(f"  --> make sure you are holding THAT SIM before you continue.")
    else:
        print("  could not read the registered phone off /append/withdrawpp.")
        print("  it will go to whatever number this account was signed up with.")

    # ---- optional: deposit first so there is money to withdraw ------------
    if bal_val is not None and bal_val < args.amount and args.deposit > 0:
        step("3b", f"balance {bal_val} < {args.amount}: minting a deposit QR for {args.deposit}")
        dep = money.deposit_qr(session, csrf, args.url, args.deposit)
        for m in dep["messages"]:
            print(f"  {m}")
        if not dep["ok"]:
            sys.exit("  deposit QR could not be minted -- stopping.")
        print(f"\n  UPI: {dep['upi']}")
        try:
            png = money.qr_png(dep["upi"], "/tmp/probe_whitelist_deposit.png")
            print(f"  QR saved: {png}")
        except Exception as e:
            print(f"  (could not render QR png: {e})")
        print("  Pay it now. Waiting up to 15 min for the balance to move...")
        landed = money.deposit_landed(session, csrf, args.url, bal_val)
        if landed is None:
            sys.exit("  deposit did not land in time -- stopping.")
        print(f"  deposit landed, new balance: {landed}")
        bal_val = landed
    elif bal_val is not None and bal_val < args.amount:
        print(f"\n  NOTE: balance ({bal_val}) is below the withdraw amount "
              f"({args.amount}).")
        print(f"  Proceeding anyway -- whether the site whitelists a bank with "
              f"too little balance is EXACTLY what this test is here to find out.")

    # ---- 4. request the withdrawal (205 = OTP sent, nothing created yet) ---
    step(4, f"request_withdraw  amount={args.amount}  ac={args.ac}  ifsc={args.ifsc}")
    rw = money.request_withdraw(session, csrf, args.url, args.amount,
                                args.name, args.ac, args.ifsc)
    print(f"  raw reply: {rw['raw']}")
    for m in rw["messages"]:
        print(f"  {m}")
    if rw.get("routine_check"):
        sys.exit("  account put under routine check -- it is flagged site-side, stopping.")
    if not rw["ok"]:
        print("\n  --> This is an ANSWER, not a bug: the site refused the request.")
        print("      If it says insufficient funds, whitelisting needs a deposit "
              "first (re-run with --deposit N).")
        sys.exit(1)

    order_id = rw.get("order_id")
    bank_id = None

    if rw["needs_otp"]:
        ac_echoed = rw.get("ac_number", args.ac)
        step(5, "verify_withdraw  (type the OTP the site just texted)")
        try:
            otp = input("  OTP: ").strip()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\n  no OTP entered -- stopping. The bank is NOT whitelisted.")
        vr = money.verify_withdraw(session, csrf, args.url, otp, ac_echoed)
        print(f"  raw reply: {vr['raw']}")
        for m in vr["messages"]:
            print(f"  {m}")
        if not vr["ok"]:
            sys.exit("  OTP refused -- bank NOT whitelisted, nothing created.")
        order_id = vr.get("order_id") or order_id
        bank_id = vr.get("bank_id")
        print(f"\n  *** BANK WHITELISTED ***  order_id={order_id}  bank_id={bank_id}")
    else:
        print("\n  Bank was ALREADY verified -- withdrawal placed straight through "
              f"(order_id={order_id}).")

    # ---- 6. cancel the order so no money actually leaves -------------------
    if args.keep:
        print("\n--keep set: leaving the withdrawal order LIVE. Real money will "
              "move. Cancel it yourself if that was not intended.")
    else:
        step(6, f"cancel the order (waiting {args.cooldown}s for the server cooldown)")
        time.sleep(args.cooldown)
        pend = money.pending_withdrawals(session, csrf, args.url)
        print(f"  pending withdrawals now: {[ (r['id'], r['status']) for r in pend ]}")
        # Prefer a real pending row's id (authoritative for the cancel route);
        # fall back to the order_id the verify step handed back.
        cancel_id = None
        for r in pend:
            if r["status"] in ("pending", "processing"):
                cancel_id = r["id"]
                break
        cancel_id = cancel_id or order_id
        if not cancel_id:
            print("  no cancellable id found -- check the account by hand.")
        else:
            cr = money.cancel_withdraw(session, csrf, args.url, cancel_id)
            for m in cr["messages"]:
                print(f"  {m}")
            # read back -- a cancel that silently stayed live is money leaving
            after = money.pending_withdrawals(session, csrf, args.url)
            still = [r for r in after if r["id"] == str(cancel_id)
                     and r["status"] in ("pending", "processing")]
            if still:
                print(f"  !! order {cancel_id} is STILL pending after cancel -- "
                      f"check the account by hand NOW.")
            else:
                print(f"  confirmed: order {cancel_id} is no longer pending.")

    print("\nDone. The bank account should now be whitelisted on this account "
          "(verify in the site's withdrawal screen).")


if __name__ == "__main__":
    main()
