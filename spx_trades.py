"""
SPX Trades Engine  —  v1.0 Propose-Only
Per SPX_TRADES_SKILL_SPEC.md.

Run:
    python spx_trades.py             # formatted report (default)
    python spx_trades.py --json      # machine-readable JSON
    python spx_trades.py --json --pretty

Halt conditions are deterministic. If any required data is missing, the engine
stops at that step and reports exactly what was missing. No interpolation,
no fallbacks beyond those documented in the spec.
"""
import argparse
import io
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Optional

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import asyncio
if sys.platform == 'win32':
    asyncio.set_event_loop(asyncio.new_event_loop())

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / '.env')

import pytz
from ib_insync import IB, Index, Option, util
util.logToConsole('ERROR')


# ─── Config ──────────────────────────────────────────────────────────────────
HOST    = os.environ.get('IBKR_HOST', '127.0.0.1')
PORT    = int(os.environ.get('IBKR_PORT', '4001'))
ACCOUNT = os.environ.get('IBKR_ACCOUNT', 'U9734854')

LIVE_ACCOUNT = 'U9734854'
LIVE_PORT    = 4001
if ACCOUNT != LIVE_ACCOUNT and PORT == LIVE_PORT:
    print(f"[SAFETY] .env sets ACCOUNT={ACCOUNT} (paper) but PORT={PORT} (live). "
          "Check your .env — aborting to prevent accidental live connection.", file=sys.stderr)
    sys.exit(1)
CLIENT_ID = 95

DTE_FLOOR = 21
DTE_TARGET_MIN = 30
DTE_TARGET_MAX = 45
SHORT_DELTA_MAX = 0.15
SHORT_DELTA_PREFERRED = 0.10
SPREAD_WIDTHS = [5, 10, 25]
OTM_MIN_PCT = 0.01
OTM_MAX_PCT = 0.06
STRIKE_STEP = 5
SLIPPAGE_BUFFER = 5.00            # per spread, $
CASH_RESERVE_FLOOR = 300.00       # Excess Liquidity floor, $
MAX_ACTIVE_STRUCTURES = 2
VIX_HARD_WARNING = 25.0
CONCENTRATION_PCT_OF_NLV = 0.80   # 80% of NLV → concentration warning (non-reject)
NEWS_WINDOW_MINUTES = 30

CALENDAR_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'data', 'red_folder_calendar.json')

ET = pytz.timezone('America/New_York')


