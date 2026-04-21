import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

# Connection
HOST       = os.getenv("IBKR_HOST", "127.0.0.1")
PORT       = int(os.getenv("IBKR_PORT", "7497"))  # TWS Paper/Simulated default
CLIENT_ID  = int(os.getenv("IBKR_CLIENT_ID", "10"))
ACCOUNT    = os.getenv("IBKR_ACCOUNT", "")

# Safety guard — refuse to run against the live account
LIVE_ACCOUNT = "U9734854"
if ACCOUNT == LIVE_ACCOUNT:
    raise EnvironmentError(
        f"IBKR_ACCOUNT is set to the live account ({LIVE_ACCOUNT}). "
        "This environment is paper-trading only. Check your .env file."
    )

# Trading parameters
ACCOUNT_SIZE       = float(os.getenv("ACCOUNT_SIZE", "10000"))
MAX_RISK_PER_TRADE = float(os.getenv("MAX_RISK_PER_TRADE", "1000"))
MAX_RISK_PCT       = float(os.getenv("MAX_RISK_PCT", "0.03"))

# DTE range
MIN_DTE = int(os.getenv("MIN_DTE", "45"))
MAX_DTE = int(os.getenv("MAX_DTE", "60"))

# Delta targets
MIN_DELTA = float(os.getenv("MIN_DELTA", "0.10"))
MAX_DELTA = float(os.getenv("MAX_DELTA", "0.15"))

# Paths
BASE_DIR    = Path(__file__).parent
DATA_DIR    = BASE_DIR / "data"
LOGS_DIR    = BASE_DIR / "logs"
REPORTS_DIR = BASE_DIR / "reports"

for _dir in (DATA_DIR, LOGS_DIR, REPORTS_DIR):
    _dir.mkdir(exist_ok=True)
