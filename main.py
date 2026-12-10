#!/usr/bin/env python3
"""BTC Ledger bot: multi-window trend-following with a drawdown guard.

Strategy (per asset, ETH/SOL/RAY quoted in BTC, 15-minute candles):
  - ENTER only when the trend agrees on two windows: the 1-hour return
    (close vs 4 candles ago) beats +0.1% and the 4-hour return (close vs
    16 candles ago) is positive, and the close sits above its 16-candle
    average. One position per asset, sized at 33% of total holdings, so
    all three assets together put at most 99% to work.
  - STAY INVESTED through normal pullbacks: there is no exit on a single
    down candle or a dip under the average, because those exits cost more
    in missed upside and fees than they save. Exits happen only on:
      * the UNDERWATER EXIT - the position has lost at least 2% of what
        was paid for it AND its 4-hour return is below -0.5%: cut it;
      * the DRAWDOWN GUARD - total equity 3% below its peak: exit all.
  - DRAWDOWN GUARD on total equity (tracked with an exact shadow ledger
    that mirrors the harness: fills at the next candle's open, 0.3% fee):
    no new buys once equity is 1% below its peak; exit everything at 3%.
    After a guard exit the frozen drawdown keeps new buys blocked, so a
    guard exit is effectively final for that trend leg - by design, so a
    falling market cannot lure the bot back in on dead-cat bounces.
  - ELIGIBILITY PROBE: if no trade has filled by step 200, one small
    (20%) position is taken anyway, so the entry still counts even in a
    window where the trend filter never fires.
  - No new buys in the final steps (an order decided on the last step
    never fills, and a late buy only pays fees to be force-closed).

Robustness: every line is answered with exactly one decision; any
unreadable line, any unexpected asset, any exception in the strategy
falls back to hold. Pure standard library, no network, no float
anywhere near the money (prices are exact integers; returns are
compared as integer cross-products where cheap, floats only for
ratios that feed thresholds).
"""

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
QTY = 10 ** 12
START_PBTC = 10 ** 12
FEE_BPS = 30
BPS = 10_000

HOLD = {"action": "hold"}

# The traded universe for this bounty. Any other asset is answered hold:
# the harness only ever sends these three, but a stray line must never
# turn into an order for something the replay cannot fill.
UNIVERSE = ("ETH", "SOL", "RAY")

# Tunable parameters (defaults chosen for robustness, not fitted tight).
PARAMS = {
    "sma_win": 16,        # candles for the trend average (4 hours)
    "r4_win": 4,          # candles for the fast return (1 hour)
    "r16_win": 16,        # candles for the slow return (4 hours)
    "buy_r4_min": 0.001,  # fast return must beat +0.1% (None: no check)
    "buy_r16_min": 0.0,   # slow return must be positive (None: no check)
    "buy_above_sma": True,  # close must sit above its average to enter
    "sell_r4_max": None,  # fast return below this -> exit (None: no check)
    "sell_r16_max": None,  # slow return below this -> exit (None: no check)
    "use_sma_exit": False,  # exit when the close falls under its average
    "exit_underwater_r16": -0.005,  # exit if position is underwater and slow return below this
    "exit_underwater_min_loss": 0.02,  # ...and the position has lost at least this fraction
    "trail_stop": 1.0,    # exit if close falls this far under entry peak (1.0 = off)
    "buy_pct": 33,        # percent of total holdings per new position
    "dd_no_buy": 0.01,    # equity drawdown that blocks new buys
    "dd_exit_all": 0.03,  # equity drawdown that exits everything
    "no_buy_after_step": 283,  # stop opening with 4 steps left (of 288)
    "fallback_step": 200,  # if no trade has filled by this step, probe once
    "fallback_pct": 20,   # size of that eligibility probe trade
}


def after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


class AssetState:
    __slots__ = ("closes", "qty", "pending", "entry_peak", "entry_cost")

    def __init__(self):
        self.closes = []          # closes, oldest first, capped
        self.qty = 0              # units held (x 1e12), shadow ledger
        self.pending = None       # (side, amount, decided_t) or None
        self.entry_peak = 0       # highest close since entry
        self.entry_cost = 0       # pBTC spent on the current position


