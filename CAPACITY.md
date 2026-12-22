# Capacity and rates — what one proxy, one pair and one bot can actually do

Measured on the VPS 2026-12-22 from the real run history (`pair_runs.*.json`,
864 recorded runs) and the live env files. **Every number here was measured,
not estimated**, except the two marked "derived" at the bottom. Re-measure with
`/runlog` after any proxy or pacing change — these are current behaviour, not
guarantees.

## 1. How many runs fit on one proxy

A `/run` is **one pair = two accounts = two logins**, and since 2026-12-19 each
side takes **its own address** (`_pick_hedge_proxies()`), because these sites
count logins per exit IP and two logins seconds apart on one address was
already at the measured limit.

| | |
|---|---|
| addresses a run consumes | **2** (one per account) |
| concurrent runs one address carries | **1** (`HEDGE_RUNS_PER_PROXY=1`) |
| addresses in each game bot's pool | **16** (`proxies.hedge.*.txt`) |
| **concurrent pairs per bot** | **8** |
| the 9th `/run` | **refused with a reason**, not queued |

**Exception: spin24star Stock Market has only 6 addresses → 3 concurrent
pairs.** Every other game bot has 16.

So the honest answer to "how many runs per proxy" is **one at a time, and a run
occupies its address for the whole run**. There is no hourly quota on a hedge
address — the limit is concurrency plus how often you start a run (below).

## 2. The per-hour limit that does exist: logins per address

The sites block `/login` **per exit IP on volume**: roughly **20 logins within
a few minutes** trips it, and it then stays blocked **~20 minutes** regardless
of pacing. One run start = one login per address.

| run length | address busy for | run starts per address per hour |
|---|---|---|
| 50 rounds | ~40 min | ~1.5 |
| 20 rounds | ~17 min | ~3.5 |
| 5 rounds | ~6 min | ~10 ⚠️ |

**Long runs are free; short runs are what trips the block.** A 50-round run
spends one login per 40 minutes and can never hit the limit. Ten 5-round runs
back to back on one address spend ten logins in an hour and will.
**Keep it under ~6 run-starts per address per hour**, i.e. prefer one long run
to many short ones.

## 3. Round rates — measured over 445 completed runs

Least-squares fit of wall-clock against rounds completed, per instance:

| bot | setup (login → first bet) | seconds per round | **rounds/hour per pair** |
|---|---|---|---|
| Stock Market — cricmatch | 163s | 43s | **84** |
| Stock Market — spin24star | 118s | 43s | **84** |
| Stock Market — winclash | 84s | 43s | **84** |
| Stock Market — khelofun | 296s | 42s | **86** |
| Baccarat — cricmatch | 115s | 60s | **60** |
| Baccarat — playcric365 | 110s | 64s | **57** |
| Baccarat — funcrash | — | 58s | **62** |

**Plan on 80 rounds/hour for Stock Market and 55/hour for Baccarat per pair**
— the steady-state figures above, minus the ~2 minutes of setup each run pays
once.

Mines (single account, no pair): ~38s a round ≈ **95 rounds/hour**, from the
documented 100-round funcrash run; not re-measured today.

## 4. Per bot, at full width

8 pairs × the rate above:

| | rounds/hour | min stake/side | **turnover/hour** |
|---|---|---|---|
| Stock Market bot (8 pairs) | ~670 | ₹10 | **~₹13,400** |
| Baccarat bot (8 pairs) | ~450 | ₹100 | **~₹90,000** |

Turnover = rounds × stake × 2 sides. Multiply by the stake actually used — at
₹100/side Stock Market is ~₹134,000/hour.

**The machine is not the limit**: ~0.7 core per seat since the tab-parking fix,
so 8 pairs = 16 seats ≈ 11 of 32 cores.

## 5. Reliability — build this into any promise

Of 498 runs since 1 November, excluding runs a human stopped:

| outcome | share |
|---|---|
| **completed** | **57%** |
| failed at setup (login / table never opened) | 25% |
| ran out of balance | 4% |
| missed betting or cash-out windows | 4% |

A failed run wastes **3–6 minutes** and no money — it stops before or between
bets, it does not leave a one-sided bet. Plan on roughly **one run in four
needing a restart**, and on an account below the table minimum being unable to
open a live table at all.

## 6. Derived, not measured

- **Baccarat hedge bleed** ≈ 2% of one side's stake per round (banker wins
  ~46% of hands, 5% commission on those; ties return both bets). The one
  measured winclash round moved 500/500 → 400/600 with the pair's combined
  balance unchanged, because Player won that hand.
- **Stock Market cash-out fee** is 1%, charged on cash-out only. Four measured
  ₹10/side rounds left to settle naturally netted ~zero across the pair.

## 7. The one-line answers

- **One proxy = one run at a time.** A run uses two proxies.
- **16 proxies per bot = 8 pairs at once** (spin24star Stock Market: 6 → 3).
- **80 rounds/hour per pair on Stock Market, 55 on Baccarat.**
- **No hourly cap per proxy** — but keep run-starts under ~6 per address per
  hour, which means favouring long runs.
- **Expect ~57% of runs to complete first time.**
- **More throughput needs more proxy addresses, not bigger numbers in the
  config** — the same conclusion as everywhere else in this repo.