# ─── Halt / Output primitives ────────────────────────────────────────────────
class Halt(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


@dataclass
class Candidate:
    structure: str           # "IRON_CONDOR" | "BULL_PUT" | "BEAR_CALL"
    expiration: str          # YYYYMMDD
    dte: int
    put_short_strike: Optional[float] = None
    put_long_strike: Optional[float] = None
    put_short_delta: Optional[float] = None
    put_short_bid: Optional[float] = None
    put_long_ask: Optional[float] = None
    put_width: Optional[float] = None
    put_credit_conservative: Optional[float] = None
    put_credit_mid: Optional[float] = None
    call_short_strike: Optional[float] = None
    call_long_strike: Optional[float] = None
    call_short_delta: Optional[float] = None
    call_short_bid: Optional[float] = None
    call_long_ask: Optional[float] = None
    call_width: Optional[float] = None
    call_credit_conservative: Optional[float] = None
    call_credit_mid: Optional[float] = None
    net_credit_conservative: float = 0.0
    net_credit_mid: float = 0.0
    max_width: float = 0.0
    bpe: float = 0.0
    max_loss_slippage_adj: float = 0.0
    roi_on_margin: float = 0.0
    probability_of_profit: float = 0.0
    breakeven_put: Optional[float] = None
    breakeven_call: Optional[float] = None
    distance_otm_put_pts: Optional[float] = None
    distance_otm_put_pct: Optional[float] = None
    distance_otm_call_pts: Optional[float] = None
    distance_otm_call_pct: Optional[float] = None
    set_and_forget_suitable: bool = False
    set_and_forget_reason: str = ""
    cash_reserve_pass: bool = False
    concentration_warning: bool = False


@dataclass
class Report:
    timestamp_et: str = ""
    market_status: str = ""
    spx_price: Optional[float] = None
    spx_source: str = ""
    vix: Optional[float] = None
    vix_status: str = ""
    news_lock: str = ""
    news_lock_detail: str = ""
    upcoming_events: list = field(default_factory=list)
    active_structures: int = 0
    active_structure_summaries: list = field(default_factory=list)
    nlv: Optional[float] = None
    available_funds: Optional[float] = None
    excess_liquidity: Optional[float] = None
    maintenance_margin: Optional[float] = None
    buying_power: Optional[float] = None
    capacity_status: str = ""
    proposals: list = field(default_factory=list)
    halts: list = field(default_factory=list)
    notes: list = field(default_factory=list)


# ─── Step 1: Connect ─────────────────────────────────────────────────────────
def connect_ib() -> IB:
    ib = IB()
    try:
        ib.connect(HOST, PORT, clientId=CLIENT_ID, readonly=True, timeout=15)
    except Exception as e:
        raise Halt("HALT", f"Connection failed to {HOST}:{PORT} — {e}")
    if not ib.isConnected():
        raise Halt("HALT", f"Connection reported not connected to {HOST}:{PORT}")
    return ib


# ─── Step 2: Time & market status ────────────────────────────────────────────
def market_status_now() -> tuple[datetime, str]:
    now_et = datetime.now(ET)
    is_weekday = now_et.weekday() < 5
    t = now_et.time()
    if not is_weekday:
        status = "Closed (weekend)"
    elif t < dtime(4, 0):
        status = "Closed (overnight)"
    elif dtime(4, 0) <= t < dtime(9, 30):
        status = "Pre-market"
    elif dtime(9, 30) <= t <= dtime(16, 0):
        status = "Open"
    elif dtime(16, 0) < t <= dtime(20, 0):
        status = "Post-market"
    else:
        status = "Closed (overnight)"
    return now_et, status


# ─── Step 3: SPX price ───────────────────────────────────────────────────────
def fetch_spx_price(ib: IB) -> tuple[float, str]:
    spx = Index('SPX', 'CBOE', 'USD')
    ib.qualifyContracts(spx)
    ticker = ib.reqMktData(spx, '', False, False)
    for _ in range(10):
        ib.sleep(1)
        if ticker.last and not math.isnan(ticker.last):
            ib.cancelMktData(spx)
            return float(ticker.last), "LIVE"
        if ticker.close and not math.isnan(ticker.close):
            ib.cancelMktData(spx)
            return float(ticker.close), "LIVE (close)"
    ib.cancelMktData(spx)
    raise Halt("HALT", "SPX price unavailable — live feed returned NaN. Strict mode: no stale fallback.")


# ─── Step 4: VIX ─────────────────────────────────────────────────────────────
def fetch_vix(ib: IB) -> float:
    vix = Index('VIX', 'CBOE', 'USD')
    ib.qualifyContracts(vix)
    ticker = ib.reqMktData(vix, '', False, False)
    for _ in range(10):
        ib.sleep(1)
        if ticker.last and not math.isnan(ticker.last):
            ib.cancelMktData(vix)
            return float(ticker.last)
        if ticker.close and not math.isnan(ticker.close):
            ib.cancelMktData(vix)
            return float(ticker.close)
    ib.cancelMktData(vix)
    raise Halt("HALT", "VIX data unavailable — cannot assess risk.")


def vix_status(vix: float) -> str:
    if vix <= VIX_HARD_WARNING:
        return "CLEAR"
    return "WARNING"


# ─── Step 5: News lock ───────────────────────────────────────────────────────
def load_red_folder_calendar() -> list:
    if not os.path.exists(CALENDAR_PATH):
        return []
    with open(CALENDAR_PATH, 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data.get('events', [])


def check_news_lock(now_et: datetime) -> tuple[str, str, list]:
    """Returns (status, detail, upcoming_48h). status: CLEAR | ACTIVE."""
    events = load_red_folder_calendar()
    window = timedelta(minutes=NEWS_WINDOW_MINUTES)
    ahead_48h = timedelta(hours=48)
    active_detail = ""
    upcoming = []
    for ev in events:
        try:
            d = datetime.strptime(ev['date'], '%Y-%m-%d').date()
            t = datetime.strptime(ev['time_et'], '%H:%M').time()
            ev_dt = ET.localize(datetime.combine(d, t))
        except (KeyError, ValueError):
            continue
        delta = ev_dt - now_et
        abs_delta = abs(delta)
        if abs_delta <= window:
            if delta >= timedelta(0):
                active_detail = f"{ev['type']} ({ev.get('description','')}) in {int(delta.total_seconds() // 60)} min"
            else:
                active_detail = f"{ev['type']} ({ev.get('description','')}) {int(abs_delta.total_seconds() // 60)} min ago"
            return "ACTIVE", active_detail, upcoming
        if timedelta(0) < delta <= ahead_48h:
            upcoming.append({
                "type": ev['type'],
                "description": ev.get('description', ''),
                "date": ev['date'],
                "time_et": ev['time_et'],
                "hours_until": round(delta.total_seconds() / 3600, 1),
            })
    return "CLEAR", "", upcoming


# ─── Step 6: Capacity ────────────────────────────────────────────────────────
def count_active_structures(ib: IB) -> tuple[int, list]:
    positions = [p for p in ib.positions(ACCOUNT)
                 if p.contract.secType == 'OPT' and p.contract.symbol == 'SPX']
    by_expiry = defaultdict(list)
    for p in positions:
        by_expiry[p.contract.lastTradeDateOrContractMonth].append(p)

    structures = []
    for expiry, legs in by_expiry.items():
        puts = [l for l in legs if l.contract.right == 'P']
        calls = [l for l in legs if l.contract.right == 'C']
        short_puts = [l for l in puts if l.position < 0]
        long_puts = [l for l in puts if l.position > 0]
        short_calls = [l for l in calls if l.position < 0]
        long_calls = [l for l in calls if l.position > 0]
        has_put_spread = len(short_puts) >= 1 and len(long_puts) >= 1
        has_call_spread = len(short_calls) >= 1 and len(long_calls) >= 1
        if has_put_spread and has_call_spread:
            structures.append({
                "type": "IRON_CONDOR",
                "expiry": expiry,
                "put_short": max(l.contract.strike for l in short_puts),
                "put_long": min(l.contract.strike for l in long_puts),
                "call_short": min(l.contract.strike for l in short_calls),
                "call_long": max(l.contract.strike for l in long_calls),
            })
        elif has_put_spread:
            structures.append({
                "type": "BULL_PUT",
                "expiry": expiry,
                "short": max(l.contract.strike for l in short_puts),
                "long": min(l.contract.strike for l in long_puts),
            })
        elif has_call_spread:
            structures.append({
                "type": "BEAR_CALL",
                "expiry": expiry,
                "short": min(l.contract.strike for l in short_calls),
                "long": max(l.contract.strike for l in long_calls),
            })
        else:
            structures.append({"type": "UNKNOWN", "expiry": expiry,
                               "legs": len(legs)})
    return len(structures), structures


# ─── Step 7: Account financials ──────────────────────────────────────────────
def fetch_account_financials(ib: IB) -> dict:
    summary = {v.tag: v.value for v in ib.accountSummary(ACCOUNT)}
    def g(tag):
        try:
            return float(summary.get(tag, ''))
        except (ValueError, TypeError):
            return None
    return {
        "nlv": g('NetLiquidation'),
        "available_funds": g('AvailableFunds'),
        "excess_liquidity": g('ExcessLiquidity'),
        "maintenance_margin": g('MaintMarginReq'),
        "buying_power": g('BuyingPower'),
    }


# ─── Step 8: Chain scan ──────────────────────────────────────────────────────
def find_qualifying_expirations(ib: IB, now_et: datetime) -> list:
    spx = Index('SPX', 'CBOE', 'USD')
    ib.qualifyContracts(spx)
    chains = ib.reqSecDefOptParams(spx.symbol, '', spx.secType, spx.conId)
    if not chains:
        raise Halt("HALT", "SPX option chain parameters unavailable.")
    all_expirations = set()
    for ch in chains:
        all_expirations.update(ch.expirations)
    today = now_et.date()
    qualifying = []
    for exp_str in sorted(all_expirations):
        try:
            exp_date = datetime.strptime(exp_str, '%Y%m%d').date()
        except ValueError:
            continue
        dte = (exp_date - today).days
        if dte >= DTE_FLOOR:
            qualifying.append((exp_str, dte))
    return qualifying[:2]    # spec: next two qualifying expirations


def qualify_options_batch(ib: IB, expiration: str, strikes: list, right: str) -> dict:
    """Try SPXW (weekly) then SPX (monthly). Return map strike→qualified contract."""
    qualified_map = {}
    for tclass in ('SPXW', 'SPX'):
        contracts = [Option('SPX', expiration, s, right, 'SMART',
                            tradingClass=tclass, currency='USD') for s in strikes]
        try:
            q = ib.qualifyContracts(*contracts)
        except Exception:
            q = []
        for c in q:
            if c.conId and c.strike not in qualified_map:
                qualified_map[c.strike] = c
        if qualified_map:
            break
    return qualified_map


def fetch_chain_quotes(ib: IB, contracts_by_strike: dict) -> dict:
    """Subscribe to market data, wait for bids/asks to populate, return data dict."""
    tickers = {strike: ib.reqMktData(c, '', False, False)
               for strike, c in contracts_by_strike.items()}
    for _ in range(30):
        ib.sleep(1)
        populated = sum(1 for t in tickers.values()
                        if t.bid and t.bid > 0 and not math.isnan(t.bid)
                        and t.ask and t.ask > 0 and not math.isnan(t.ask))
        if populated >= len(tickers) * 0.85:
            break
    out = {}
    for strike, t in tickers.items():
        bid = t.bid if (t.bid and not math.isnan(t.bid) and t.bid > 0) else None
        ask = t.ask if (t.ask and not math.isnan(t.ask) and t.ask > 0) else None
        delta = None
        if t.modelGreeks and t.modelGreeks.delta is not None and not math.isnan(t.modelGreeks.delta):
            delta = float(t.modelGreeks.delta)
        if bid is not None and ask is not None:
            out[strike] = {"bid": float(bid), "ask": float(ask),
                           "mid": (float(bid) + float(ask)) / 2.0, "delta": delta}
    for c in contracts_by_strike.values():
        try:
            ib.cancelMktData(c)
        except Exception:
            pass
    return out


def strike_grid(spx: float, right: str) -> list:
    if right == 'P':
        low = spx * (1 - OTM_MAX_PCT)
        high = spx * (1 - OTM_MIN_PCT)
    else:
        low = spx * (1 + OTM_MIN_PCT)
        high = spx * (1 + OTM_MAX_PCT)
    lo = int(low // STRIKE_STEP) * STRIKE_STEP
    hi = int((high // STRIKE_STEP) + 1) * STRIKE_STEP
    return [float(s) for s in range(lo, hi + 1, STRIKE_STEP)]


def scan_expiration(ib: IB, expiration: str, dte: int, spx: float) -> dict:
    put_strikes = strike_grid(spx, 'P')
    call_strikes = strike_grid(spx, 'C')
    put_contracts = qualify_options_batch(ib, expiration, put_strikes, 'P')
    call_contracts = qualify_options_batch(ib, expiration, call_strikes, 'C')
    put_quotes = fetch_chain_quotes(ib, put_contracts) if put_contracts else {}
    call_quotes = fetch_chain_quotes(ib, call_contracts) if call_contracts else {}
    return {"expiration": expiration, "dte": dte,
            "puts": put_quotes, "calls": call_quotes}


# ─── Step 9: Build + rank candidates ─────────────────────────────────────────
def build_spreads(quotes: dict, right: str, spx: float) -> list:
    """Return list of viable (short_strike, long_strike, width) spreads with credits and delta."""
    out = []
    strikes = sorted(quotes.keys())
    for short in strikes:
        sdata = quotes[short]
        if sdata['delta'] is None:
            continue
        if abs(sdata['delta']) > SHORT_DELTA_MAX:
            continue
        distance = (spx - short) if right == 'P' else (short - spx)
        if distance <= 0:
            continue
        for width in SPREAD_WIDTHS:
            long = short - width if right == 'P' else short + width
            if long not in quotes:
                continue
            ldata = quotes[long]
            credit_cons = round(sdata['bid'] - ldata['ask'], 2)
            credit_mid = round(sdata['mid'] - ldata['mid'], 2)
            if credit_cons <= 0:
                continue
            out.append({
                "short": short, "long": long, "width": width,
                "short_bid": sdata['bid'], "short_ask": sdata['ask'],
                "long_bid": ldata['bid'], "long_ask": ldata['ask'],
                "short_delta": sdata['delta'],
                "credit_conservative": credit_cons, "credit_mid": credit_mid,
                "distance_otm_pts": distance,
                "distance_otm_pct": distance / spx * 100.0,
            })
    return out


def apply_bpe_and_guardrails(cand: Candidate, excess_liquidity: float,
                             nlv: float, maintenance_margin: float) -> Candidate:
    cand.bpe = round(cand.max_width * 100 - cand.net_credit_conservative * 100, 2)
    cand.max_loss_slippage_adj = round(cand.bpe + SLIPPAGE_BUFFER, 2)
    el_after = excess_liquidity - cand.bpe
    cand.cash_reserve_pass = el_after >= CASH_RESERVE_FLOOR
    if cand.bpe > 0:
        cand.roi_on_margin = round(cand.net_credit_conservative * 100 / cand.bpe * 100, 2)
    if nlv and nlv > 0:
        projected_margin = (maintenance_margin or 0) + cand.bpe
        cand.concentration_warning = projected_margin > CONCENTRATION_PCT_OF_NLV * nlv
    return cand


def build_candidates_for_expiration(exp_data: dict, spx: float) -> list:
    puts = build_spreads(exp_data['puts'], 'P', spx)
    calls = build_spreads(exp_data['calls'], 'C', spx)

    def mk_bull_put(p) -> Candidate:
        c = Candidate(structure="BULL_PUT", expiration=exp_data['expiration'],
                      dte=exp_data['dte'])
        c.put_short_strike = p['short']; c.put_long_strike = p['long']
        c.put_short_delta = p['short_delta']
        c.put_short_bid = p['short_bid']; c.put_long_ask = p['long_ask']
        c.put_width = p['width']
        c.put_credit_conservative = p['credit_conservative']
        c.put_credit_mid = p['credit_mid']
        c.net_credit_conservative = p['credit_conservative']
        c.net_credit_mid = p['credit_mid']
        c.max_width = p['width']
        c.breakeven_put = p['short'] - p['credit_conservative']
        c.distance_otm_put_pts = p['distance_otm_pts']
        c.distance_otm_put_pct = p['distance_otm_pct']
        c.probability_of_profit = round((1 - abs(p['short_delta'])) * 100, 2)
        return c

    def mk_bear_call(c_) -> Candidate:
        x = Candidate(structure="BEAR_CALL", expiration=exp_data['expiration'],
                      dte=exp_data['dte'])
        x.call_short_strike = c_['short']; x.call_long_strike = c_['long']
        x.call_short_delta = c_['short_delta']
        x.call_short_bid = c_['short_bid']; x.call_long_ask = c_['long_ask']
        x.call_width = c_['width']
        x.call_credit_conservative = c_['credit_conservative']
        x.call_credit_mid = c_['credit_mid']
        x.net_credit_conservative = c_['credit_conservative']
        x.net_credit_mid = c_['credit_mid']
        x.max_width = c_['width']
        x.breakeven_call = c_['short'] + c_['credit_conservative']
        x.distance_otm_call_pts = c_['distance_otm_pts']
        x.distance_otm_call_pct = c_['distance_otm_pct']
        x.probability_of_profit = round((1 - abs(c_['short_delta'])) * 100, 2)
        return x

    def mk_iron_condor(p, c_) -> Candidate:
        ic = Candidate(structure="IRON_CONDOR", expiration=exp_data['expiration'],
                       dte=exp_data['dte'])
        ic.put_short_strike = p['short']; ic.put_long_strike = p['long']
        ic.put_short_delta = p['short_delta']
        ic.put_short_bid = p['short_bid']; ic.put_long_ask = p['long_ask']
        ic.put_width = p['width']
        ic.put_credit_conservative = p['credit_conservative']
        ic.put_credit_mid = p['credit_mid']
        ic.call_short_strike = c_['short']; ic.call_long_strike = c_['long']
        ic.call_short_delta = c_['short_delta']
        ic.call_short_bid = c_['short_bid']; ic.call_long_ask = c_['long_ask']
        ic.call_width = c_['width']
        ic.call_credit_conservative = c_['credit_conservative']
        ic.call_credit_mid = c_['credit_mid']
        ic.net_credit_conservative = round(
            p['credit_conservative'] + c_['credit_conservative'], 2)
        ic.net_credit_mid = round(p['credit_mid'] + c_['credit_mid'], 2)
        # IC margin is on the wider wing only (one side can lose, not both)
        ic.max_width = max(p['width'], c_['width'])
        ic.breakeven_put = p['short'] - ic.net_credit_conservative
        ic.breakeven_call = c_['short'] + ic.net_credit_conservative
        ic.distance_otm_put_pts = p['distance_otm_pts']
        ic.distance_otm_put_pct = p['distance_otm_pct']
        ic.distance_otm_call_pts = c_['distance_otm_pts']
        ic.distance_otm_call_pct = c_['distance_otm_pct']
        # POP for IC: approx product of individual wing POPs
        pop_put = 1 - abs(p['short_delta'])
        pop_call = 1 - abs(c_['short_delta'])
        ic.probability_of_profit = round(pop_put * pop_call * 100, 2)
        return ic

    # Pick best per side: prefer delta ≤ preferred (0.10), then widest OTM
    def best_side(spreads):
        if not spreads:
            return None
        preferred = [s for s in spreads if abs(s['short_delta']) <= SHORT_DELTA_PREFERRED]
        pool = preferred if preferred else spreads
        return max(pool, key=lambda s: (s['distance_otm_pct'], s['credit_conservative']))

    candidates = []
    best_put = best_side(puts)
    best_call = best_side(calls)

    # Iron Condor first (priority 1) when both sides qualify
    if best_put and best_call:
        candidates.append(mk_iron_condor(best_put, best_call))
    if best_put:
        candidates.append(mk_bull_put(best_put))
    if best_call:
        candidates.append(mk_bear_call(best_call))

    return candidates


def annotate_suitability(c: Candidate) -> Candidate:
    reasons = []
    short_deltas = [d for d in (c.put_short_delta, c.call_short_delta) if d is not None]
    worst = max(abs(d) for d in short_deltas) if short_deltas else 0
    if worst <= SHORT_DELTA_PREFERRED:
        c.set_and_forget_suitable = True
        c.set_and_forget_reason = f"short delta ≤ {SHORT_DELTA_PREFERRED}"
    else:
        c.set_and_forget_suitable = False
        reasons.append(f"short delta {worst:.2f} > {SHORT_DELTA_PREFERRED} preferred threshold")
        c.set_and_forget_reason = "; ".join(reasons) or "monitor — delta above preferred"
    return c


def rank_candidates(cands: list) -> list:
    structure_rank = {"IRON_CONDOR": 0, "BULL_PUT": 1, "BEAR_CALL": 1}
    return sorted(
        cands,
        key=lambda c: (
            structure_rank.get(c.structure, 9),
            -c.roi_on_margin,
            -(c.distance_otm_put_pct or c.distance_otm_call_pct or 0),
        ),
    )


# ─── Step 10: Formatting ─────────────────────────────────────────────────────
def fmt_money(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    return f"${v:,.2f}"


def fmt_pct(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    return f"{v:.2f}%"


def format_report(r: Report) -> str:
    L = []
    L.append("═══════════════════════════════════════════════════════════════════")
    L.append(f"  /spx-trades  —  {r.timestamp_et}")
    L.append("═══════════════════════════════════════════════════════════════════")
    L.append("")
    L.append("[1] MARKET STATUS")
    L.append(f"  Time (ET)    : {r.timestamp_et}")
    L.append(f"  Market       : {r.market_status}")
    L.append(f"  SPX Price    : {fmt_money(r.spx_price)}  (Source: {r.spx_source})")
    L.append("")
    L.append("[2] RISK ASSESSMENT")
    vix_str = f"{r.vix:.2f}" if r.vix is not None else "n/a"
    L.append(f"  VIX          : {vix_str}  (Status: {r.vix_status})")
    lock = r.news_lock if not r.news_lock_detail else f"{r.news_lock} — {r.news_lock_detail}"
    L.append(f"  News Lock    : {lock}")
    if r.upcoming_events:
        L.append("  Upcoming 48h :")
        for e in r.upcoming_events:
            L.append(f"    • {e['type']} — {e['description']}  ({e['date']} {e['time_et']} ET, in {e['hours_until']}h)")
    else:
        L.append("  Upcoming 48h : None")
    L.append("")
    L.append("[3] CAPACITY CHECK")
    L.append(f"  Active structures       : {r.active_structures} / {MAX_ACTIVE_STRUCTURES}")
    if r.active_structure_summaries:
        for s in r.active_structure_summaries:
            if s['type'] == "IRON_CONDOR":
                L.append(f"    • IC {s['expiry']}  Put {s['put_long']:.0f}/{s['put_short']:.0f}  Call {s['call_short']:.0f}/{s['call_long']:.0f}")
            elif s['type'] == "BULL_PUT":
                L.append(f"    • Bull Put {s['expiry']}  {s['long']:.0f}/{s['short']:.0f}")
            elif s['type'] == "BEAR_CALL":
                L.append(f"    • Bear Call {s['expiry']}  {s['short']:.0f}/{s['long']:.0f}")
            else:
                L.append(f"    • {s['type']} {s['expiry']}  (legs: {s.get('legs','?')})")
    else:
        L.append("    • None")
    L.append(f"  Net Liquidation Value   : {fmt_money(r.nlv)}")
    L.append(f"  Available Funds         : {fmt_money(r.available_funds)}")
    L.append(f"  Excess Liquidity        : {fmt_money(r.excess_liquidity)}")
    L.append(f"  Maintenance Margin      : {fmt_money(r.maintenance_margin)}")
    L.append(f"  Capacity status         : {r.capacity_status}")
    L.append("")
    L.append("[4] TRADE PROPOSAL(S)")
    if r.halts:
        for h in r.halts:
            L.append(f"  [{h['code']}] {h['message']}")
    elif not r.proposals:
        L.append("  No qualifying proposals.")
    else:
        for i, p in enumerate(r.proposals, 1):
            L.append(f"  ── Proposal {i} ────────────────────────────────────────────")
            L.append(f"  Structure    : {p['structure']}")
            L.append(f"  Expiration   : {p['expiration']}  ({p['dte']} DTE)")
            if p.get('put_short_strike') is not None:
                L.append("")
                L.append("  Bull Put Leg:")
                L.append(f"    Short Put  : {p['put_short_strike']:.0f}  (delta: {p['put_short_delta']:.3f})")
                L.append(f"    Long Put   : {p['put_long_strike']:.0f}")
                L.append(f"    Width      : {int(p['put_width'])}pt")
                L.append(f"    Credit     : conservative {fmt_money(p['put_credit_conservative'])}, mid {fmt_money(p['put_credit_mid'])}")
            if p.get('call_short_strike') is not None:
                L.append("")
                L.append("  Bear Call Leg:")
                L.append(f"    Short Call : {p['call_short_strike']:.0f}  (delta: {p['call_short_delta']:.3f})")
                L.append(f"    Long Call  : {p['call_long_strike']:.0f}")
                L.append(f"    Width      : {int(p['call_width'])}pt")
                L.append(f"    Credit     : conservative {fmt_money(p['call_credit_conservative'])}, mid {fmt_money(p['call_credit_mid'])}")
            L.append("")
            L.append("  BPE Calculation:")
            L.append(f"    (Max Width × 100) − Net Credit × 100 = BPE")
            L.append(f"    ({int(p['max_width'])} × 100) − ${p['net_credit_conservative']*100:.2f} = ${p['bpe']:.2f}")
            L.append(f"    Slippage-Adjusted Max Loss : {fmt_money(p['max_loss_slippage_adj'])}")
            L.append(f"    Available Funds After      : {fmt_money((r.available_funds or 0) - p['bpe'])}")
            L.append(f"    Excess Liquidity After     : {fmt_money((r.excess_liquidity or 0) - p['bpe'])}")
            L.append(f"    Cash Reserve Check         : {'PASS' if p['cash_reserve_pass'] else 'FAIL'}")
            if p.get('concentration_warning'):
                L.append(f"    Concentration              : WARNING (maint margin + BPE > 80% of NLV)")
            L.append("")
            L.append(f"  Net Credit (conservative)  : {fmt_money(p['net_credit_conservative'])} / share,  {fmt_money(p['net_credit_conservative']*100)} per contract")
            L.append(f"  Net Credit (mid-price)     : {fmt_money(p['net_credit_mid'])} / share,  {fmt_money(p['net_credit_mid']*100)} per contract")
            L.append(f"  Max Profit                 : {fmt_money(p['net_credit_conservative']*100)}")
            L.append(f"  Max Loss (adj. slippage)   : {fmt_money(p['max_loss_slippage_adj'])}")
            L.append(f"  ROI on Margin              : {fmt_pct(p['roi_on_margin'])}")
            be_parts = []
            if p.get('breakeven_put') is not None:
                be_parts.append(f"{p['breakeven_put']:.2f} [Put]")
            if p.get('breakeven_call') is not None:
                be_parts.append(f"{p['breakeven_call']:.2f} [Call]")
            L.append(f"  Breakeven(s)               : {' / '.join(be_parts) if be_parts else 'n/a'}")
            dist_parts = []
            if p.get('distance_otm_put_pts') is not None:
                dist_parts.append(f"{p['distance_otm_put_pts']:.0f}pts / {p['distance_otm_put_pct']:.2f}% [Put]")
            if p.get('distance_otm_call_pts') is not None:
                dist_parts.append(f"{p['distance_otm_call_pts']:.0f}pts / {p['distance_otm_call_pct']:.2f}% [Call]")
            L.append(f"  Distance OTM               : {' — '.join(dist_parts) if dist_parts else 'n/a'}")
            L.append(f"  Probability of Profit      : {fmt_pct(p['probability_of_profit'])}")
            suit = "YES" if p['set_and_forget_suitable'] else f"MONITOR ({p['set_and_forget_reason']})"
            L.append(f"  Set-and-Forget suitability : {suit}")
            L.append("")
            L.append("  [5] EXIT ORDERS  (place as GTC at entry)")
            tp = round(p['net_credit_conservative'] * 0.50, 2)
            gamma_tp = round(p['net_credit_conservative'] * 0.25, 2)
            sl = round(p['net_credit_conservative'] * 2.00, 2)
            vix_sl = round(p['net_credit_conservative'] * 1.00, 2)
            dte_exit_date = (datetime.strptime(p['expiration'], '%Y%m%d')
                             - timedelta(days=DTE_FLOOR)).strftime('%Y-%m-%d')
            L.append(f"    Take Profit (50%)        : Buy to close at ${tp:.2f}")
            L.append(f"    Stop Loss (2× credit)    : Buy to close at ${sl:.2f}")
            L.append(f"    VIX Override SL (1×)     : Tighten to ${vix_sl:.2f} if VIX rises >10% intraday")
            L.append(f"    DTE Exit                 : Close on or before {dte_exit_date}")
            L.append(f"    Gamma TP (25%, near exp) : Buy to close at ${gamma_tp:.2f} if within 2h of expiry")
            L.append("")
    L.append("═══════════════════════════════════════════════════════════════════")
    if r.notes:
        L.append("Notes:")
        for n in r.notes:
            L.append(f"  • {n}")
        L.append("═══════════════════════════════════════════════════════════════════")
    return "\n".join(L)


# ─── Orchestrator ────────────────────────────────────────────────────────────
def run() -> Report:
    report = Report()
    ib = None
    try:
        # Step 1
        ib = connect_ib()
        # Step 2
        now_et, status = market_status_now()
        report.timestamp_et = now_et.strftime("%Y-%m-%d %H:%M:%S %Z")
        report.market_status = status
        # Step 3
        spx_price, spx_src = fetch_spx_price(ib)
        report.spx_price = spx_price
        report.spx_source = spx_src
        # Step 4
        vix = fetch_vix(ib)
        report.vix = vix
        report.vix_status = vix_status(vix)
        if vix > VIX_HARD_WARNING:
            report.halts.append({
                "code": "VIX_WARNING",
                "message": f"VIX is {vix:.2f} (> {VIX_HARD_WARNING}). Human confirmation required before proposals are generated. Re-run skill to confirm.",
            })
            return report
        # Step 5
        lock_status, lock_detail, upcoming = check_news_lock(now_et)
        report.news_lock = lock_status
        report.news_lock_detail = lock_detail
        report.upcoming_events = upcoming
        if lock_status == "ACTIVE":
            report.halts.append({
                "code": "NEWS_LOCK",
                "message": f"News Lock Active — {lock_detail}. No trades may be opened.",
            })
            return report
        # Step 6
        n_structs, summaries = count_active_structures(ib)
        report.active_structures = n_structs
        report.active_structure_summaries = summaries
        if n_structs >= MAX_ACTIVE_STRUCTURES:
            report.capacity_status = f"FULL ({n_structs}/{MAX_ACTIVE_STRUCTURES})"
            report.halts.append({
                "code": "CAPACITY",
                "message": f"Capacity reached — {n_structs} active structures already open. No new proposals generated.",
            })
        else:
            slots = MAX_ACTIVE_STRUCTURES - n_structs
            report.capacity_status = f"OPEN ({slots} slot{'s' if slots != 1 else ''} available)"
        # Step 7
        fin = fetch_account_financials(ib)
        report.nlv = fin['nlv']
        report.available_funds = fin['available_funds']
        report.excess_liquidity = fin['excess_liquidity']
        report.maintenance_margin = fin['maintenance_margin']
        report.buying_power = fin['buying_power']
        if report.excess_liquidity is None:
            raise Halt("HALT", "Excess Liquidity unavailable from account summary.")
        if report.halts:
            return report
        # Step 8
        expirations = find_qualifying_expirations(ib, now_et)
        if not expirations:
            raise Halt("HALT", f"No SPX expirations meet the {DTE_FLOOR} DTE floor.")
        report.notes.append(f"Scanning expirations: {', '.join(f'{e}({d}DTE)' for e,d in expirations)}")
        # Step 9
        all_candidates = []
        for exp_str, dte in expirations:
            exp_data = scan_expiration(ib, exp_str, dte, spx_price)
            cands = build_candidates_for_expiration(exp_data, spx_price)
            for c in cands:
                c = apply_bpe_and_guardrails(c, report.excess_liquidity,
                                             report.nlv or 0,
                                             report.maintenance_margin or 0)
                c = annotate_suitability(c)
                all_candidates.append(c)
        # Filter: hard-reject cash reserve failures
        surviving = [c for c in all_candidates if c.cash_reserve_pass]
        rejected = [c for c in all_candidates if not c.cash_reserve_pass]
        if rejected:
            report.notes.append(f"{len(rejected)} candidate(s) hard-rejected by $300 Excess Liquidity floor.")
        if not surviving:
            if all_candidates:
                report.halts.append({
                    "code": "HALT",
                    "message": "All proposals rejected — insufficient Excess Liquidity for any candidate.",
                })
            else:
                report.notes.append("No viable candidates built from the chain (delta/credit filters).")
            return report
        # One proposal per expiration; prefer IC if present for that expiry
        ranked = rank_candidates(surviving)
        chosen_by_exp = {}
        for c in ranked:
            if c.expiration not in chosen_by_exp:
                chosen_by_exp[c.expiration] = c
        report.proposals = [asdict(c) for c in chosen_by_exp.values()]
    except Halt as h:
        report.halts.append({"code": h.code, "message": h.message})
    finally:
        if ib is not None and ib.isConnected():
            ib.disconnect()
    return report


# ─── CLI ─────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="SPX Trades Engine — propose-only")
    ap.add_argument('--json', action='store_true', help='Output JSON instead of formatted report')
    ap.add_argument('--pretty', action='store_true', help='Pretty-print JSON (with --json)')
    args = ap.parse_args()

    report = run()

    if args.json:
        print(json.dumps(asdict(report), default=str,
                         indent=2 if args.pretty else None))
    else:
        print(format_report(report))
        if report.halts:
            sys.exit(2)


if __name__ == '__main__':
    main()
