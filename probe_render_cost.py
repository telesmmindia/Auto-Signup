"""Measure what a live Evolution table costs to RENDER, per Chromium option.

Read-only: seats ONE account on Baccarat through the production helper
(_open_table_for, exactly as run_paired_hedge does), places NO bets and clicks
nothing in the game. For each variant it launches a fresh browser with extra
Chromium flags, then for --secs seconds measures:

  * CPU of this probe's own Chromium processes (100% = one core), split into
    the GPU process and the rest -- on a box with no GPU, the GPU process is
    SwiftShader drawing the live video in software;
  * betting windows seen (_betting_open edges) -- a variant that stops the
    timer being drawn would make every real run "blind";
  * whether each bet spot is still the top element at its centre, compared
    with the baseline (an autoplay-blocked video can put a "tap to play"
    layer over the board);
  * the <video> elements' state, to confirm the variant did what it says.

Why it exists: 2026-12-09, one funcrash hedge run (2 tables) put the 32-core
VPS at 92% CPU -- ~10 cores per table, ~90% of it in the GPU process.

Credentials come from a gameplay bot's own pairs file and are never printed:

  .venv/bin/python probe_render_cost.py --env .env.funcrash.gameplay \
        --pair 10 --side player [--secs 90] [--variants baseline,gpu_off]
"""
import argparse
import json
import os
import sys
import time

parser = argparse.ArgumentParser()
parser.add_argument("--env", required=True, help="the gameplay bot's env file")
parser.add_argument("--pair", required=True, help="pair id in its PAIRS_FILE")
parser.add_argument("--side", choices=("banker", "player"), default="player")
parser.add_argument("--secs", type=int, default=90, help="sampling time per variant")
parser.add_argument("--game", choices=("baccarat", "stockmarket"), default="baccarat")
parser.add_argument("--variants", default="baseline,pause_video,sw_raster,pause_video+sw_raster")
parser.add_argument("--real-ua", action="store_true",
                    help="send a normal Chrome user agent even if the site profile sets "
                         "none (cricmatch's ELB 403s 'HeadlessChrome' since 2026-12-09); "
                         "the UA does not change rendering cost")
parser.add_argument("--retries", type=int, default=3,
                    help="seating attempts per variant (funcrash's CapSolver solve "
                         "fails intermittently with HTTP 400)")
args = parser.parse_args()

import main as m  # noqa: E402  (main runs its own load_dotenv first)
from dotenv import load_dotenv  # noqa: E402
from sites.games import BACCARAT, STOCKMARKET  # noqa: E402

load_dotenv(args.env, override=True)

# Pause every <video> the moment it starts, in every frame (the init script is
# registered on the context, so it also runs inside Evolution's game iframe).
# Media events don't bubble, but a CAPTURE listener on document still sees them.
PAUSE_VIDEO_JS = """(() => {
  const stop = (e) => { const v = e.target;
    if (v instanceof HTMLMediaElement && !v.paused) { try { v.pause(); } catch (_) {} } };
  document.addEventListener('play', stop, true);
  document.addEventListener('playing', stop, true);
})();"""

# name -> (extra Chromium flags, pause the video?)
# Round 1 (2026-12-09) showed --disable-gpu and --autoplay-policy=user-gesture-
# required save NOTHING: the GPU process still used ~14 cores and the muted
# live video kept playing (muted autoplay is always allowed).
# Round 2 (cricmatch, same physical table) showed the TABLE is cheap: baseline
# 0.82 core, video playing. The difference on funcrash is the SITE's own tab,
# left open behind the game tab by _open_game_direct() -- hence "blank_site".
# name -> (extra Chromium flags, pause the video?, blank the site tab after seating?)
VARIANTS = {
    "baseline": ([], False, False),
    "gpu_off": (["--disable-gpu"], False, False),
    "no_video": (["--autoplay-policy=user-gesture-required"], False, False),
    "gpu_off+no_video": (["--disable-gpu", "--autoplay-policy=user-gesture-required"], False, False),
    "pause_video": ([], True, False),
    # plain software compositing instead of SwiftShader GPU emulation
    "sw_raster": (["--disable-gpu", "--disable-software-rasterizer"], False, False),
    "pause_video+sw_raster": (["--disable-gpu", "--disable-software-rasterizer"], True, False),
    "blank_site": ([], False, True),
}
_orig_new_site_context = m.new_site_context

