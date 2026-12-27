#!/usr/bin/env python3
"""Ops / trading script for the Quiet Gamma Options predicted.gg entry.

Strategy in one line: mostly cash. Buy a tiny amount of deep in-the-money,
long-dated long calls (Deribit BTC/ETH 29JAN27 plus 1-2 US listed OCC
contracts), total premium ~1-1.5% of the $100,000 paper equity, delta
notional ~2.5-3.5%, then hold through the deadline. Never sell, never
short, never hedge with stock/crypto/fx (options-only fills are a hard
gate). See README.md for the MPPM gamma=10 sizing math.

Safety rails baked in:
  * Dry-run by default; orders are only sent with --execute.
  * API key comes from the PREDICTED_API_KEY environment variable only.
    It is never printed, logged, or written to the state file.
  * Every order is tagged client_order_id = mf1.<commit8>.<n> where
    commit8 is passed in with --commit8 (the submitted repo commit) and
    n increases monotonically. The counter and order receipts persist to
    a JSON state file (--state, keep it OUTSIDE the repo).
  * Deribit legs are gated on the live Deribit public ticker: skip a leg
    when the quoted spread is > 5% of mid (the venue refuses > 10% and
    penalises > 5%, and a market buy pays the ask).
  * US listed legs are limit buys, 1 contract, premium capped at ~$600.

Usage:
    export PREDICTED_API_KEY=...        # never commit this
    python3 bot.py account   --commit8 abc12345 --state ~/qgo-state.json
    python3 bot.py deribit   --commit8 abc12345 --state ~/qgo-state.json
    python3 bot.py deribit   --commit8 abc12345 --state ~/qgo-state.json --execute
    python3 bot.py us-session --commit8 abc12345 --state ~/qgo-state.json
    python3 bot.py us-session --commit8 abc12345 --state ~/qgo-state.json \
        --spot F=12.40 --execute
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

PREDICTED_BASE = "https://api.predicted.gg"
DERIBIT_TICKER = "https://www.deribit.com/api/v2/public/ticker"

# Planned Deribit legs (coordinator executes; sizes are venue minimums).
# Expiry 29JAN27 is well after the 2027-01-04 deadline, so theta is tiny.
DERIBIT_PLAN = [
    # symbol, underlying for instruments lookup, qty per fill, fills
    ("BTC_USDC-29JAN27-30000-C", "BTC-USD", "0.01", 2),
    ("BTC_USDC-29JAN27-35000-C", "BTC-USD", "0.01", 2),
    ("ETH_USDC-29JAN27-1200-C", "ETH-USD", "0.1", 3),
    ("ETH_USDC-29JAN27-1100-C", "ETH-USD", "0.1", 2),
]

US_UNDERLYINGS = ["F", "BAC", "INTC", "XLF", "SPY", "QQQ", "AAPL"]
US_MIN_EXPIRY = datetime.date(2027, 2, 1)
US_STRIKE_RATIO = (0.55, 0.75)   # deep ITM: strike 55-75% of spot
US_MAX_LIMIT = 6.00              # $6.00/share * 100 = ~$600/contract cap

SPREAD_SOFT_PCT = 5.0            # skip above this (venue penalty zone)
SPREAD_HARD_PCT = 10.0           # venue refuses above this


# --------------------------------------------------------------------------
# Pure helpers (unit-tested in test_bot.py)
# --------------------------------------------------------------------------

def make_tag(commit8, n):
    """client_order_id tag: mf1.<commit8>.<n>."""
    if not re.fullmatch(r"[0-9a-fA-F]{8}", commit8 or ""):
        raise ValueError("commit8 must be 8 hex chars, got %r" % (commit8,))
    if not isinstance(n, int) or n < 1:
        raise ValueError("counter n must be a positive int, got %r" % (n,))
    return "mf1.%s.%d" % (commit8.lower(), n)


def spread_pct(bid, ask):
    """Quoted spread as a percentage of mid. None if not quotable."""
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    return 100.0 * (ask - bid) / mid


def spread_ok(bid, ask, soft_pct=SPREAD_SOFT_PCT):
    """True only when the spread is quotable and within the soft gate."""
    pct = spread_pct(bid, ask)
    return pct is not None and pct <= soft_pct


_OCC_RE = re.compile(r"^([A-Z][A-Z.]{0,5})(\d{6})([CP])(\d{8})$")


def parse_occ(symbol):
    """Parse an OCC option symbol, e.g. F270219C00008000.

    Returns dict(underlying, expiry=date, kind='call'/'put', strike=float)
    or None when the symbol is not OCC-shaped.
    """
    if not symbol:
        return None
    m = _OCC_RE.match(symbol.strip().upper().replace(" ", ""))
    if not m:
        return None
    underlying, yymmdd, cp, strike_raw = m.groups()
    try:
        expiry = datetime.date(2000 + int(yymmdd[0:2]),
                               int(yymmdd[2:4]), int(yymmdd[4:6]))
    except ValueError:
        return None
    return {
        "underlying": underlying,
        "expiry": expiry,
        "kind": "call" if cp == "C" else "put",
        "strike": int(strike_raw) / 1000.0,
    }


def us_limit_price(spot, strike, cap=US_MAX_LIMIT):
    """Limit for a deep-ITM US call: intrinsic + 15% headroom, capped.

    Rounded to cents; premium per contract is limit * 100 shares, so the
    $6.00 cap keeps each contract at ~$600 or less.
    """
    intrinsic = max(spot - strike, 0.0)
    return round(min(intrinsic * 1.15, cap), 2)


def pick_us_candidate(candidates, spot):
    """Pick the best OCC call from parsed candidates for one underlying.

    Filters: call, expiry >= US_MIN_EXPIRY, strike 55-75% of spot, and an
    estimated premium (intrinsic) that can fill under the $6.00 cap.
    Ranks by strike ratio closest to 0.65, then earliest expiry.
    Each candidate is a dict with symbol + parse_occ fields.
    """
    lo, hi = US_STRIKE_RATIO
    eligible = []
    for c in candidates:
        if c["kind"] != "call" or c["expiry"] < US_MIN_EXPIRY:
            continue
        ratio = c["strike"] / spot if spot > 0 else 0
        if not (lo <= ratio <= hi):
            continue
        if spot - c["strike"] > US_MAX_LIMIT * 1.05:
            continue  # intrinsic alone busts the premium cap; won't fill
        eligible.append(c)
    if not eligible:
        return None
    eligible.sort(key=lambda c: (abs(c["strike"] / spot - 0.65), c["expiry"]))
    return eligible[0]


# --------------------------------------------------------------------------
# HTTP (stdlib only)
# --------------------------------------------------------------------------

def http_json(method, url, api_key=None, payload=None, timeout=30):
    """Return (status, parsed_json_or_text). Never raises for HTTP errors."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, _maybe_json(body)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return exc.code, _maybe_json(body)
    except urllib.error.URLError as exc:
        return 0, {"error": str(exc)}