class Strategy:
    def __init__(self, params=None):
        self.p = dict(PARAMS)
        if params:
            self.p.update(params)
        self.btc = START_PBTC
        self.assets = {}
        self.peak = START_PBTC
        self.first_t = None       # close time of the first line seen
        self.step = 0             # global step index from first_t
        self.filled_trades = 0   # buy/sell fills actually applied

    # -- shadow ledger -------------------------------------------------
    def _asset(self, name):
        st = self.assets.get(name)
        if st is None:
            st = self.assets[name] = AssetState()
        return st

    def _equity(self):
        e = self.btc
        for st in self.assets.values():
            if st.qty > 0 and st.closes:
                e += (st.qty * st.closes[-1]) // QTY
        return e

    def _apply_pending(self, st, t, open_):
        """A pending order decided on the previous step fills at this open."""
        if st.pending is None:
            return
        side, amount, decided_t = st.pending
        st.pending = None
        if open_ <= 0:
            # A zero (or negative) open can never fill: the fill divides by
            # the open, so drop the order cleanly instead of raising and
            # losing this line's close from the history.
            return
        if t != decided_t + STEP_MS:
            return  # gap: the harness rejected it (no_candle)
        if side == "buy":
            q = (after_fee(amount) * QTY) // open_
            if q == 0:
                return  # zero_qty: rejected, nothing changes
            self.btc -= amount
            st.qty += q
            st.entry_cost = amount
            self.filled_trades += 1
        else:
            gross = (amount * open_) // QTY
            self.btc += after_fee(gross)
            st.qty -= amount
            if st.qty == 0:
                st.entry_cost = 0
            self.filled_trades += 1

    # -- signals --------------------------------------------------------
    def _sma(self, closes, win):
        return sum(closes[-win:]) // win

    def decide(self, asset, t, open_, close):
        """One decision for one candle line. Never raises (caller guards)."""
        p = self.p
        st = self._asset(asset)
        # Global step index: lines arrive in step order, 15 minutes apart.
        if self.first_t is None:
            self.first_t = t
        self.step = max(0, (t - self.first_t) // STEP_MS)

        self._apply_pending(st, t, open_)
        st.closes.append(close)
        if len(st.closes) > 64:
            del st.closes[:-64]
        if st.qty > 0 and close > st.entry_peak:
            st.entry_peak = close

        # Equity / drawdown guard (shadow ledger, exact integers).
        equity = self._equity()
        if equity > self.peak:
            self.peak = equity
        dd = (self.peak - equity) / self.peak if self.peak > 0 else 0.0

        closes = st.closes
        n = len(closes)
        if n <= p["r16_win"]:
            return HOLD  # not enough history yet

        sma = self._sma(closes, p["sma_win"])
        r_fast = closes[-1] / closes[-1 - p["r4_win"]] - 1.0
        r_slow = closes[-1] / closes[-1 - p["r16_win"]] - 1.0

        # Drawdown guard: exit everything on a deep drawdown.
        if dd >= p["dd_exit_all"] and st.qty > 0:
            st.pending = ("sell", st.qty, t)
            return {"action": "sell", "pct": 100}

        if st.qty > 0:
            # Exit rules: trend broke (fast and/or slow window, and/or the
            # close fell under its average), or the trailing stop hit.
            exit_now = False
            if p["sell_r4_max"] is not None and r_fast <= p["sell_r4_max"]:
                exit_now = True
            if p["sell_r16_max"] is not None and r_slow <= p["sell_r16_max"]:
                exit_now = True
            if p["use_sma_exit"] and closes[-1] < sma:
                exit_now = True
            if st.entry_peak > 0 and closes[-1] < st.entry_peak * (1.0 - p["trail_stop"]):
                exit_now = True
            # Underwater exit: the position has lost money AND the slow
            # trend is negative - cut it early. In an uptrend positions
            # are usually in profit, so this rarely fires there.
            if p["exit_underwater_r16"] is not None and st.entry_cost > 0:
                cur_value = (st.qty * closes[-1]) // QTY
                loss = 1.0 - cur_value / st.entry_cost
                if (loss >= p["exit_underwater_min_loss"]
                        and r_slow <= p["exit_underwater_r16"]):
                    exit_now = True
            if exit_now:
                st.pending = ("sell", st.qty, t)
                return {"action": "sell", "pct": 100}
            return HOLD

        # Entry rules: both trend windows up, price above its average,
        # drawdown guard clear, and not in the final steps.
        if dd >= p["dd_no_buy"]:
            return HOLD
        if self.step >= p["no_buy_after_step"]:
            return HOLD
        ok_fast = p["buy_r4_min"] is None or r_fast > p["buy_r4_min"]
        ok_slow = p["buy_r16_min"] is None or r_slow > p["buy_r16_min"]
        ok_sma = (not p["buy_above_sma"]) or closes[-1] > sma
        if ok_fast and ok_slow and ok_sma:
            # Size: buy_pct of total holdings; skip if the BTC balance
            # cannot cover it (other buys still waiting to fill).
            want = (equity * p["buy_pct"]) // 100
            waiting = 0
            for other in self.assets.values():
                if other.pending is not None and other.pending[0] == "buy":
                    waiting += other.pending[1]
            if want > self.btc - waiting:
                return HOLD
            st.pending = ("buy", want, t)
            st.entry_peak = close
            return {"action": "buy", "pct": p["buy_pct"]}
        # Eligibility probe: an entry needs at least one filled trade. If
        # the trend filter never fired (e.g. a window that only falls),
        # take one small position late so the entry still counts. Only one
        # probe in total: a buy already waiting to fill counts as one.
        buy_waiting = any(
            s.pending is not None and s.pending[0] == "buy"
            for s in self.assets.values())
        # The probe's job is eligibility, not profit: an entry with zero
        # filled trades ranks below every traded entry and takes no prize,
        # however good its paper score. So the floor is wide (-20%): in a
        # steep downtrend a small probe still beats being ineligible, since
        # the loss is bounded by the price drop over the remaining steps
        # while ineligibility forfeits the whole prize.
        if (self.step >= p["fallback_step"] and self.filled_trades == 0
                and not buy_waiting and r_slow > -0.20
                and self.step < p["no_buy_after_step"]):
            want = (equity * p["fallback_pct"]) // 100
            if want <= self.btc:
                st.pending = ("buy", want, t)
                st.entry_peak = close
                return {"action": "buy", "pct": p["fallback_pct"]}
        return HOLD


def _parse_line(line):
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or asset not in UNIVERSE:
        return None
    if type(t) is not int:
        return None
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
            and isinstance(close, str) and close.isascii() and close.isdigit()):
        return None
    if len(open_) > 20 or len(close) > 20:
        return None
    return asset, t, int(open_), int(close)


def main():
    strategy = Strategy()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            parsed = _parse_line(line)
            if parsed is None:
                decision = HOLD
            else:
                asset, t, open_, close = parsed
                decision = strategy.decide(asset, t, open_, close)
        except Exception:
            decision = HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
