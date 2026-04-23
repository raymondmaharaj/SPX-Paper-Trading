# SPX Paper Trading — Claude Code Instructions

## Environment purpose
This is the **paper/simulated trading** environment only. It connects to Trader Workstation (TWS)
in Simulated Trading mode. It must never be used with the live account U9734854.

## IBKR TWS API Settings (Simulated Trading)
Confirmed from TWS > Configure > API > Settings:

| Setting | Value |
|---|---|
| Socket port | **7497** |
| Enable ActiveX and Socket Clients | ✅ Yes |
| Read-Only API | ☐ No |
| TotalQuantity for mutual fund BUY orders | ☐ No |
| Download open orders on connection | ✅ Yes |
| Include virtual FX positions when sending portfolio | ✅ Yes |
| Prepare DailyPnL when downloading positions | ✅ Yes |
| Send status updates for Volatility orders (Continuous Update) | ✅ Yes |
| Encode API messages / instrument names | ASCII 7 (Python, Java, .NET) |

## Accounts
| Account | Purpose |
|---|---|
| DUP654926 | Paper / Simulated Trading — use here (TWS assigns DUP prefix) |
| U9734854 | Live — never use in this environment |

## Connection defaults
- Host: `127.0.0.1`
- Port: `7497` (TWS Simulated) — **not** 4002 (IB Gateway paper)
- Client ID: `10` (avoids conflict with live env which uses 1 & 2)

## Key files
- `.env` — credentials and port (gitignored, never commit)
- `.env.example` — safe template committed to git
- `config.py` — single source of truth; has a hard guard blocking live account
- `test_connection.py` — run first to verify TWS is reachable

## Python environment setup
Requires Python 3.14+. Install dependencies once:
```
pip install -r requirements.txt
```
`scipy` must also be installed for Greeks calculations (not in requirements.txt — install separately if missing):
```
pip install scipy
```

## Running the connection test
```
python test_connection.py
```
TWS must be open and logged into **Simulated Trading mode** (not live) before running. In TWS: File > Switch to Simulated Trading, or launch TWS and select the paper account `DUP654926` at login.

## Scripts in this project
| Script | Purpose |
|---|---|
| `test_connection.py` | Verify TWS paper connection is reachable |
| `scan_bull_puts.py` | Scan SPX puts and propose Bull Put spreads for a given expiry |
| `spx_paper_trade.py` | Main SPX trade proposal engine for paper trading |
| `config.py` | Configuration/constants — not runnable directly |

## Naming Conventions
**All code in this paper trading ecosystem must include "paper" in naming conventions** to clearly distinguish it from the live trading environment (`C:\Users\raymo\Downloads\SPX Bull Put`).

Examples:
- Scripts: `spx_paper_trade.py`, `scan_paper_puts.py`
- Modules: `paper_portfolio.py`, `paper_risk.py`
- Classes: `PaperTrade`, `PaperAccount`, `PaperPosition`
- Functions: `paper_validate_account()`, `paper_calculate_margin()`
- Variables: `paper_account_id`, `paper_nlv`, `paper_positions`

This naming convention prevents accidental cross-environment contamination and ensures clarity in a dual-environment setup.

## Live environment location
`C:\Users\raymo\Downloads\SPX Bull Put` — separate repo, do not cross-reference.