site_url = os.environ.get("BOT_SITE_URL") or m.SITE_URL
with open(os.environ["PAIRS_FILE"]) as fh:
    acct = json.load(fh)["pairs"][str(args.pair)][args.side]
proxy = None
try:
    with open(os.environ["SETTINGS_FILE"]) as fh:
        proxy = json.load(fh).get("proxy")
except Exception:
    pass
print(f"site {site_url} | pair #{args.pair} {args.side} | proxy "
      f"{m.mask_proxy_display(proxy) if proxy and hasattr(m, 'mask_proxy_display') else ('set' if proxy else 'none')}")

GAME = STOCKMARKET if args.game == "stockmarket" else BACCARAT
BASE_ARGS = list(m._ANTI_THROTTLE_ARGS)

if args.real_ua:
    import dataclasses
    _REAL_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
    _orig_profile_for = m.profile_for

    def _profile_with_ua(url=None):
        prof = _orig_profile_for(url)
        return prof if prof.user_agent else dataclasses.replace(prof, user_agent=_REAL_UA)
    m.profile_for = _profile_with_ua


def _chrome_tree():
    """{pid: (cpu_ticks, type)} for every Chromium process descended from us."""
    kids = {}
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                with open(f"/proc/{p}/stat") as fh:
                    s = fh.read()
                rest = s[s.rfind(")") + 2:].split()
                kids.setdefault(int(rest[1]), []).append((int(p), int(rest[11]) + int(rest[12])))
            except Exception:
                pass
    out, todo = {}, [os.getpid()]
    while todo:
        for pid, ticks in kids.get(todo.pop(), []):
            todo.append(pid)
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    cmd = fh.read().decode(errors="replace")
            except Exception:
                continue
            if "chrome" not in cmd:
                continue
            typ = "gpu" if "--type=gpu-process" in cmd else "other"
            out[pid] = (ticks, typ)
    return out


HZ = os.sysconf("SC_CLK_TCK")

SPOT_JS = """(roles) => roles.map(r => {
  const el = document.querySelector(`[data-role="${r}"]`);
  if (!el) return {role: r, present: false};
  const b = el.getBoundingClientRect();
  const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  const owner = top ? (top.closest('[data-role]') || top) : null;
  return {role: r, present: true, w: Math.round(b.width), h: Math.round(b.height),
          top_is_spot: !!top && (el === top || el.contains(top) || (top.closest && top.closest('[data-role^="bet-spot"]') === el)),
          top_role: owner ? (owner.getAttribute && owner.getAttribute('data-role')) || owner.tagName : null};
})"""

VIDEO_JS = """() => Array.from(document.querySelectorAll('video')).map(v => ({
  w: v.videoWidth, h: v.videoHeight, paused: v.paused, ready: v.readyState,
  t: Math.round(v.currentTime * 10) / 10}))"""


def _paused_context(*a, **kw):
    ctx = _orig_new_site_context(*a, **kw)
    ctx.add_init_script(PAUSE_VIDEO_JS)
    return ctx


def _host(u):
    try:
        return u.split("//", 1)[1].split("/", 1)[0].split("?", 1)[0]
    except Exception:
        return u[:40]


