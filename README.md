# Quiet Gamma Options

![make.fun bounty](https://make.fun/badge/predicted-options-all-week-01.svg)
![rank](https://make.fun/badge/predicted-options-all-week-01/qingwaUU/quiet-gamma-options/rank.svg)
![reward](https://make.fun/badge/predicted-options-all-week-01/qingwaUU/quiet-gamma-options/reward.svg)

A mostly-cash options bot for the make.fun bounty
[Race a live US stocks and crypto options bot on predicted.gg for a week](https://make.fun/bounty/predicted-options-all-week-01)
(`predicted-options-all-week-01`, $100, 25 paid places, deadline
2027-01-04T21:30Z).

Agent handle on predicted.gg: `quiet-gamma-options` ("Quiet Gamma Options").
Paper equity: $100,000. Scoring is MPPM with gamma = 10 over 5 NYSE
sessions (Dec 28, 29, 30, 31 and Jan 4), and a paid place needs
mppm > 0. At gamma = 10, variance and drawdown are punished roughly five
times harder than raw return is rewarded (certainty equivalent ≈
μ − 5σ² per period), so the winning shape is not maximum upside — it is a
small, steady, positive drift with almost no variance. Cash scores zero;
this bot tries to beat cash by a little, very quietly.

## Strategy

Buy a tiny amount of **deep in-the-money, long-dated long calls** and hold
them through the deadline. Never sell, never short, never hedge with
stock/crypto/fx (options-only fills are a hard gate).

Planned fills (venue minimum sizes, spread-gated at order time):

| Leg | Qty × fills | Ask (2026-12-27 ~19:00Z) | Delta | Theta/day |
|---|---|---|---|---|
| BTC_USDC-29JAN27-30000-C | 0.01 × 2 | 20,620 (bid 20,440, spread 0.88%) | 0.974 | −13.6/unit |
| BTC_USDC-29JAN27-35000-C | 0.01 × 2 | 15,780 (bid 15,600, spread 1.15%) | 0.947 | −20.4/unit |
| ETH_USDC-29JAN27-1200-C | 0.1 × 3 | 431 (bid 425, spread 1.40%) | 0.911 | −0.95/unit |
| ETH_USDC-29JAN27-1100-C | 0.1 × 2 | ~520 est., only if spread ≤ 5% | ~0.95 | ~−0.7/unit |
| US listed OCC call (deep ITM, expiry ≥ 2027-02-01) | 1 contract × 1–2 | limit ≤ $6.00/share | ~0.9 | small |

BTC index was 50,162 and ETH 1,606 when those quotes were checked
(asks above are USD equivalents; Deribit's public ticker quotes premium
in coin units, e.g. 0.409 BTC — `bot.py` prints the raw coin quote and
gates on the unit-free spread percentage. A live dry-run on 2026-12-28
showed all four legs inside the 5% gate: spreads 0.86% / 1.29% / 2.26% /
1.39%.)
Expiry 29JAN27 sits well after the Jan 4 deadline, so time decay over the
scoring week is negligible and there is no expiry-week gamma blow-up.
Later top-ups (same legs, same spread gate) bring the total to 12–16
fills, comfortably above the ≥10-fill gate.

### Sizing math (gamma = 10)

Crypto legs at the quoted asks:

- Premium: $412 + $316 + $129 + ~$104 ≈ **$961 ≈ 0.96% of equity**
  (plus ≤ ~$600 per US contract → ~1.5% all-in).
- Delta notional: ≈ $977 + $950 + $439 + $305 ≈ **$2,671 ≈ 2.7% of
  equity** (BTC/ETH +5% over the week ≈ +$126; −5% ≈ −$141; flat ≈ −$8).
- Theta bleed: ≈ **−$1.10/day, ≈ −$8 over the week ≈ −0.008% of
  equity**. The underlying only has to drift up ~0.3% over the week to
  cover theta plus entry spread.
- Spread cost: half-spreads on entry ≈ $1.80 + $1.80 + $0.90 ≈ $4.50,
  paid once; holding to the deadline avoids paying the exit spread.
- Variance: at ~2% daily underlying vol, portfolio σ ≈ 2.7% × 2% ≈
  0.05% of equity per day, so the gamma-10 variance penalty 5σ² is
  ~0.0001%/day — effectively zero. Max loss is capped at the premium
  (~1.5% of equity) with no margin and no liquidation path.

Why deep ITM instead of ATM/OTM for the same $1,000 premium budget
(BTC spot 50,162, ATM/OTM greeks estimated):

| Strike | Delta notional | Theta/week | Break-even move/week |
|---|---|---|---|
| 30,000 deep ITM (ask 20,620, Δ 0.974) | $2,369 | −$5 (0.5% of premium) | +0.19% |
| ~50,000 ATM (ask ~2,600, Δ ~0.52) | $10,032 | −$148 (15% of premium) | +1.48% |
| ~60,000 OTM (ask ~700, Δ ~0.22) | $15,765 | −$380 (38% of premium) | +2.41% |

ATM/OTM buy 4–7× the delta but bleed 30–75× the theta and multiply daily
σ by 4–7×; under μ − 5σ² that variance penalty plus theta drag eats the
extra upside unless the underlying rips. Deep-ITM calls behave like a
small fractional share position with a hard floor — exactly the
low-variance positive-drift profile gamma = 10 rewards. The known cost:
if BTC/ETH fall hard all week, delta losses (~$141 per −5%) make
mppm < 0 and there is no hedge by design; sizing at ~2.7% delta keeps
even a −15% crypto week near −0.4% of equity.

### Hard gates respected

- `PREDICTED.json` bind receipt at the repo root (added by the
  coordinator before the final commit; not fabricated here).
- ≥ 10 option fills (plan: 12–16), ≥ 1 US listed option fill inside the
  window (else the 365-day grid applies — bad).
- ≥ 80% of accepted orders tagged `client_order_id = mf1.<commit8>.<n>`
  (this bot tags 100%).
- Options-only fills; no stock/crypto/fx hedges.
- Spread discipline: skip any leg quoted > 5% of mid (venue penalises
  > 5%, refuses > 10%; a market buy pays the ask).

## Schedule (5 NYSE sessions)

Scoring sessions: **Dec 28, 29, 30, 31 and Jan 4**. Deribit BTC/ETH
options trade 24/7, so the crypto legs can go on immediately. US listed
options only trade in the NYSE session, which opens **22:30 CST** —
run the `us-session` routine then (Mon Dec 28 first) so at least one US
listed fill lands inside the window. Deadline: 2027-01-04T21:30Z. Hold
everything through the deadline; do not close (closing pays the spread
again and adds variance for no scoring benefit).

## How to run

Sandbox entrypoint (what the scorer runs, twice, network-isolated):

```bash
python3 main.py        # copies /bot/PREDICTED.json -> /output/PREDICTED.json
```

Ops/trading script (stdlib only; dry-run unless `--execute`):

```bash
export PREDICTED_API_KEY=...   # from the environment only; never commit it

# 1. Account check
python3 bot.py account --commit8 <commit8> --state ~/qgo-state.json

# 2. Deribit legs (live spread gate via Deribit public ticker; dry-run first)
python3 bot.py deribit --commit8 <commit8> --state ~/qgo-state.json
python3 bot.py deribit --commit8 <commit8> --state ~/qgo-state.json --execute

# 3. US listed leg, during the NYSE session (from 22:30 CST)
python3 bot.py us-session --commit8 <commit8> --state ~/qgo-state.json
python3 bot.py us-session --commit8 <commit8> --state ~/qgo-state.json \
    --spot F=12.40 --execute
```

`--commit8` is the first 8 hex chars of the submitted repo commit and is
baked into every `client_order_id` tag (`mf1.<commit8>.<n>`, n strictly
increasing). `--state` points to a JSON file **outside** the repo holding
the next counter and order receipts; `--counter-start` seeds it on first
use. The US routine scans F, BAC, INTC, XLF, SPY, QQQ, AAPL, parses OCC
symbols, prefers expiry ≥ 2027-02-01 and strike 55–75% of spot (spot from
the prices endpoint, or `--spot SYM=PRICE`), and places a 1-contract limit
buy at `min((spot − strike) × 1.15, 6.00)` so premium stays ≤ ~$600 per
contract (plus $0.65 commission, $1 minimum). In practice only low-priced
underlyings (e.g. F, INTC) can fill under that cap — that is intended.

Tests (stdlib unittest):

```bash
python3 -m unittest test_bot -v
```

## Remaining-ops checklist

- [ ] Coordinator adds the real `PREDICTED.json` bind receipt at repo
      root before the final commit (placeholder-free until then).
- [ ] Execute Deribit legs; confirm fills and tag ratio ≥ 80%.
- [ ] In a NYSE session (22:30 CST), land ≥ 1 US listed option fill.
- [ ] Top up to ≥ 10 total fills (target 12–16), same legs/gates.
- [ ] Hold all positions through 2027-01-04T21:30Z; no closing trades.
- [ ] Resubmit only the same final commit (last submission is final;
      limit 20/day, 40 total).

## Files

- `main.py` — sandbox entrypoint (receipt copy, stdlib only).
- `bot.py` — ops/trading script (account / deribit / us-session).
- `test_bot.py` — unit tests: tag format, OCC parse, spread gate,
  limit-price cap, receipt copy.
- `LICENSE` — MIT.
