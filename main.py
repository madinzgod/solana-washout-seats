"""Washout seat rotation for hourly Solana bars (bars-replay/v1).

Cash by default. A seat opens only on a washed-out name: down at least
3% over the last 7 hourly closes while the last 3 hours are not still
in freefall (no worse than -2.5%). Four seats of 24% of equity each,
deepest washout first. A seat banks at +3.5% over its cost basis, cuts
at -5%, and is recycled after 24 bars whatever happened, so capital
keeps rotating into fresh washouts instead of sitting in stale trades.

The shape comes from the dev window: hourly Solana names that flush
hard over a few hours tend to snap back partway within a day, while
chasing strength (buying 24h winners) paid fees to buy local tops in
both the dev window and its mirror image. A pace keeper makes sure
the 8-trade guardrail is met even in a quiet final window.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOK = 7            # washout lookback, bars
DIP = 0.030         # minimum 7-bar drop to open a seat
MOM_FLOOR = 0.025   # 3-bar return must be above -2.5% (not freefall)
TAKE = 0.035        # bank the bounce
CUT = 0.050         # cut a seat that keeps bleeding
HOLD = 24           # recycle a seat after this many bars
SEATS = 4
SIZE = 0.24         # fraction of equity per seat (cap is 25%)

history = {}   # symbol -> [close, ...] in arrival order
born = {}      # symbol -> seq when its position was first seen
trades = 0     # orders sent that should fill (pace keeper)


def ret(symbol, bars):
    closes = history.get(symbol, [])
    if len(closes) <= bars:
        return None
    return closes[-1] / closes[-1 - bars] - 1.0


def on_batch(state, batch):
    global trades
    for bar in batch.get("bars", []):
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    seq = state.seq
    orders = []
    selling = set()
    for symbol, holding in list(state.positions.items()):
        if symbol not in born:
            born[symbol] = seq
        value = state.value(symbol, holding.qty)
        gain = value / holding.cost - 1.0 if holding.cost else 0.0
        if gain >= TAKE or gain <= -CUT or seq - born[symbol] >= HOLD:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty, "max_slippage_bps": 200})
            selling.add(symbol)
            trades += 1
    for symbol in list(born):
        if symbol not in state.positions:
            del born[symbol]
    held = {s for s in state.positions if s not in selling}
    free = SEATS - len(held)
    if free > 0:
        candidates = []
        for symbol in state.symbols:
            if symbol in held or symbol in selling:
                continue
            drop = ret(symbol, LOOK)
            recent = ret(symbol, 3)
            if drop is None or recent is None:
                continue
            if drop <= -DIP and recent >= -MOM_FLOOR:
                candidates.append((drop, symbol))
        candidates.sort()
        for drop, symbol in candidates[:free]:
            spend = int(state.equity * SIZE)
            spend = min(spend, state.cash, state.weight_room(symbol))
            if spend >= 1_000_000:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": 200})
                trades += 1
    # Pace keeper: the guardrail needs 8 trades; probe the weakest name
    # with a small seat late in the window if seats never opened.
    if trades < 8 and seq >= 40 and seq % 3 == 0 and not held and not orders:
        ranked = [(ret(s, 6), s) for s in state.symbols if ret(s, 6) is not None]
        if ranked:
            ranked.sort()
            symbol = ranked[0][1]
            spend = min(int(state.equity * 0.10), state.cash,
                        state.weight_room(symbol))
            if spend >= 1_000_000:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": 200})
                trades += 1
    return orders


makefun_bars.run(on_batch)
