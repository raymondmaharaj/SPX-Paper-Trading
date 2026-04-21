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
| U24994634 | Paper / Simulated Trading — use here |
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

## Running the connection test
```
python test_connection.py
```
TWS must be open and logged in to Simulated Trading before running.

## Live environment location
`C:\Users\raymo\Downloads\SPX Bull Put` — separate repo, do not cross-reference.
