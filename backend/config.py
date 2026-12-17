"""
config.py — Centralized path and environment configuration.

Handles paths safely whether running in:
  1. Local development (python / uvicorn)
  2. Frozen desktop binary (PyInstaller .exe via sys._MEIPASS & sys.executable)
"""

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Central License Checker & Subscription API Configuration
# ---------------------------------------------------------------------------
LICENSE_API_BASE = os.getenv("LICENSE_API_BASE", "https://darshan-seq.onrender.com").rstrip("/")
OWNER_DASHBOARD_URL = os.getenv("OWNER_DASHBOARD_URL", "https://owner.ajjidihatti.com").rstrip("/")
DEFAULT_OWNER_PASSWORD = os.getenv("DEFAULT_OWNER_PASSWORD", "owner123")
_raw_shop_id = os.getenv("SHOP_ID", "").strip()
SHOP_ID = int(_raw_shop_id) if _raw_shop_id and _raw_shop_id.isdigit() else None
SHOP_NAME = os.getenv("SHOP_NAME", "").strip()

# ---------------------------------------------------------------------------
# Supabase License Credentials (legacy / fallback)
# ---------------------------------------------------------------------------
SUPABASE_URL = "https://wyxzoqggpbpmfmbmzlwa.supabase.co"
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Ind5eHpvcWdncGJwbWZtYm16bHdhIiwicm9sZSI6"
    "ImFub24iLCJpYXQiOjE3ODUyOTk4MjUsImV4cCI6MjEwMDg3NTgyNX0"
    ".qBqPSyxegjwSKuo2WJ2EZY09cWOhn4THK-PL4MN4qjc"
)

if getattr(sys, "frozen", False):
    # Running inside a PyInstaller .exe bundle
    DATA_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", DATA_DIR)).resolve()
else:
    # Standard python execution
    DATA_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = DATA_DIR

# ---------------------------------------------------------------------------
# Production Storage & Paths
# ---------------------------------------------------------------------------
APP_ENV = "prod"
IS_DEV = False

APP_VERSION = "2.4.7"
DB_PATH = DATA_DIR / "lehenga_inventory.sqlite"
UPLOADS_DIR = DATA_DIR / "uploads"
LOGS_DIR = DATA_DIR / "logs"
BACKUPS_DIR = DATA_DIR / "backups"
CSV_BACKUP_PATH = BACKUPS_DIR / "inventory_backup.csv"

FRONTEND_DIR = BUNDLE_DIR / "frontend"

# Ensure required directories exist
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)


_ip_cache_value: str = ""
_ip_cache_candidates: list[str] = []
_ip_cache_time: float = 0.0
_IP_CACHE_TTL: float = 30.0

# Common virtual-adapter / container / VPN subnets to deprioritize on Windows & Mac
_VIRTUAL_PREFIXES = (
    "192.168.56.",   # VirtualBox Host-Only
    "192.168.99.",   # Docker Toolbox
    "192.168.122.",  # libvirt / KVM
    "192.168.137.",  # Windows Mobile Hotspot / ICS
    "172.17.",       # Docker default bridge
    "172.18.",       # Docker network
    "172.19.",       # Docker network
    "172.20.",       # Docker / WSL
    "100.64.",       # Tailscale / CGNAT VPN
)


def _is_usable_lan_ip(ip: str) -> bool:
    """Return True if IP is a non-loopback, non-APIPA IPv4 address."""
    return bool(ip) and not ip.startswith("127.") and not ip.startswith("169.254.")


def _ip_priority(ip: str, default_route_ip: str) -> tuple[int, int]:
    """Rank LAN IPv4 addresses so real Wi-Fi/Ethernet IPs beat virtual/VPN adapters."""
    is_virtual = any(ip.startswith(prefix) for prefix in _VIRTUAL_PREFIXES)
    if ip.startswith("192.168.") and not is_virtual:
        tier = 0
    elif not is_virtual and (ip.startswith("10.") or ip.startswith("172.")):
        tier = 1
    elif not is_virtual:
        tier = 2
    else:
        tier = 3
    return (tier, 0 if ip == default_route_ip else 1)


def get_local_ip_candidates() -> list[str]:
    """Return ranked local LAN IPv4 candidates (best Wi-Fi/Ethernet IP first), cached for 30s."""
    import socket
    import time

    global _ip_cache_value, _ip_cache_candidates, _ip_cache_time
    now = time.monotonic()
    if _ip_cache_candidates and (now - _ip_cache_time) < _IP_CACHE_TTL:
        return list(_ip_cache_candidates)

    seen: set[str] = set()
    default_route_ip = ""

    # 1. Fast UDP socket probes (no actual packets sent; short timeout avoids offline stalls)
    for target in (("8.8.8.8", 80), ("192.168.1.1", 80), ("192.168.0.1", 80), ("10.0.0.1", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(0.05)
                s.connect(target)
                ip = s.getsockname()[0]
                if _is_usable_lan_ip(ip):
                    if not default_route_ip:
                        default_route_ip = ip
                    seen.add(ip)
        except Exception:
            pass

    # 2. Inspect all local network interfaces via hostname to catch multi-homed Wi-Fi/LAN adapters
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if _is_usable_lan_ip(ip):
                seen.add(ip)
    except Exception:
        pass

    candidates = sorted(seen, key=lambda ip: _ip_priority(ip, default_route_ip))
    if not candidates:
        candidates = ["127.0.0.1"]

    _ip_cache_candidates = candidates
    _ip_cache_value = candidates[0]
    _ip_cache_time = now
    return list(candidates)


def get_local_ip() -> str:
    """Best-effort local network IP for mobile connections (offline & online LAN), cached for 30s."""
    return get_local_ip_candidates()[0]


