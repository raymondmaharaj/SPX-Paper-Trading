"""
Basic connectivity test for IBKR paper trading environment.
Run this first to confirm IB Gateway (paper) is reachable before writing any strategy code.

Usage:
    python test_connection.py
"""

import sys
import logging
import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

try:
    from ib_insync import IB, util
    util.logToConsole(logging.WARNING)
except ImportError:
    log.error("ib_insync not installed. Run: pip install ib_insync")
    sys.exit(1)


def test_connection() -> bool:
    log.info("=== IBKR Paper Trading — Connection Test ===")
    log.info(f"  Host:      {config.HOST}")
    log.info(f"  Port:      {config.PORT}  (IB Gateway paper)")
    log.info(f"  Client ID: {config.CLIENT_ID}")
    log.info(f"  Account:   {config.ACCOUNT}")

    ib = IB()
    try:
        ib.connect(config.HOST, config.PORT, clientId=config.CLIENT_ID, timeout=15)
    except Exception as e:
        log.error(f"Connection failed: {e}")
        log.error(
            "Make sure IB Gateway is running in Paper Trading mode "
            f"and API connections are enabled on port {config.PORT}."
        )
        return False

    log.info("Connected successfully.")

    # Confirm the account matches what we expect
    accounts = ib.managedAccounts()
    log.info(f"Managed accounts visible: {accounts}")

    if config.ACCOUNT not in accounts:
        log.warning(
            f"Expected account {config.ACCOUNT} not in managed accounts. "
            "Check IBKR_ACCOUNT in .env."
        )
    else:
        log.info(f"Account {config.ACCOUNT} confirmed.")

    # Pull account summary to verify data flow
    summary = ib.accountSummary(config.ACCOUNT)
    fields = {s.tag: s.value for s in summary if s.currency in ("USD", "AUD", "")}
    for tag in ("NetLiquidation", "TotalCashValue", "BuyingPower"):
        if tag in fields:
            log.info(f"  {tag}: {fields[tag]}")

    ib.disconnect()
    log.info("Disconnected cleanly.")
    return True


if __name__ == "__main__":
    ok = test_connection()
    sys.exit(0 if ok else 1)
