"""Read-only probe of Evolution's IN-GAME lobby, the hop that takes a seat
from the entry table (Baccarat A) to a game the operator's own catalogue does
not carry (Stock Market, Auto-Roulette).

Written 2026-12-10 after starexch555 failed that hop with "Evolution's lobby
frame never appeared". _find_provider_lobby_frame() identifies the lobby by
the category tabs "For You" / "Top Games" / "Game Shows", which were read off
cricmatch in 2026-07; the tab set is operator-configurable, so a site that
names its categories differently is invisible to that check even though the
lobby is right there.

So this clicks the LOBBY button exactly as _open_via_provider_lobby() does and
then DUMPS every frame: url, node count, whether it holds a search box, and
its visible short texts. Read the dump, then fix the markers -- the same
precedent as inspect_form.py. It clicks only the LOBBY button (the overlay is
dismissed by any stray click) and places no bets.

Usage:
  .venv/bin/python probe_provider_lobby.py <user> <pass> --url <site> \
      [--proxy host:port:user:pass] [--game stockmarket]
"""
import argparse
import time

import main as m
from sites.games import game_for

parser = argparse.ArgumentParser()
parser.add_argument("username")
parser.add_argument("password")
parser.add_argument("--url", default=None)
parser.add_argument("--proxy", default=None)
parser.add_argument("--game", default="stockmarket")
# The experiment this probe was rewritten for (2026-12-10): production clicks
# LOBBY the moment the button turns visible, while this probe's first version
# happened to dump every frame first -- several seconds of extra settle -- and
# that one succeeded where production failed. So the settle is the variable.
parser.add_argument("--settle", default="none",
                    choices=("none", "live", "secs"),
                    help="none = click LOBBY as soon as it is visible (what "
                         "production does); live = wait_for_live_table on the "
                         "ENTRY game first; secs = a flat --settle-secs wait")
parser.add_argument("--settle-secs", type=int, default=10)
parser.add_argument("--lobby-wait", type=int, default=45,
                    help="how long to poll for the lobby frame after ONE click")
args = parser.parse_args()

SITE_URL = args.url or m.SITE_URL
game = game_for(args.game)

_DUMP_JS = """() => {
  const vis = e => {
    const r = e.getBoundingClientRect();
    return r.height > 0 && r.width > 0;
  };
  const texts = Array.from(document.querySelectorAll('div,span,a,p,button,li'))
      .filter(vis)
      .map(e => (e.innerText || '').trim())
      .filter(t => t && t.length < 40);
  return {
    nodes: document.querySelectorAll('*').length,
    inputs: Array.from(document.querySelectorAll('input')).map(i => ({
        type: i.type, name: i.name || '', ph: i.placeholder || '',
        cls: (i.className || '').slice(0, 60)})),
    texts: Array.from(new Set(texts)).slice(0, 120),
  };
}"""


def dump(page, when):
    print(f"\n===== frames {when} =====")
    for i, fr in enumerate(page.frames):
        try:
            d = fr.evaluate(_DUMP_JS)
        except Exception as e:
            print(f"[{i}] {fr.url[:110]}  -- unreadable: {str(e)[:70]}")
            continue
        print(f"\n[{i}] {fr.url[:120]}")
        print(f"    nodes={d['nodes']}  inputs={d['inputs']}")
        print(f"    texts: {d['texts']}")


pw, browser = m._launch_pw_browser()
context = None
bridge = None
try:
    proxy_conf = m.parse_proxy(args.proxy) if args.proxy else None
    if proxy_conf:
        proxy_conf, bridge = m.maybe_bridge_proxy(proxy_conf)

    print(f"--- seating {args.username} at {game.tile_text} on {SITE_URL} ---")
    t0 = time.time()
    # BACCARAT, deliberately: this opens the ENTRY table only and stops there,
    # so the failing hop is performed by hand below with the dump around it.
    from sites.games import BACCARAT
    context, page, game_page, frame = m._open_table_for(
        browser, args.username, args.password, SITE_URL,
        BACCARAT.category, game.tile_text,
        proxy_conf=proxy_conf, proxy=args.proxy,
        progress=lambda s: print("   ", s), label="probe", game=BACCARAT)
    print(f"    seated in {time.time() - t0:.0f}s, table {m._table_id(game_page)}")

    # The LOBBY button only exists once the entry game's UI has rendered.
    deadline = time.time() + 45
    btn = None
    while time.time() < deadline:
        loc = frame.locator(f'[data-role="{game.lobby_button_role}"]').first
        try:
            if loc.count() and loc.is_visible():
                btn = loc
                break
        except Exception:
            pass
        game_page.wait_for_timeout(500)
    print(f"\n    lobby button present: {btn is not None} "
          f"({time.time() - t0:.0f}s after seating started)")
    if btn is None:
        dump(game_page, "with NO lobby button")
        raise SystemExit(1)

    # --- the settle under test ------------------------------------------
    if args.settle == "live":
        t1 = time.time()
        live = m.wait_for_live_table(frame, game_page, game=BACCARAT)
        print(f"    entry table live: {live} (waited {time.time() - t1:.0f}s)")
    elif args.settle == "secs":
        print(f"    settling {args.settle_secs}s")
        game_page.wait_for_timeout(args.settle_secs * 1000)

    # --- ONE click, then poll, reporting how long the lobby takes -------
    t2 = time.time()
    btn.click(timeout=8000, force=True)
    print(f"    clicked LOBBY at t+{time.time() - t0:.0f}s; polling…")
    lobby = None
    while time.time() - t2 < args.lobby_wait:
        lobby = m._find_provider_lobby_frame(game_page, timeout_ms=1000)
        if lobby is not None:
            break
    if lobby is not None:
        print(f"    ✅ lobby frame after ONE click in {time.time() - t2:.1f}s")
        print("       ", lobby.url[:110])
        hits = lobby.evaluate("""(want) => {
            const vis = e => e.getBoundingClientRect().height > 0;
            const t = Array.from(document.querySelectorAll('div,span,a,p'))
                .filter(vis).map(e => (e.innerText||'').trim());
            return t.filter(x => x.toLowerCase().includes(want.toLowerCase()))
                    .slice(0, 10);
        }""", game.lobby_tile)
        print(f"    tiles matching {game.lobby_tile!r} already on screen: {hits}")
    else:
        print(f"    ❌ no lobby frame {args.lobby_wait}s after ONE click")
        dump(game_page, "AFTER a failed LOBBY click")
finally:
    try:
        if context:
            context.close()
    except Exception:
        pass
    try:
        browser.close()
        pw.stop()
    except Exception:
        pass
    if bridge:
        m.stop_bridge(bridge)
