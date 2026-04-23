---
name: spx-trades-paper
description: TEST VERSION of /spx-trades. Runs the SPX credit-spread proposal engine against IBKR Paper Gateway (port 4002, account DUP654926). Identical logic to the live skill — use this to validate engine behaviour before relying on /spx-trades in the live environment. Use when user types /spx-trades-paper or asks to test the SPX trade engine on paper.
---

# /spx-trades-paper — SPX Trades Engine (PAPER / TEST)

**THIS IS THE TEST ENVIRONMENT.** All data is real market data but the account is paper (DUP654926, port 4002). No real money. Read-Only API is OFF on this Gateway — orders can be placed in future auto-execute testing.

Working directory: `C:\Users\raymo\Documents\SPX-Paper-Trading`

## Differences from /spx-trades (live)

| Item | Live (/spx-trades) | Paper (/spx-trades-paper) |
|---|---|---|
| Account | U9734854 | DUP654926 |
| Port | 4001 | 4002 |
| Read-Only API | ON (no orders) | OFF (orders possible) |
| Working dir | SPX Bull Put | SPX-Paper-Trading |
| Skill name | /spx-trades | /spx-trades-paper |

Everything else — strategy rules, guardrails, BPE math, DTE floors, news lock, VIX gate, output format — is **identical**. If behaviour differs between live and paper runs, the cause is account state (positions, margin) not the engine.

## Procedure

Identical to /spx-trades except:

### 1. Run the engine (JSON mode)

```
cd "C:\Users\raymo\Documents\SPX-Paper-Trading" && python spx_trades.py --json --pretty
```

The engine reads `.env` in that folder (port 4002, account DUP654926). The safety guard in the engine will refuse to run if .env ever accidentally sets ACCOUNT=U9734854.

### 2. Web cross-check for Red Folder events

Same as live — run a web_search for Red Folder economic events within ±30 minutes of current ET. If found and not in local JSON, flag it and halt proposals. Remind user to add the event to `data/red_folder_calendar.json`.

### 3. VIX confirmation gate

Same as live — if VIX > 25, halt and request human confirmation before proceeding.

### 4. Present the formatted report

If no blocking halts, run:

```
cd "C:\Users\raymo\Documents\SPX-Paper-Trading" && python spx_trades.py
```

Display the report verbatim. Label the output clearly at the top:

```
⚠️  PAPER TRADING — DUP654926 — NOT REAL MONEY
```

### 5. Capacity and position note

Paper positions may differ from live positions. The capacity check reads paper account positions — paper may show 0 active structures even while live is at 2/2. This is expected and correct.

## Safety rules

- **Never** run this skill's commands against port 4001 or account U9734854.
- If the user asks to "place the trade" — this is paper mode, so in future auto-execute builds this is the right place to test it. But v1.0 is still propose-only here too.
- If a proposal looks wrong (credit = $0, delta = null, no chain data), check that the Paper Gateway is running and logged in on port 4002 before debugging the engine.

## Connection test

Before running `/spx-trades-paper` for the first time in a session, run:

```
cd "C:\Users\raymo\Documents\SPX-Paper-Trading" && python test_connection.py
```

This confirms port 4002 / DUP654926 is reachable before the engine burns 60+ seconds on chain scanning.
