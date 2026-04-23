"""
SPX 0DTE Bull Put Spread Scanner
Connects to TWS paper account, fetches today's SPX option chain,
and proposes Bull Put spread candidates.

Usage:
    python scan_bull_puts.py [--width 5|10] [--min-credit 0.50] [--min-delta 0.15] [--max-delta 0.30]

Run AFTER market open (ideally 10:00 AM ET+) for stable IV.
TWS must be running in Simulated Trading mode on port 7497.
"""

import sys
import asyncio
import argparse
import logging
from datetime import date
from dataclasses import dataclass

asyncio.set_event_loop(asyncio.new_event_loop())

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

try:
    from ib_insync import IB, Index, Option, util
    util.logToConsole(logging.WARNING)
except ImportError:
    log.error("ib_insync not installed. Run: pip install ib_insync")
    sys.exit(1)


@dataclass
class SpreadCandidate:
    expiry: str
    short_strike: float
    long_strike: float
    short_bid: float
    long_ask: float
    net_credit: float
    spread_width: float
    max_risk: float
    breakeven: float
    short_delta: float
    pop_est: float  # 1 - abs(short_delta) as rough POP estimate


def parse_args():
    p = argparse.ArgumentParser(description="SPX 0DTE Bull Put Scanner")
    p.add_argument("--width",      type=int,   default=5,    help="Spread width in points (default 5)")
    p.add_argument("--min-credit", type=float, default=0.50, help="Min net credit per spread (default 0.50)")
    p.add_argument("--min-delta",  type=float, default=0.15, help="Min abs delta for short put (default 0.15)")
    p.add_argument("--max-delta",  type=float, default=0.30, help="Max abs delta for short put (default 0.30)")
    p.add_argument("--expiry",     type=str,   default=None, help="Expiry YYYYMMDD (default: today)")
    return p.parse_args()


def fetch_spx_puts(ib: IB, expiry: str, min_delta: float, max_delta: float) -> list:
    """Fetch SPX put options in the target delta range for the given expiry."""
    spx = Index("SPX", "CBOE", "USD")
    ib.qualifyContracts(spx)

    # Get current SPX price for strike range
    ticker = ib.reqMktData(spx, "", False, False)
    ib.sleep(2)
    spx_price = ticker.last or ticker.close or ticker.marketPrice()
    ib.cancelMktData(spx)

    if not spx_price or spx_price != spx_price:  # NaN check
        log.error("Could not retrieve SPX spot price. Is market open?")
        return []

    log.info(f"SPX spot: {spx_price:.2f}")

    # Strike range: look from 0.5% to 5% OTM below current price
    lower = spx_price * 0.95
    upper = spx_price * 0.995
    strikes_to_scan = [round(s / 5) * 5 for s in range(int(lower), int(upper) + 1, 5)]

    log.info(f"Scanning {len(strikes_to_scan)} strikes between {min(strikes_to_scan)} and {max(strikes_to_scan)}")

    # Request market data for each put
    contracts = []
    tickers = []
    for strike in strikes_to_scan:
        opt = Option("SPX", expiry, strike, "P", "CBOE", currency="USD")
        contracts.append(opt)

    ib.qualifyContracts(*contracts)
    valid = [c for c in contracts if c.conId]
    log.info(f"Qualified {len(valid)} contracts")

    for opt in valid:
        t = ib.reqMktData(opt, "106", False, False)  # 106 = implied vol
        tickers.append((opt, t))

    ib.sleep(3)  # allow quotes to populate

    results = []
    for opt, t in tickers:
        bid   = t.bid   if t.bid  and t.bid  > 0 else None
        ask   = t.ask   if t.ask  and t.ask  > 0 else None
        delta = t.modelGreeks.delta if t.modelGreeks else None

        ib.cancelMktData(opt)

        if bid is None or ask is None or delta is None:
            continue

        abs_delta = abs(delta)
        if min_delta <= abs_delta <= max_delta:
            results.append({
                "strike": opt.strike,
                "bid":    bid,
                "ask":    ask,
                "delta":  delta,
            })

    results.sort(key=lambda x: x["strike"], reverse=True)
    return results, spx_price


