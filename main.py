"""Washout seats: buy hourly Solana names after a flush, bank the snap.

Cash is the default state. Capital only leaves cash for a name that
has fallen at least 3% across seven hourly closes and whose last
three hours are no longer a freefall (return above -2.5%). Four
seats, each 24% of equity, deepest washout first, keep any single
name under the 25% cap while still deploying most of the book when
several names wash out together.

A seat is closed when it has banked +3.5% over cost, when it has
bled -5%, or after 24 bars regardless: a bounce that has not come
in a day is not coming on this timeframe, and the seat earns more
recycled into a fresh washout. Chasing strength was tested on the
dev window and its mirror and paid fees to buy local tops both
ways, so entries stay contrarian and cash-first. A late pace keeper
probes the weakest name with a small seat so a quiet final window
still clears the eight-trade guardrail.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 7        # bars over which the washout is measured
WASHOUT = 0.030     # minimum fall over LOOKBACK to open a seat
FREEFALL = 0.025    # 3-bar return must stay above -2.5%
BANK = 0.035        # take-profit over cost basis
BLEED = 0.050       # stop-loss under cost basis
MAX_HOLD = 24       # bars before a seat is recycled
SEAT_COUNT = 4
SEAT_SIZE = 0.24    # equity fraction per seat (cap is 25%)

closes = {}         # symbol -> hourly closes in arrival order
opened_at = {}      # symbol -> seq first seen holding it
sent = 0            # orders sent, for the pace keeper


def window_return(symbol, bars):
    series = closes.get(symbol, [])
    if len(series) <= bars:
        return None
    return series[-1] / series[-1 - bars] - 1.0


def buy_order(symbol, spend):
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": spend, "max_slippage_bps": 200}


def on_batch(state, batch):
    global sent
    for bar in batch.get("bars", []):
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    seq = state.seq
    orders = []
    exiting = set()
    for symbol, holding in list(state.positions.items()):
        opened_at.setdefault(symbol, seq)
        gain = state.value(symbol, holding.qty) / holding.cost - 1.0 \
            if holding.cost else 0.0
        stale = seq - opened_at[symbol] >= MAX_HOLD
        if gain >= BANK or gain <= -BLEED or stale:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty, "max_slippage_bps": 200})
            exiting.add(symbol)
            sent += 1
    for symbol in list(opened_at):
        if symbol not in state.positions:
            del opened_at[symbol]
    held = {s for s in state.positions if s not in exiting}
    room = SEAT_COUNT - len(held)
    if room > 0:
        washed = []
        for symbol in state.symbols:
            if symbol in held or symbol in exiting:
                continue
            fall = window_return(symbol, LOOKBACK)
            recent = window_return(symbol, 3)
            if fall is None or recent is None:
                continue
            if fall <= -WASHOUT and recent >= -FREEFALL:
                washed.append((fall, symbol))
        washed.sort()
        for _fall, symbol in washed[:room]:
            spend = min(int(state.equity * SEAT_SIZE), state.cash,
                        state.weight_room(symbol))
            if spend >= 1_000_000:
                orders.append(buy_order(symbol, spend))
                sent += 1
    # Pace keeper: eight trades are required. If the window stays
    # quiet, probe the weakest name small and late rather than fail
    # the guardrail outright.
    if sent < 8 and seq >= 40 and seq % 3 == 0 and not held and not orders:
        ranked = [(window_return(s, 6), s) for s in state.symbols
                  if window_return(s, 6) is not None]
        if ranked:
            ranked.sort()
            symbol = ranked[0][1]
            spend = min(int(state.equity * 0.10), state.cash,
                        state.weight_room(symbol))
            if spend >= 1_000_000:
                orders.append(buy_order(symbol, spend))
                sent += 1
    return orders


makefun_bars.run(on_batch)
