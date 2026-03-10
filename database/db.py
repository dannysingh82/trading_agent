"""
database/db.py
--------------
SQLite setup and all database operations for the trading agent.

Tables:
    signals         — Raw signals detected from Discord and social sources
    analyses        — Full technical + fundamental analysis results per ticker per run
    recommendations — Daily Top 5 ranked lists
    trades          — Every trade placed (entry price, exit price, P&L)
    positions       — Currently open positions
    portfolio       — Portfolio value snapshots over time
    performance     — Win rate and signal source performance tracking

All writes use transactions. Call init_db() once at startup.
"""

import sqlite3
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Database file lives in the project root
DB_PATH = Path(__file__).parent.parent / "trading_agent.db"


@contextmanager
def get_connection():
    """Context manager that yields a sqlite3 connection and commits/rolls back."""
    conn = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")   # Better concurrency
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ────────────────────────────────────────────────────────────────────

_SCHEMA = """
-- Raw signals from all sources
CREATE TABLE IF NOT EXISTS signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT    NOT NULL,
    source          TEXT    NOT NULL,   -- discord | reddit | news | twitter | google | manual
    raw_text        TEXT,               -- Original message / headline
    score           REAL    DEFAULT 0,  -- Normalised score 0-1
    detected_at     TEXT    NOT NULL,   -- ISO-8601 UTC timestamp
    processed       INTEGER DEFAULT 0   -- 0 = not yet analysed
);

-- Full analysis results per ticker per run
CREATE TABLE IF NOT EXISTS analyses (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT    NOT NULL,
    run_at              TEXT    NOT NULL,   -- ISO-8601 UTC timestamp
    -- Social
    social_score        REAL,
    reddit_score        REAL,
    google_score        REAL,
    news_score          REAL,
    twitter_score       REAL,
    -- Technical
    technical_score     REAL,
    trend_assessment    TEXT,
    momentum_assessment TEXT,
    volume_confirmed    INTEGER,            -- boolean
    entry_price_low     REAL,
    entry_price_high    REAL,
    stop_loss           REAL,
    take_profit         REAL,
    rr_ratio            REAL,
    -- Fundamental
    fundamental_score   REAL,
    valuation_score     REAL,
    growth_score        REAL,
    health_score        REAL,
    profitability_score REAL,
    passed_quality_gate INTEGER,            -- boolean
    quality_gate_reason TEXT,
    -- Claude composite
    confidence_score    REAL,
    claude_summary      TEXT,
    -- Raw JSON payloads for debugging
    technical_json      TEXT,
    fundamental_json    TEXT
);

-- Daily Top 5 recommendation lists
CREATE TABLE IF NOT EXISTS recommendations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT    NOT NULL,   -- YYYY-MM-DD
    rank        INTEGER NOT NULL,   -- 1-5
    ticker      TEXT    NOT NULL,
    social_score REAL,
    confidence  REAL,
    reason      TEXT,
    analysis_id INTEGER REFERENCES analyses(id),
    created_at  TEXT    NOT NULL
);

-- Every trade placed
CREATE TABLE IF NOT EXISTS trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT    NOT NULL,
    direction       TEXT    NOT NULL,   -- buy | sell
    quantity        INTEGER NOT NULL,
    entry_price     REAL    NOT NULL,
    exit_price      REAL,
    stop_loss       REAL,
    take_profit     REAL,
    entry_time      TEXT    NOT NULL,   -- ISO-8601 UTC
    exit_time       TEXT,
    exit_reason     TEXT,               -- stop_loss | take_profit | manual | eod
    pnl             REAL,
    pnl_pct         REAL,
    confidence      REAL,
    alpaca_order_id TEXT,
    analysis_id     INTEGER REFERENCES analyses(id)
);

-- Currently open positions
CREATE TABLE IF NOT EXISTS positions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id        INTEGER NOT NULL REFERENCES trades(id),
    ticker          TEXT    NOT NULL,
    quantity        INTEGER NOT NULL,
    entry_price     REAL    NOT NULL,
    current_price   REAL,
    stop_loss       REAL,
    take_profit     REAL,
    unrealised_pnl  REAL,
    opened_at       TEXT    NOT NULL,
    last_updated    TEXT    NOT NULL
);

-- Portfolio value snapshots
CREATE TABLE IF NOT EXISTS portfolio (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_time   TEXT    NOT NULL,
    cash            REAL    NOT NULL,
    positions_value REAL    NOT NULL,
    total_value     REAL    NOT NULL,
    num_positions   INTEGER NOT NULL,
    daily_pnl       REAL,
    total_pnl       REAL,
    total_pnl_pct   REAL
);

-- Trades awaiting manual approval (APPROVAL_MODE=true)
CREATE TABLE IF NOT EXISTS pending_trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker          TEXT    NOT NULL,
    quantity        INTEGER NOT NULL,
    entry_price     REAL    NOT NULL,
    stop_loss       REAL    NOT NULL,
    take_profit     REAL    NOT NULL,
    confidence      REAL    NOT NULL,
    reasoning       TEXT,
    status          TEXT    DEFAULT 'pending',  -- pending | approved | rejected | expired
    created_at      TEXT    NOT NULL,
    decided_at      TEXT,
    expires_at      TEXT    NOT NULL,
    analysis_json   TEXT                        -- full analysis dict as JSON
);

-- Signal source performance tracking
CREATE TABLE IF NOT EXISTS performance (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start    TEXT    NOT NULL,   -- YYYY-MM-DD
    period_end      TEXT    NOT NULL,
    source          TEXT    NOT NULL,   -- discord | reddit | news | twitter | combined
    total_signals   INTEGER DEFAULT 0,
    signals_traded  INTEGER DEFAULT 0,
    wins            INTEGER DEFAULT 0,
    losses          INTEGER DEFAULT 0,
    total_pnl       REAL    DEFAULT 0,
    avg_confidence  REAL,
    win_rate        REAL
);
"""

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_signals_ticker     ON signals(ticker);
CREATE INDEX IF NOT EXISTS idx_signals_detected   ON signals(detected_at);
CREATE INDEX IF NOT EXISTS idx_analyses_ticker    ON analyses(ticker);
CREATE INDEX IF NOT EXISTS idx_analyses_run_at    ON analyses(run_at);
CREATE INDEX IF NOT EXISTS idx_trades_ticker      ON trades(ticker);
CREATE INDEX IF NOT EXISTS idx_positions_ticker   ON positions(ticker);
CREATE INDEX IF NOT EXISTS idx_portfolio_snapshot ON portfolio(snapshot_time);
"""


def init_db() -> None:
    """Create all tables and indexes. Safe to call multiple times (IF NOT EXISTS)."""
    with get_connection() as conn:
        conn.executescript(_SCHEMA)
        conn.executescript(_INDEXES)
    logger.info("Database initialised at %s", DB_PATH)


# ── Signal helpers ────────────────────────────────────────────────────────────

def insert_signal(ticker: str, source: str, raw_text: str = "", score: float = 0.0) -> int:
    """Insert a new signal and return its row id."""
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO signals (ticker, source, raw_text, score, detected_at) VALUES (?,?,?,?,?)",
            (ticker.upper(), source, raw_text, score, now),
        )
        return cur.lastrowid


def get_unprocessed_signals() -> list[sqlite3.Row]:
    """Return all signals not yet run through analysis."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM signals WHERE processed=0 ORDER BY detected_at ASC"
        ).fetchall()