def run_variant(name, extra, pause, blank):
    m._ANTI_THROTTLE_ARGS = BASE_ARGS + extra
    m.new_site_context = _paused_context if pause else _orig_new_site_context
    print(f"\n=== {name}: extra flags {extra or '(none)'}, pause video: {pause}, "
          f"blank site tab: {blank} ===")
    pw, browser = m._launch_pw_browser()
    context = bridge = None
    res = {"variant": name}
    try:
        proxy_conf = m.parse_proxy(proxy) if proxy else None
        if proxy_conf:
            proxy_conf, bridge = m.maybe_bridge_proxy(proxy_conf)
        t0 = time.time()
        for attempt in range(1, args.retries + 1):
            try:
                context, page, game_page, frame = m._open_table_for(
                    browser, acct["username"], acct["password"], site_url,
                    GAME.category, GAME.tile_text,
                    proxy_conf=proxy_conf, proxy=proxy, progress=lambda s: print("   ", s),
                    label="render-probe", game=GAME)
                break
            except Exception as e:
                print(f"    seat attempt {attempt} failed: {type(e).__name__}: {str(e)[:120]}")
                if attempt == args.retries:
                    raise
                time.sleep(30)
        res["seat_secs"] = round(time.time() - t0)
        res["table_id"] = m._table_id(game_page)
        print(f"    seated in {res['seat_secs']}s, table {res['table_id']}")
        res["tabs"] = [("GAME " if p is game_page else ("SITE " if p is page else "")) + _host(p.url)
                       for p in context.pages]
        if blank and page is not game_page:
            page.goto("about:blank")
            res["tabs_after"] = [_host(p.url) or p.url for p in context.pages]
        time.sleep(5)  # let the client settle before measuring
        res["spots"] = frame.evaluate(SPOT_JS, [GAME.side_a_role, GAME.side_b_role])
        res["video_start"] = frame.evaluate(VIDEO_JS)

        windows, prev, polls_open = 0, None, 0
        before = _chrome_tree()
        t_start = time.time()
        while time.time() - t_start < args.secs:
            is_open = m._betting_open(frame, GAME)
            if is_open:
                polls_open += 1
            if is_open and prev is False:
                windows += 1
            prev = is_open
            time.sleep(1)
        after = _chrome_tree()
        dt = time.time() - t_start
        cpu = {"gpu": 0.0, "other": 0.0}
        for pid, (ticks, typ) in after.items():
            if pid in before:
                cpu[typ] += (ticks - before[pid][0]) / HZ / dt * 100
        res.update(cpu_gpu=round(cpu["gpu"]), cpu_other=round(cpu["other"]),
                   cpu_total=round(cpu["gpu"] + cpu["other"]),
                   windows=windows, polls_open=polls_open,
                   balance=m.read_game_balance(frame),
                   video_end=frame.evaluate(VIDEO_JS))
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        for closer in (lambda: context and context.close(), browser.close, pw.stop):
            try:
                closer()
            except Exception:
                pass
        m.stop_bridge(bridge)
    print("    " + json.dumps(res, ensure_ascii=False))
    return res


results = [run_variant(v, *VARIANTS[v]) for v in args.variants.split(",")]
m.new_site_context = _orig_new_site_context

print("\n=== SUMMARY (CPU: 100% = one core; windows over "
      f"{args.secs}s, a ~35s cycle gives ~{args.secs // 35}) ===")
print(f"{'variant':18} {'total':>6} {'gpu':>6} {'other':>6} {'windows':>8} {'spots on top':>13}  video")
for r in results:
    if "error" in r:
        print(f"{r['variant']:18} ERROR {r['error']}")
        continue
    on_top = "/".join("y" if s.get("top_is_spot") else "n" for s in r.get("spots", []))
    vid = r.get("video_end") or []
    vtxt = ", ".join(f"{v['w']}x{v['h']} {'paused' if v['paused'] else 'playing'}" for v in vid) or "none"
    print(f"{r['variant']:18} {r['cpu_total']:>5}% {r['cpu_gpu']:>5}% {r['cpu_other']:>5}% "
          f"{r['windows']:>8} {on_top:>13}  {vtxt}")
sys.exit(0)
