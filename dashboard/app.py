"""
dashboard/app.py
-----------------
Flask web dashboard for the AI Trading Agent.

Pages:
    /             — Portfolio overview (cash, P&L, open positions)
    /trades       — Full trade history with P&L per trade
    /signals      — Raw signal log from all sources
    /settings     — API key configuration (reads/writes .env)

API endpoints:
    POST /api/settings/save          — Save all API keys to .env
    POST /api/settings/test/<service> — Test a single API connection
    GET  /api/portfolio              — JSON portfolio snapshot
    POST /api/halt                   — Create HALT.txt (emergency stop)
    DELETE /api/halt                 — Remove HALT.txt (resume trading)

Run with:
    python dashboard/app.py          (standalone, dev mode)
or via main.py which starts it in a background thread.
"""

import os
import sys
import json
import logging
from pathlib import Path
from datetime import datetime, timezone

# Allow imports from project root
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from flask import Flask, render_template, request, jsonify, redirect, url_for

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.urandom(24)

logger = logging.getLogger(__name__)

ENV_PATH = ROOT / ".env"

# ── Env file helpers ──────────────────────────────────────────────────────────

def read_env() -> dict:
    """Parse .env into a dict, preserving all existing keys."""
    env = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    return env


def write_env(env: dict) -> None:
    """Write the env dict back to .env, preserving comment structure."""
    template = (ROOT / ".env.example").read_text() if (ROOT / ".env.example").exists() else ""
    if not template:
        # Simple write without template
        lines = [f"{k}={v}" for k, v in env.items()]
        ENV_PATH.write_text("\n".join(lines) + "\n")
        return

    # Merge into the template structure (keeps comments and ordering)
    result_lines = []
    for line in template.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=")[0].strip()
            value = env.get(key, "")
            result_lines.append(f"{key}={value}")
        else:
            result_lines.append(line)
    ENV_PATH.write_text("\n".join(result_lines) + "\n")


# ── Key definitions for the settings page ────────────────────────────────────

KEY_GROUPS = [
    {
        "name": "Core (Required for trading)",
        "icon": "🔑",
        "fields": [
            {
                "key": "ALPACA_API_KEY",
                "label": "Alpaca API Key",
                "help": "Free at alpaca.markets → Paper Trading → API Keys",
                "link": "https://alpaca.markets",
                "required": True,
            },
            {
                "key": "ALPACA_SECRET_KEY",
                "label": "Alpaca Secret Key",
                "help": "Shown once when you create the key — save it",
                "link": "https://alpaca.markets",
                "required": True,
            },
            {
                "key": "ALPACA_BASE_URL",
                "label": "Alpaca Base URL",
                "help": "Keep the default for paper trading",
                "placeholder": "https://paper-api.alpaca.markets",
                "required": True,
                "is_url": True,
            },
            {
                "key": "ANTHROPIC_API_KEY",
                "label": "Anthropic API Key",
                "help": "Free credits at console.anthropic.com → API Keys",
                "link": "https://console.anthropic.com",
                "required": True,
            },
        ],
    },
    {
        "name": "Social Scanning (Optional — improves signal quality)",
        "icon": "📡",
        "fields": [
            {
                "key": "REDDIT_CLIENT_ID",
                "label": "Reddit Client ID",
                "help": "reddit.com/prefs/apps → Create app (Script type)",
                "link": "https://www.reddit.com/prefs/apps",
            },
            {
                "key": "REDDIT_CLIENT_SECRET",
                "label": "Reddit Client Secret",
                "help": "Shown after creating the Reddit app",
            },
            {
                "key": "NEWS_API_KEY",
                "label": "NewsAPI Key",
                "help": "Free at newsapi.org (100 req/day)",
                "link": "https://newsapi.org",
            },
            {
                "key": "FMP_API_KEY",
                "label": "Financial Modeling Prep Key",
                "help": "Free at financialmodelingprep.com (250 req/day) — for fundamentals",
                "link": "https://financialmodelingprep.com",
            },
            {
                "key": "ALPHA_VANTAGE_API_KEY",
                "label": "Alpha Vantage Key",
                "help": "Free at alphavantage.co — backup price data (yfinance works without this)",
                "link": "https://www.alphavantage.co/support/#api-key",
            },
            {
                "key": "TWITTER_BEARER_TOKEN",
                "label": "Twitter/X Bearer Token",
                "help": "developer.twitter.com — optional, $100/mo paid tier required",
                "link": "https://developer.twitter.com",
            },
        ],
    },
    {
        "name": "Discord Signal Monitoring (Optional)",
        "icon": "💬",
        "fields": [
            {
                "key": "DISCORD_BOT_TOKEN",
                "label": "Discord Bot Token",
                "help": "discord.com/developers → New App → Bot → Reset Token",
                "link": "https://discord.com/developers/applications",
            },
            {
                "key": "DISCORD_CHANNEL_IDS",
                "label": "Discord Channel IDs",
                "help": "Comma-separated channel IDs to monitor (right-click channel → Copy ID)",
                "placeholder": "1234567890,9876543210",
                "is_text": True,
            },
        ],
    },
    {
        "name": "Notifications (Optional — pick one)",
        "icon": "🔔",
        "fields": [
            {
                "key": "NOTIFICATION_METHOD",
                "label": "Method",
                "help": "Choose: email or telegram",
                "placeholder": "email",
                "is_select": True,
                "options": ["email", "telegram"],
            },
            {
                "key": "EMAIL_SENDER",
                "label": "Email Sender (Gmail recommended)",
                "help": "The Gmail address to send alerts from",
                "placeholder": "yourbot@gmail.com",
                "is_text": True,
            },
            {
                "key": "EMAIL_PASSWORD",
                "label": "Email App Password",
                "help": "Gmail → Security → 2FA → App Passwords (NOT your real password)",
            },
            {
                "key": "EMAIL_RECIPIENT",
                "label": "Email Recipient",
                "help": "Where to send alerts (can be same as sender)",
                "placeholder": "you@gmail.com",
                "is_text": True,
            },
            {
                "key": "TELEGRAM_BOT_TOKEN",
                "label": "Telegram Bot Token",
                "help": "Search @BotFather → /newbot → copy token",
            },
            {
                "key": "TELEGRAM_CHAT_ID",
                "label": "Telegram Chat ID",
                "help": "Message your bot, then visit api.telegram.org/bot<TOKEN>/getUpdates",
                "is_text": True,
            },
        ],
    },
]


