"""
config.py
---------
Loads all environment variables from .env and exposes them as typed
constants used throughout the trading agent.  Import this module
anywhere you need a setting — never read os.environ directly.

Missing API keys never crash the app — they are set to "" and the
relevant modules skip gracefully. The web dashboard settings page
lets you add keys at any time without touching files.
"""

import os
import logging
from typing import List
from dotenv import load_dotenv

# Load .env file from the project root (same directory as this file)
load_dotenv(override=True)

logger = logging.getLogger(__name__)

# ── Helper ────────────────────────────────────────────────────────────────────

def _optional(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def reload() -> None:
    """Re-read .env from disk and update all module-level variables."""
    global ANTHROPIC_API_KEY, ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPACA_BASE_URL
    global DISCORD_BOT_TOKEN, DISCORD_CHANNEL_IDS
    global FMP_API_KEY, ALPHA_VANTAGE_API_KEY, NEWS_API_KEY
    global REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT
    global TWITTER_BEARER_TOKEN
    global NOTIFICATION_METHOD, EMAIL_SENDER, EMAIL_PASSWORD, EMAIL_RECIPIENT
    global TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
    global APPROVAL_MODE

    load_dotenv(override=True)

    ANTHROPIC_API_KEY    = _optional("ANTHROPIC_API_KEY")
    ALPACA_API_KEY       = _optional("ALPACA_API_KEY")
    ALPACA_SECRET_KEY    = _optional("ALPACA_SECRET_KEY")
    ALPACA_BASE_URL      = _optional("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
    DISCORD_BOT_TOKEN    = _optional("DISCORD_BOT_TOKEN")
    _raw                 = _optional("DISCORD_CHANNEL_IDS", "")
    DISCORD_CHANNEL_IDS  = [int(c.strip()) for c in _raw.split(",") if c.strip()] if _raw else []
    FMP_API_KEY          = _optional("FMP_API_KEY")
    ALPHA_VANTAGE_API_KEY = _optional("ALPHA_VANTAGE_API_KEY")
    NEWS_API_KEY         = _optional("NEWS_API_KEY")
    REDDIT_CLIENT_ID     = _optional("REDDIT_CLIENT_ID")
    REDDIT_CLIENT_SECRET = _optional("REDDIT_CLIENT_SECRET")
    REDDIT_USER_AGENT    = _optional("REDDIT_USER_AGENT", "trading_agent/1.0")
    TWITTER_BEARER_TOKEN = _optional("TWITTER_BEARER_TOKEN")
    NOTIFICATION_METHOD  = _optional("NOTIFICATION_METHOD", "email")
    EMAIL_SENDER         = _optional("EMAIL_SENDER")
    EMAIL_PASSWORD       = _optional("EMAIL_PASSWORD")
    EMAIL_RECIPIENT      = _optional("EMAIL_RECIPIENT")
    TELEGRAM_BOT_TOKEN   = _optional("TELEGRAM_BOT_TOKEN")
    TELEGRAM_CHAT_ID     = _optional("TELEGRAM_CHAT_ID")
    APPROVAL_MODE        = _optional("APPROVAL_MODE", "true").lower() == "true"
    logger.debug("Config reloaded from .env")


def is_configured(key: str) -> bool:
    """Return True if the env var is set and non-empty."""
    return bool(os.getenv(key))


# ── Anthropic ─────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY: str = _optional("ANTHROPIC_API_KEY")
CLAUDE_MODEL: str = "claude-sonnet-4-6"

# ── Alpaca ────────────────────────────────────────────────────────────────────
ALPACA_API_KEY: str = _optional("ALPACA_API_KEY")
ALPACA_SECRET_KEY: str = _optional("ALPACA_SECRET_KEY")
ALPACA_BASE_URL: str = _optional("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

# ── Discord ───────────────────────────────────────────────────────────────────
DISCORD_BOT_TOKEN: str = _optional("DISCORD_BOT_TOKEN")
_channel_ids_raw: str = _optional("DISCORD_CHANNEL_IDS", "")
DISCORD_CHANNEL_IDS: List[int] = (
    [int(cid.strip()) for cid in _channel_ids_raw.split(",") if cid.strip()]
    if _channel_ids_raw
    else []
)

# ── Financial Modeling Prep ───────────────────────────────────────────────────
FMP_API_KEY: str = _optional("FMP_API_KEY")
FMP_BASE_URL: str = "https://financialmodelingprep.com/stable"

# ── Alpha Vantage ─────────────────────────────────────────────────────────────
ALPHA_VANTAGE_API_KEY: str = _optional("ALPHA_VANTAGE_API_KEY")

# ── NewsAPI ───────────────────────────────────────────────────────────────────
NEWS_API_KEY: str = _optional("NEWS_API_KEY")

# ── Reddit ────────────────────────────────────────────────────────────────────
REDDIT_CLIENT_ID: str = _optional("REDDIT_CLIENT_ID")
REDDIT_CLIENT_SECRET: str = _optional("REDDIT_CLIENT_SECRET")
REDDIT_USER_AGENT: str = _optional("REDDIT_USER_AGENT", "trading_agent/1.0")

# ── Twitter / X ───────────────────────────────────────────────────────────────
TWITTER_BEARER_TOKEN: str = _optional("TWITTER_BEARER_TOKEN")

# ── Notifications ─────────────────────────────────────────────────────────────
NOTIFICATION_METHOD: str = _optional("NOTIFICATION_METHOD", "email")
EMAIL_SENDER: str = _optional("EMAIL_SENDER")
EMAIL_PASSWORD: str = _optional("EMAIL_PASSWORD")
EMAIL_RECIPIENT: str = _optional("EMAIL_RECIPIENT")
TELEGRAM_BOT_TOKEN: str = _optional("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID: str = _optional("TELEGRAM_CHAT_ID")

# ── Trading mode ──────────────────────────────────────────────────────────────
# APPROVAL_MODE=true → notify and wait for "yes"/"no" before each trade
APPROVAL_MODE: bool = _optional("APPROVAL_MODE", "true").lower() == "true"
APPROVAL_TIMEOUT_SECONDS: int = 600   # 10 minutes before trade expires

# ── Portfolio rules ───────────────────────────────────────────────────────────
STARTING_CASH: float = 2_000.00
MAX_POSITIONS: int = 5
MAX_POSITION_SIZE_PCT: float = 0.10       # 10 % of portfolio per trade
CASH_RESERVE_PCT: float = 0.25           # Always keep 25 % cash
MIN_CONFIDENCE_TO_TRADE: int = 65        # Claude score 0–100
STOP_LOSS_ATR_MULTIPLE: float = 2.0
MIN_REWARD_RISK_RATIO: float = 2.0
DAILY_LOSS_LIMIT_PCT: float = 0.05       # Halt if down 5 % in a day
CONSECUTIVE_LOSS_HALT: int = 3           # Pause after 3 losses in a row
MAX_SECTOR_CONCENTRATION: int = 2        # Max 2 positions per sector

# ── Quality gates ─────────────────────────────────────────────────────────────
MIN_MARKET_CAP: float = 2_000_000_000   # $2 billion
MIN_AVG_DAILY_VOLUME: int = 1_000_000
EARNINGS_BLACKOUT_DAYS: int = 5         # Skip if earnings within N days

# ── Subreddits to scan ────────────────────────────────────────────────────────
REDDIT_SUBREDDITS: List[str] = [
    "wallstreetbets",
    "stocks",
    "investing",
    "SecurityAnalysis",
    "StockMarket",
    "options",
]

# ── Social score weights ──────────────────────────────────────────────────────
SOCIAL_WEIGHT_REDDIT: float = 0.30
SOCIAL_WEIGHT_GOOGLE: float = 0.20
SOCIAL_WEIGHT_NEWS: float = 0.25
SOCIAL_WEIGHT_TWITTER: float = 0.25

# ── Kill switch ───────────────────────────────────────────────────────────────
HALT_FILE: str = "HALT.txt"   # If this file exists in project root, stop trading

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_LEVEL: str = _optional("LOG_LEVEL", "INFO")
LOG_FORMAT: str = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT: str = "%Y-%m-%d %H:%M:%S"


def configure_logging() -> None:
    """Call once at startup to configure the root logger."""
    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
        format=LOG_FORMAT,
        datefmt=LOG_DATE_FORMAT,
    )
    logger.debug("Logging configured at level %s", LOG_LEVEL)
