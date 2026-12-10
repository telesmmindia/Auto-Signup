"""Read-only end-to-end check of the Stock Market Live engine path.

Drives the REAL production helper (_open_table_for with game=STOCKMARKET), so
it exercises the provider-lobby hop, the per-game table-ready probe, and the
instruction-based betting-window detector exactly as run_paired_hedge would --
but places NO bets and clicks nothing inside the game beyond navigation.

Run this before ever calling /run on the stockmarket bot.

Usage: .venv/bin/python verify_stockmarket.py <username> <password> [--secs N]
"""
import argparse
import time

from playwright.sync_api import sync_playwright

import main as m
from sites.games import STOCKMARKET

parser = argparse.ArgumentParser()
parser.add_argument("username")
parser.add_argument("password")
parser.add_argument("--url", default=None)
parser.add_argument("--proxy", default=None)
parser.add_argument("--secs", type=int, default=200)
parser.add_argument("--beat", type=int, default=10,
                    help="print a sample line at least this often")
args = parser.parse_args()

SITE_URL = args.url or m.SITE_URL

pw, browser = m._launch_pw_browser()
context = None
bridge = None
try:
    proxy_conf = m.parse_proxy(args.proxy) if args.proxy else None
    if proxy_conf:
        proxy_conf, bridge = m.maybe_bridge_proxy(proxy_conf)

    print("--- opening the Stock Market table through the production helper ---")
    t0 = time.time()
    context, page, game_page, frame = m._open_table_for(
        browser, args.username, args.password, SITE_URL,
        STOCKMARKET.category, STOCKMARKET.tile_text,
        proxy_conf=proxy_conf, proxy=args.proxy, progress=lambda s: print("   ", s),
        label="verify", game=STOCKMARKET)
    print(f"    took {time.time() - t0:.0f}s")
    print("    game url :", game_page.url[:130])
    print("    table id :", m._table_id(game_page))

    print("\n--- readouts ---")
    print("    read_game_balance :", m.read_game_balance(frame))
    print("    read_portfolio    :", m.read_portfolio(frame, STOCKMARKET))
    print("    _read_total_bet   :", m._read_total_bet(frame))
    print("    instruction       :", repr(m._read_instruction(frame)))
    print("    _cashout_ready    :", m._cashout_ready(frame, STOCKMARKET))

    # Both bet spots must resolve, or a real run would half-place and trip the
    # partial-unhedged safety stop.
    for role in (STOCKMARKET.side_a_role, STOCKMARKET.side_b_role,
                 STOCKMARKET.cashout_role):
        found = frame.evaluate(
            '(r) => !!document.querySelector(`[data-role="${r}"]`)', role)
        print(f"    role {role:12} present: {found}")

    print(f"\n--- watching {args.secs}s for betting windows (no bets placed) ---")
    seen_open = 0
    prev = None
    instrs = {}
    last_beat = 0.0
    deadline = time.time() + args.secs
    while time.time() < deadline:
        is_open = m._betting_open(frame, STOCKMARKET)
        instr = m._read_instruction(frame)
        instrs[instr] = instrs.get(instr, 0) + 1
        now = time.time()
        # Print on every phase change AND once every --beat seconds. A run
        # that reports "0 betting windows" is undiagnosable without the raw
        # banner text: an EMPTY instruction (the client never rendered, or the
        # seat went blind) and a banner cycling words the detector does not
        # match need opposite responses, and the old change-only output could
        # not tell them apart -- it printed one line and stopped. Same lesson
        # as no_open_window's window_misses counters.
        if is_open != prev or (now - last_beat) >= args.beat:
            print(f"  [{time.strftime('%H:%M:%S')}] betting_open={is_open}  "
                  f"instruction={instr!r}  "
                  f"portfolio={m.read_portfolio(frame, STOCKMARKET)}  "
                  f"balance={m.read_game_balance(frame)}")
            last_beat = now
        if is_open and is_open != prev:
            seen_open += 1
        prev = is_open
        time.sleep(1)

    print(f"\n=== RESULT: {seen_open} betting window(s) detected in {args.secs}s ===")
    print("    instruction banner texts seen (text -> samples):")
    for text, n in sorted(instrs.items(), key=lambda kv: -kv[1]):
        print(f"      {text!r}: {n}")
    if seen_open >= 1:
        print("PASS")
    elif set(instrs) <= {""}:
        print("FAIL -- the instruction banner was EMPTY the whole time: the "
              "table never rendered a phase, so this seat is blind rather "
              "than the detector being wrong. Re-seat (a fresh seat is the "
              "only repair) and check the exit IP -- Evolution freezes Stock "
              "Market through some ranges.")
    else:
        print("FAIL -- the banner cycled but never matched "
              f"{STOCKMARKET.instruction_open}: the detector needs the real "
              "wording above, not a re-seat.")
finally:
    for closer in (context,):
        try:
            if closer is not None:
                closer.close()
        except Exception:
            pass
    try:
        browser.close()
    except Exception:
        pass
    try:
        pw.stop()
    except Exception:
        pass
    m.stop_bridge(bridge)