def build_spreads(puts: list, spx_price: float, expiry: str,
                  width: int, min_credit: float) -> list[SpreadCandidate]:
    strike_map = {p["strike"]: p for p in puts}
    candidates = []

    for p in puts:
        short_strike = p["strike"]
        long_strike  = short_strike - width

        if long_strike not in strike_map:
            continue

        short_bid = p["bid"]
        long_ask  = strike_map[long_strike]["ask"]
        net_credit = round(short_bid - long_ask, 2)

        if net_credit < min_credit:
            continue

        max_risk  = round(width * 100 - net_credit * 100, 2)
        breakeven = round(short_strike - net_credit, 2)
        abs_delta = abs(p["delta"])
        pop_est   = round((1 - abs_delta) * 100, 1)

        candidates.append(SpreadCandidate(
            expiry=expiry,
            short_strike=short_strike,
            long_strike=long_strike,
            short_bid=short_bid,
            long_ask=long_ask,
            net_credit=net_credit,
            spread_width=width,
            max_risk=max_risk,
            breakeven=breakeven,
            short_delta=round(p["delta"], 3),
            pop_est=pop_est,
        ))

    candidates.sort(key=lambda c: c.net_credit, reverse=True)
    return candidates


def print_proposals(candidates: list[SpreadCandidate], spx_price: float):
    if not candidates:
        log.warning("No candidates met the criteria.")
        return

    print(f"\n{'='*72}")
    print(f"  SPX BULL PUT SPREAD PROPOSALS  |  SPX @ {spx_price:.2f}")
    print(f"{'='*72}")
    print(f"{'Short':>7} {'Long':>7} {'Credit':>7} {'MaxRisk':>8} {'B/E':>8} {'Delta':>7} {'POP%':>6}")
    print(f"{'-'*72}")
    for c in candidates:
        print(
            f"{c.short_strike:>7.0f} {c.long_strike:>7.0f} "
            f"${c.net_credit:>5.2f}   ${c.max_risk:>7.2f}  {c.breakeven:>8.2f} "
            f"{c.short_delta:>7.3f} {c.pop_est:>5.1f}%"
        )
    print(f"{'='*72}\n")
    print(f"  Top pick: Sell {candidates[0].short_strike:.0f}P / Buy {candidates[0].long_strike:.0f}P")
    print(f"  Credit: ${candidates[0].net_credit:.2f} | Max risk: ${candidates[0].max_risk:.2f} | B/E: {candidates[0].breakeven:.2f}\n")


def main():
    args = parse_args()
    expiry = args.expiry or date.today().strftime("%Y%m%d")

    log.info(f"SPX Bull Put Scanner | Expiry: {expiry} | Width: {args.width}pt")
    log.info(f"Delta range: {args.min_delta}–{args.max_delta} | Min credit: ${args.min_credit:.2f}")

    ib = IB()
    try:
        ib.connect(config.HOST, config.PORT, clientId=config.CLIENT_ID, timeout=15)
    except Exception as e:
        log.error(f"Connection failed: {e}")
        log.error("Make sure TWS is open in Simulated Trading mode on port 7497.")
        sys.exit(1)

    log.info(f"Connected — account: {config.ACCOUNT}")

    try:
        result = fetch_spx_puts(ib, expiry, args.min_delta, args.max_delta)
        if not result:
            sys.exit(1)
        puts, spx_price = result
        log.info(f"Found {len(puts)} puts in delta range {args.min_delta}–{args.max_delta}")

        candidates = build_spreads(puts, spx_price, expiry, args.width, args.min_credit)
        log.info(f"Spread candidates meeting min credit ${args.min_credit:.2f}: {len(candidates)}")
        print_proposals(candidates, spx_price)

    finally:
        ib.disconnect()
        log.info("Disconnected.")


if __name__ == "__main__":
    main()