def _maybe_json(body):
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return body


def deribit_ticker(symbol):
    """Live Deribit public ticker: (bid, ask, delta, theta) or Nones."""
    url = DERIBIT_TICKER + "?instrument_name=" + urllib.parse.quote(symbol)
    status, data = http_json("GET", url)
    if status != 200 or not isinstance(data, dict):
        return None, None, None, None
    result = data.get("result") or {}
    greeks = result.get("greeks") or {}
    return (result.get("best_bid_price"), result.get("best_ask_price"),
            greeks.get("delta"), greeks.get("theta"))


def predicted_instruments(api_key, underlying):
    url = (PREDICTED_BASE + "/v1/instruments?underlying="
           + urllib.parse.quote(underlying) + "&asset_class=option")
    status, data = http_json("GET", url, api_key=api_key)
    if status != 200:
        return []
    if isinstance(data, dict):
        for key in ("instruments", "data", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
        return []
    return data if isinstance(data, list) else []


def instrument_symbol(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("symbol", "instrument_name", "name", "id"):
            if item.get(key):
                return str(item[key])
    return None


def us_spot(api_key, underlying, overrides):
    """Spot estimate: --spot override first, else the prices endpoint."""
    if underlying in overrides:
        return overrides[underlying]
    url = (PREDICTED_BASE + "/v1/assets/stock/"
           + underlying.lower() + "/prices")
    status, data = http_json("GET", url, api_key=api_key)
    if status != 200:
        return None
    points = data
    if isinstance(data, dict):
        for key in ("prices", "data", "points", "items"):
            if isinstance(data.get(key), list):
                points = data[key]
                break
    if isinstance(points, list) and points:
        last = points[-1]
        if isinstance(last, (int, float)):
            return float(last)
        if isinstance(last, dict):
            for key in ("price", "close", "last", "value"):
                if isinstance(last.get(key), (int, float)):
                    return float(last[key])
    return None


# --------------------------------------------------------------------------
# State (counter + receipts), stored outside the repo
# --------------------------------------------------------------------------

def load_state(path, counter_start):
    if path and os.path.exists(path):
        with open(path) as f:
            state = json.load(f)
        state.setdefault("next_counter", counter_start)
        state.setdefault("orders", [])
        return state
    return {"next_counter": counter_start, "orders": []}


def save_state(path, state):
    if not path:
        return
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


class OrderPlacer:
    """Tags, (optionally) sends, and records orders monotonically."""

    def __init__(self, api_key, commit8, state, state_path, execute):
        self.api_key = api_key
        self.commit8 = commit8
        self.state = state
        self.state_path = state_path
        self.execute = execute
        self.sent = []
        # Dry-run shows the tags that WOULD be used, incrementing locally
        # without touching persisted state, so a preview never burns or
        # duplicates a real counter value.
        self._dry_next = state["next_counter"]

    def place(self, symbol, qty, order_type="market", limit_price=None):
        n = self.state["next_counter"] if self.execute else self._dry_next
        tag = make_tag(self.commit8, n)
        body = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "option",
            "side": "buy",
            "qty": str(qty),
            "type": order_type,
            "time_in_force": "gtc",
        }
        if limit_price is not None:
            body["limit_price"] = "%.2f" % limit_price
        if not self.execute:
            print("DRY-RUN would POST /v1/orders %s" % json.dumps(body))
            self.sent.append({"tag": tag, "symbol": symbol, "dry_run": True})
            self._dry_next = n + 1
            return None
        status, resp = http_json("POST", PREDICTED_BASE + "/v1/orders",
                                 api_key=self.api_key, payload=body)
        receipt = {"tag": tag, "symbol": symbol, "qty": str(qty),
                   "type": order_type, "status": status,
                   "response": resp if isinstance(resp, (dict, list)) else str(resp)[:500]}
        self.state["orders"].append(receipt)
        # Counter advances on every sent order, accepted or not, so tags
        # are never reused.
        self.state["next_counter"] = n + 1
        save_state(self.state_path, self.state)
        self.sent.append(receipt)
        print("SENT %s %s qty=%s -> HTTP %s" % (tag, symbol, qty, status))
        return receipt

    def summary(self):
        mode = "EXECUTED" if self.execute else "DRY-RUN (nothing sent)"
        print("--- summary: %s, %d order(s), next counter %d ---"
              % (mode, len(self.sent), self.state["next_counter"]))
        for r in self.sent:
            print("  %s %s %s" % (r["tag"], r["symbol"],
                                  "dry-run" if r.get("dry_run")
                                  else "HTTP %s" % r.get("status")))


# --------------------------------------------------------------------------
# Routines
# --------------------------------------------------------------------------

def cmd_account(args, api_key):
    status, data = http_json("GET", PREDICTED_BASE + args.account_path,
                             api_key=api_key)
    print("GET %s -> HTTP %s" % (args.account_path, status))
    print(json.dumps(data, indent=2)[:4000] if not isinstance(data, str)
          else data[:4000])
    return 0 if status == 200 else 1


def cmd_deribit(args, api_key, placer):
    for symbol, underlying, qty, fills in DERIBIT_PLAN:
        bid, ask, delta, theta = deribit_ticker(symbol)
        pct = spread_pct(bid, ask)
        # Deribit quotes option premium in the underlying coin (e.g. BTC),
        # not USD; the spread percentage is unit-free either way.
        print("%s bid=%s ask=%s (coin units) spread=%s delta=%s theta=%s"
              % (symbol, bid, ask,
                 ("%.2f%%" % pct) if pct is not None else "n/a",
                 delta, theta))
        if pct is None:
            print("  SKIP %s: no live Deribit quote" % symbol)
            continue
        if pct > SPREAD_HARD_PCT:
            print("  SKIP %s: spread %.2f%% > %.0f%% hard gate"
                  % (symbol, pct, SPREAD_HARD_PCT))
            continue
        if not spread_ok(bid, ask):
            print("  SKIP %s: spread %.2f%% > %.0f%% soft gate "
                  "(venue penalty zone; retry when tighter)"
                  % (symbol, pct, SPREAD_SOFT_PCT))
            continue
        for _ in range(fills):
            placer.place(symbol, qty)
    placer.summary()
    return 0


def cmd_us_session(args, api_key, placer):
    overrides = {}
    for item in args.spot or []:
        sym, _, val = item.partition("=")
        overrides[sym.strip().upper()] = float(val)
    placed = 0
    for underlying in US_UNDERLYINGS:
        if placed >= args.max_contracts:
            break
        spot = us_spot(api_key, underlying, overrides)
        if not spot:
            print("%s: no spot estimate (pass --spot %s=PRICE); skipping"
                  % (underlying, underlying))
            continue
        items = predicted_instruments(api_key, underlying)
        if not items:
            items = predicted_instruments(api_key, underlying + "-USD")
        candidates = []
        for item in items:
            sym = instrument_symbol(item)
            parsed = parse_occ(sym) if sym else None
            if parsed:
                parsed["symbol"] = sym
                candidates.append(parsed)
        pick = pick_us_candidate(candidates, spot)
        if not pick:
            print("%s spot=%.2f: no deep-ITM call (expiry>=%s, strike "
                  "55-75%% of spot, premium cap) among %d instruments"
                  % (underlying, spot, US_MIN_EXPIRY, len(candidates)))
            continue
        limit = us_limit_price(spot, pick["strike"])
        print("%s spot=%.2f pick %s strike=%.2f expiry=%s limit=%.2f "
              "(~$%.0f/contract + $0.65 commission)"
              % (underlying, spot, pick["symbol"], pick["strike"],
                 pick["expiry"], limit, limit * 100))
        placer.place(pick["symbol"], 1, order_type="limit",
                     limit_price=limit)
        placed += 1
    if placed == 0:
        print("WARNING: no US listed contract placed. The scoring window "
              "needs >=1 US listed option fill; retry next NYSE session "
              "(opens 22:30 CST) or supply --spot values.")
    placer.summary()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["account", "deribit", "us-session"])
    parser.add_argument("--commit8", required=True,
                        help="first 8 hex chars of the submitted repo commit")
    parser.add_argument("--counter-start", type=int, default=1,
                        help="first tag counter if no state file exists")
    parser.add_argument("--state", default=None,
                        help="JSON state path OUTSIDE the repo "
                             "(counter + receipts)")
    parser.add_argument("--execute", action="store_true",
                        help="actually send orders (default: dry-run)")
    parser.add_argument("--account-path", default="/v1/account",
                        help="account endpoint path for the account check")
    parser.add_argument("--spot", action="append", metavar="SYM=PRICE",
                        help="spot override for us-session, repeatable")
    parser.add_argument("--max-contracts", type=int, default=2,
                        help="max US contracts per us-session run")
    args = parser.parse_args(argv)

    make_tag(args.commit8, 1)  # validate early, before any network call
    api_key = os.environ.get("PREDICTED_API_KEY")
    if not api_key:
        print("ERROR: set PREDICTED_API_KEY in the environment "
              "(never hardcode or commit it)", file=sys.stderr)
        return 2
    if args.command == "account":
        return cmd_account(args, api_key)
    state = load_state(args.state, args.counter_start)
    placer = OrderPlacer(api_key, args.commit8, state, args.state,
                         args.execute)
    if args.command == "deribit":
        return cmd_deribit(args, api_key, placer)
    return cmd_us_session(args, api_key, placer)


if __name__ == "__main__":
    sys.exit(main())