# ── Page routes ───────────────────────────────────────────────────────────────

@app.route("/")
def overview():
    from database.db import get_latest_portfolio_snapshot, get_open_positions
    snapshot = get_latest_portfolio_snapshot()
    positions = get_open_positions()
    halt_active = (ROOT / "HALT.txt").exists()
    return render_template(
        "index.html",
        snapshot=snapshot,
        positions=positions,
        halt_active=halt_active,
        page="overview",
    )


@app.route("/trades")
def trades():
    from database.db import get_connection
    with get_connection() as conn:
        trade_rows = conn.execute(
            "SELECT * FROM trades ORDER BY entry_time DESC LIMIT 200"
        ).fetchall()
    return render_template("trades.html", trades=trade_rows, page="trades")


@app.route("/signals")
def signals():
    from database.db import get_connection
    with get_connection() as conn:
        signal_rows = conn.execute(
            "SELECT * FROM signals ORDER BY detected_at DESC LIMIT 200"
        ).fetchall()
    return render_template("signals.html", signals=signal_rows, page="signals")


@app.route("/approvals")
def approvals():
    from database.db import get_pending_trades, expire_pending_trades
    expire_pending_trades()
    pending = get_pending_trades()
    halt_active = (ROOT / "HALT.txt").exists()
    return render_template(
        "approvals.html",
        pending=pending,
        halt_active=halt_active,
        page="approvals",
    )


@app.route("/api/trade/approve/<int:trade_id>", methods=["POST"])
def approve_trade(trade_id: int):
    """Approve a pending trade and submit it to Alpaca."""
    try:
        from execution.alpaca_trader import execute_approved_trade
        result = execute_approved_trade(trade_id)
        if result["status"] == "filled":
            from database.db import get_pending_trades, get_connection
            from portfolio.portfolio import open_position
            # Find the pending trade details
            with get_connection() as conn:
                pt = conn.execute("SELECT * FROM pending_trades WHERE id=?", (trade_id,)).fetchone()
            if pt:
                open_position(
                    ticker=pt["ticker"],
                    quantity=pt["quantity"],
                    entry_price=result["filled_price"],
                    stop_loss=pt["stop_loss"],
                    take_profit=pt["take_profit"],
                    confidence=pt["confidence"],
                    alpaca_order_id=result.get("order_id", ""),
                )
            return jsonify({"ok": True, "message": f"Order filled @ ${result['filled_price']:.2f}"})
        else:
            return jsonify({"ok": False, "message": result.get("reason", "Order failed")})
    except Exception as exc:
        logger.exception("approve_trade failed")
        return jsonify({"ok": False, "message": str(exc)}), 500


@app.route("/api/trade/reject/<int:trade_id>", methods=["POST"])
def reject_trade(trade_id: int):
    """Reject a pending trade."""
    try:
        from database.db import decide_pending_trade
        decide_pending_trade(trade_id, "rejected")
        return jsonify({"ok": True, "message": "Trade rejected"})
    except Exception as exc:
        return jsonify({"ok": False, "message": str(exc)}), 500


@app.route("/settings")
def settings():
    env = read_env()
    halt_active = (ROOT / "HALT.txt").exists()
    # Determine which keys are configured
    configured = {g["name"]: all(
        env.get(k["key"], "") for k in g["fields"] if k.get("required")
    ) for g in KEY_GROUPS}
    return render_template(
        "settings.html",
        key_groups=KEY_GROUPS,
        env=env,
        configured=configured,
        halt_active=halt_active,
        page="settings",
    )


# ── API routes ────────────────────────────────────────────────────────────────