def mark_signal_processed(signal_id: int) -> None:
    with get_connection() as conn:
        conn.execute("UPDATE signals SET processed=1 WHERE id=?", (signal_id,))


# ── Portfolio helpers ─────────────────────────────────────────────────────────

def get_latest_portfolio_snapshot() -> Optional[sqlite3.Row]:
    """Return the most recent portfolio snapshot row."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM portfolio ORDER BY snapshot_time DESC LIMIT 1"
        ).fetchone()


def insert_portfolio_snapshot(
    cash: float,
    positions_value: float,
    num_positions: int,
    daily_pnl: float = 0.0,
    total_pnl: float = 0.0,
    starting_cash: float = 2000.0,
) -> None:
    total_value = cash + positions_value
    total_pnl_pct = ((total_value - starting_cash) / starting_cash) * 100 if starting_cash else 0
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO portfolio
               (snapshot_time, cash, positions_value, total_value,
                num_positions, daily_pnl, total_pnl, total_pnl_pct)
               VALUES (?,?,?,?,?,?,?,?)""",
            (now, cash, positions_value, total_value,
             num_positions, daily_pnl, total_pnl, total_pnl_pct),
        )


# ── Trade helpers ─────────────────────────────────────────────────────────────

def insert_trade(
    ticker: str,
    direction: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confidence: float,
    alpaca_order_id: str = "",
    analysis_id: Optional[int] = None,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            """INSERT INTO trades
               (ticker, direction, quantity, entry_price, stop_loss,
                take_profit, entry_time, confidence, alpaca_order_id, analysis_id)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (ticker.upper(), direction, quantity, entry_price, stop_loss,
             take_profit, now, confidence, alpaca_order_id, analysis_id),
        )
        return cur.lastrowid


def close_trade(
    trade_id: int,
    exit_price: float,
    exit_reason: str,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT entry_price, quantity FROM trades WHERE id=?", (trade_id,)
        ).fetchone()
        if row:
            pnl = (exit_price - row["entry_price"]) * row["quantity"]
            pnl_pct = ((exit_price - row["entry_price"]) / row["entry_price"]) * 100
            conn.execute(
                """UPDATE trades
                   SET exit_price=?, exit_time=?, exit_reason=?, pnl=?, pnl_pct=?
                   WHERE id=?""",
                (exit_price, now, exit_reason, pnl, pnl_pct, trade_id),
            )


def get_open_positions() -> list[sqlite3.Row]:
    with get_connection() as conn:
        return conn.execute("SELECT * FROM positions ORDER BY opened_at ASC").fetchall()


def insert_position(
    trade_id: int,
    ticker: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO positions
               (trade_id, ticker, quantity, entry_price, current_price,
                stop_loss, take_profit, unrealised_pnl, opened_at, last_updated)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (trade_id, ticker.upper(), quantity, entry_price, entry_price,
             stop_loss, take_profit, 0.0, now, now),
        )


def remove_position(trade_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM positions WHERE trade_id=?", (trade_id,))


def update_position_price(ticker: str, current_price: float) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """UPDATE positions
               SET current_price=?,
                   unrealised_pnl=(current_price - entry_price) * quantity,
                   last_updated=?
               WHERE ticker=?""",
            (current_price, now, ticker.upper()),
        )


# ── Pending trade helpers (APPROVAL_MODE) ─────────────────────────────────────

def insert_pending_trade(
    ticker: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confidence: float,
    reasoning: str,
    analysis_json: str = "",
    timeout_seconds: int = 600,
) -> int:
    now     = datetime.now(timezone.utc)
    expires = (now.timestamp() + timeout_seconds)
    expires_iso = datetime.fromtimestamp(expires, tz=timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            """INSERT INTO pending_trades
               (ticker, quantity, entry_price, stop_loss, take_profit,
                confidence, reasoning, status, created_at, expires_at, analysis_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ticker.upper(), quantity, entry_price, stop_loss, take_profit,
             confidence, reasoning, "pending", now.isoformat(), expires_iso, analysis_json),
        )
        return cur.lastrowid


def get_pending_trades() -> list:
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM pending_trades WHERE status='pending' ORDER BY created_at DESC"
        ).fetchall()


def decide_pending_trade(trade_id: int, decision: str) -> None:
    """decision: 'approved' | 'rejected' | 'expired'"""
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_trades SET status=?, decided_at=? WHERE id=?",
            (decision, now, trade_id),
        )


def expire_pending_trades() -> int:
    """Mark timed-out pending trades as expired. Returns count expired."""
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE pending_trades SET status='expired' WHERE status='pending' AND expires_at < ?",
            (now,),
        )
        return cur.rowcount


# ── Today's trade stats ───────────────────────────────────────────────────────

def get_todays_trades() -> list:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM trades WHERE entry_time LIKE ? ORDER BY entry_time DESC",
            (f"{today}%",),
        ).fetchall()


def get_consecutive_losses() -> int:
    """Return count of consecutive losing closed trades (most recent first)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT pnl FROM trades WHERE pnl IS NOT NULL ORDER BY exit_time DESC LIMIT 10"
        ).fetchall()
    streak = 0
    for r in rows:
        if r["pnl"] < 0:
            streak += 1
        else:
            break
    return streak
