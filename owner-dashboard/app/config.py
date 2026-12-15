"""
config.py — Configuration for the standalone Owner Dashboard server.

Reads settings from environment variables so you can deploy this on any
server (Render, Railway, VPS) for a particular client shop.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
LOGS_DIR = Path(os.getenv("DASHBOARD_LOGS_DIR", str(BASE_DIR / "logs"))).resolve()
DB_PATH = Path(os.getenv("DASHBOARD_DB_PATH", str(BASE_DIR / "owner_dashboard.sqlite"))).resolve()

LOGS_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# Particular client/shop configuration
SHOP_ID = os.getenv("SHOP_ID", "bhavi-main").strip()
SHOP_NAME = os.getenv("SHOP_NAME", "Bhavi Lehenga Studio").strip()

# Secret key used by the client's desktop app (X-Client-Key header) to push requests & stats
CLIENT_API_KEY = os.getenv("CLIENT_API_KEY", "change-this-client-api-key").strip()

# Initial owner credentials (seeded once on first run if no owner exists)
DEFAULT_OWNER_USERNAME = os.getenv("OWNER_USERNAME", "owner").strip()
DEFAULT_OWNER_PASSWORD = os.getenv("OWNER_PASSWORD", "owner123").strip()

SESSION_TTL_HOURS = int(os.getenv("SESSION_TTL_HOURS", "72"))
APP_VERSION = "1.0.0"