@app.route("/api/settings/save", methods=["POST"])
def save_settings():
    try:
        data = request.get_json() or {}
        env = read_env()
        for k, v in data.items():
            env[k] = v.strip()
        write_env(env)
        # Reload config module so the running agent picks up new keys
        import config
        config.reload()
        return jsonify({"ok": True, "message": "Settings saved. Restart the agent for all changes to take effect."})
    except Exception as exc:
        logger.exception("Failed to save settings")
        return jsonify({"ok": False, "message": str(exc)}), 500


@app.route("/api/settings/test/<service>", methods=["POST"])
def test_connection(service: str):
    """Test a specific API connection and return ok/error."""
    import config
    config.reload()

    try:
        if service == "alpaca":
            if not config.ALPACA_API_KEY or not config.ALPACA_SECRET_KEY:
                return jsonify({"ok": False, "message": "Alpaca keys not set"})
            import alpaca_trade_api as tradeapi
            api = tradeapi.REST(
                config.ALPACA_API_KEY,
                config.ALPACA_SECRET_KEY,
                config.ALPACA_BASE_URL,
            )
            account = api.get_account()
            return jsonify({"ok": True, "message": f"Connected — paper balance: ${float(account.cash):,.2f}"})

        elif service == "anthropic":
            if not config.ANTHROPIC_API_KEY:
                return jsonify({"ok": False, "message": "Anthropic key not set"})
            import anthropic
            client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
            msg = client.messages.create(
                model=config.CLAUDE_MODEL,
                max_tokens=10,
                messages=[{"role": "user", "content": "ping"}],
            )
            return jsonify({"ok": True, "message": f"Claude reachable — model: {config.CLAUDE_MODEL}"})

        elif service == "reddit":
            if not config.REDDIT_CLIENT_ID or not config.REDDIT_CLIENT_SECRET:
                return jsonify({"ok": False, "message": "Reddit credentials not set"})
            import praw
            reddit = praw.Reddit(
                client_id=config.REDDIT_CLIENT_ID,
                client_secret=config.REDDIT_CLIENT_SECRET,
                user_agent=config.REDDIT_USER_AGENT,
            )
            # Just try to fetch one hot post from a subreddit
            _ = next(reddit.subreddit("stocks").hot(limit=1))
            return jsonify({"ok": True, "message": "Reddit API connected"})

        elif service == "news":
            if not config.NEWS_API_KEY:
                return jsonify({"ok": False, "message": "NewsAPI key not set"})
            from newsapi import NewsApiClient
            client = NewsApiClient(api_key=config.NEWS_API_KEY)
            resp = client.get_top_headlines(category="business", page_size=1)
            count = resp.get("totalResults", 0)
            return jsonify({"ok": True, "message": f"NewsAPI connected — {count} articles available"})

        elif service == "fmp":
            if not config.FMP_API_KEY:
                return jsonify({"ok": False, "message": "FMP key not set"})
            import requests as req
            r = req.get(f"{config.FMP_BASE_URL}/profile/AAPL?apikey={config.FMP_API_KEY}", timeout=10)
            r.raise_for_status()
            data = r.json()
            if data:
                return jsonify({"ok": True, "message": "FMP API connected"})
            return jsonify({"ok": False, "message": "FMP returned no data — key may be invalid"})

        elif service == "telegram":
            if not config.TELEGRAM_BOT_TOKEN:
                return jsonify({"ok": False, "message": "Telegram token not set"})
            import requests as req
            r = req.get(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getMe", timeout=10)
            r.raise_for_status()
            data = r.json()
            if data.get("ok"):
                name = data["result"]["first_name"]
                return jsonify({"ok": True, "message": f"Telegram bot connected: @{name}"})
            return jsonify({"ok": False, "message": "Telegram returned an error"})

        else:
            return jsonify({"ok": False, "message": f"Unknown service: {service}"}), 400

    except Exception as exc:
        return jsonify({"ok": False, "message": str(exc)})


@app.route("/api/portfolio")
def portfolio_json():
    from database.db import get_latest_portfolio_snapshot, get_open_positions
    snapshot = get_latest_portfolio_snapshot()
    positions = get_open_positions()
    return jsonify({
        "snapshot": dict(snapshot) if snapshot else None,
        "positions": [dict(p) for p in positions],
        "halt_active": (ROOT / "HALT.txt").exists(),
    })


@app.route("/api/halt", methods=["POST"])
def create_halt():
    halt_path = ROOT / "HALT.txt"
    halt_path.write_text("Halt triggered from web dashboard\n")
    return jsonify({"ok": True, "message": "HALT.txt created — trading stopped"})


@app.route("/api/halt", methods=["DELETE"])
def remove_halt():
    halt_path = ROOT / "HALT.txt"
    if halt_path.exists():
        halt_path.unlink()
    return jsonify({"ok": True, "message": "HALT.txt removed — trading can resume"})


# ── Run standalone ────────────────────────────────────────────────────────────

def run_dashboard(host: str = "127.0.0.1", port: int = 5000, debug: bool = False):
    """Start the Flask dashboard. Call from main.py in a background thread."""
    from database.db import init_db
    init_db()
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    run_dashboard(debug=True)
