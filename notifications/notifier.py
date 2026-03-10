"""
notifications/notifier.py
---------------------------
Sends notifications via Email (SMTP) or Telegram.
NOTIFICATION_METHOD in config selects which to use.

All public functions are safe to call even if keys aren't configured
— they log a warning and return without crashing.
"""

import logging
import smtplib
import textwrap
from datetime import datetime, timezone
from email.mime.text import MIMEText
from typing import Optional

import config

logger = logging.getLogger(__name__)


# ── Transport ─────────────────────────────────────────────────────────────────

def _send(message: str, subject: str = "Trading Agent") -> bool:
    """Route to the configured notification method. Returns True on success."""
    method = config.NOTIFICATION_METHOD.lower()
    if method == "telegram":
        return _send_telegram(message)
    elif method == "email":
        return _send_email(subject, message)
    else:
        logger.warning("Unknown NOTIFICATION_METHOD '%s' — logging only", method)
        logger.info("[NOTIFICATION] %s\n%s", subject, message)
        return True


def _send_telegram(text: str) -> bool:
    """Send a Telegram message via the Bot API."""
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        logger.warning("Telegram not configured — skipping notification")
        return False
    try:
        import requests
        url  = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
        resp = requests.post(url, json={
            "chat_id":    config.TELEGRAM_CHAT_ID,
            "text":       text,
            "parse_mode": "HTML",
        }, timeout=10)
        resp.raise_for_status()
        return True
    except Exception as e:
        logger.error("Telegram send failed: %s", e)
        return False


def _send_email(subject: str, body: str) -> bool:
    """Send an email via Gmail SMTP (TLS)."""
    if not config.EMAIL_SENDER or not config.EMAIL_PASSWORD or not config.EMAIL_RECIPIENT:
        logger.warning("Email not configured — skipping notification")
        return False
    try:
        msg            = MIMEText(body, "plain")
        msg["Subject"] = subject
        msg["From"]    = config.EMAIL_SENDER
        msg["To"]      = config.EMAIL_RECIPIENT

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(config.EMAIL_SENDER, config.EMAIL_PASSWORD)
            smtp.send_message(msg)
        return True
    except Exception as e:
        logger.error("Email send failed: %s", e)
        return False


# ── Public notification functions ─────────────────────────────────────────────

def send_morning_report(candidates: list, portfolio_state: dict) -> None:
    """
    Morning scan results with Top 5 candidates and portfolio status.

    candidates: list of dicts from run_social_scan() or analyse_ticker()
    """
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        f"📊 <b>Morning Scan — {today}</b>",
        "",
        f"Top {len(candidates)} Candidates:",
    ]
    for i, c in enumerate(candidates, 1):
        ticker = c.get("ticker", "?")
        score  = c.get("confidence_score") or c.get("combined_score", 0)
        signal = c.get("trade_signal", "")
        reason = c.get("reason") or c.get("plain_english_summary", "")[:120]
        lines.append(
            f"  {i}. ${ticker}  confidence={score:.0f}  signal={signal.upper() or 'TBD'}"
        )
        if reason:
            lines.append(f"     {reason}")

    lines += [
        "",
        f"💼 Portfolio: ${portfolio_state.get('total_value', 0):,.2f} | "
        f"Cash: ${portfolio_state.get('cash', 0):,.2f} | "
        f"{portfolio_state.get('num_positions', 0)} position(s) open",
    ]

    body = "\n".join(lines)
    _send(body, subject=f"[Trading Agent] Morning Scan {today}")
    logger.info("Morning report sent (%d candidates)", len(candidates))


def send_trade_alert(trade: dict, portfolio_state: dict) -> None:
    """
    Alert after a trade is executed.

    trade keys: ticker, quantity, entry_price, stop_loss, take_profit,
                confidence, reasoning, trade_id
    """
    ticker  = trade.get("ticker", "?")
    qty     = trade.get("quantity", 0)
    price   = trade.get("entry_price", 0)
    stop    = trade.get("stop_loss", 0)
    target  = trade.get("take_profit", 0)
    conf    = trade.get("confidence", 0)
    reason  = trade.get("reasoning", "")

    rr = ((target - price) / (price - stop)) if (price - stop) > 0 else 0

    body = textwrap.dedent(f"""
        🟢 TRADE EXECUTED: Bought {qty} shares ${ticker} @ ${price:.2f}

        📍 Stop-loss:  ${stop:.2f}
        🎯 Target:     ${target:.2f}
        ⚖️  R:R ratio:  {rr:.1f}:1
        💡 Confidence: {conf:.0f}/100

        Reason: {reason}

        💼 {_portfolio_line(portfolio_state)}
    """).strip()

    _send(body, subject=f"[Trading Agent] TRADE: {ticker} @ ${price:.2f}")
    logger.info("Trade alert sent for %s", ticker)


def send_approval_request(trade: dict) -> None:
    """
    Notify that a trade is awaiting manual approval on the dashboard.
    Does NOT block — approval happens asynchronously via dashboard UI.

    trade keys: ticker, quantity, entry_price, stop_loss, take_profit,
                confidence, pending_id, reasoning
    """
    ticker    = trade.get("ticker", "?")
    qty       = trade.get("quantity", 0)
    price     = trade.get("entry_price", 0)
    stop      = trade.get("stop_loss", 0)
    target    = trade.get("take_profit", 0)
    conf      = trade.get("confidence", 0)
    reason    = trade.get("reasoning", "")
    pid       = trade.get("pending_id", "?")
    timeout_m = config.APPROVAL_TIMEOUT_SECONDS // 60

    body = textwrap.dedent(f"""
        ⏳ APPROVAL NEEDED: Buy {qty} shares ${ticker} @ ~${price:.2f}

        📍 Stop-loss:  ${stop:.2f}
        🎯 Target:     ${target:.2f}
        💡 Confidence: {conf:.0f}/100

        Reason: {reason}

        👉 Approve or reject at: http://localhost:5000/approvals
        (Pending trade #{pid} — expires in {timeout_m} minutes)
    """).strip()

    _send(body, subject=f"[Trading Agent] APPROVAL NEEDED: ${ticker}")
    logger.info("Approval request sent for %s (pending_id=%s)", ticker, pid)


def send_close_alert(trade: dict, pnl: float, portfolio_state: dict) -> None:
    """Alert when a position is closed."""
    ticker  = trade.get("ticker", "?")
    qty     = trade.get("quantity", 0)
    entry   = trade.get("entry_price", 0)
    exit_p  = trade.get("exit_price", 0)
    reason  = trade.get("exit_reason", "")
    emoji   = "🟢" if pnl >= 0 else "🔴"
    sign    = "+" if pnl >= 0 else ""

    body = textwrap.dedent(f"""
        {emoji} POSITION CLOSED: ${ticker}

        Entry:  ${entry:.2f}
        Exit:   ${exit_p:.2f}
        Qty:    {qty}
        Reason: {reason}
        P&L:    {sign}${pnl:,.2f}

        💼 {_portfolio_line(portfolio_state)}
    """).strip()

    _send(body, subject=f"[Trading Agent] CLOSED: ${ticker} {sign}${pnl:,.2f}")


def send_daily_close(summary: dict) -> None:
    """
    End-of-day performance summary.

    summary keys: date, trades_executed, trades_skipped, daily_pnl,
                  portfolio_state, open_positions
    """
    date     = summary.get("date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    executed = summary.get("trades_executed", 0)
    skipped  = summary.get("trades_skipped", 0)
    pnl      = summary.get("daily_pnl", 0)
    state    = summary.get("portfolio_state", {})
    pnl_sign = "+" if pnl >= 0 else ""

    lines = [
        f"📈 Daily Summary — {date}",
        "",
        f"Trades executed: {executed}  |  Skipped: {skipped}",
        f"P&L today:       {pnl_sign}${pnl:,.2f}",
        "",
        f"💼 {_portfolio_line(state)}",
    ]

    open_pos = summary.get("open_positions", [])
    if open_pos:
        lines.append("\nOpen positions:")
        for p in open_pos:
            upnl = p.get("unrealised_pnl", 0)
            sign = "+" if upnl >= 0 else ""
            lines.append(
                f"  ${p['ticker']}: {p['quantity']} @ ${p['entry_price']:.2f} | "
                f"Unrealised {sign}${upnl:,.2f}"
            )

    body = "\n".join(lines)
    _send(body, subject=f"[Trading Agent] Daily Close {date}")
    logger.info("Daily close report sent")


def send_circuit_breaker_alert(reason: str) -> None:
    """Alert that a circuit breaker has fired and trading is halted."""
    body = f"🚨 CIRCUIT BREAKER TRIGGERED\n\n{reason}\n\nTrading is now halted. Review at http://localhost:5000"
    _send(body, subject="[Trading Agent] 🚨 CIRCUIT BREAKER — Trading Halted")
    logger.warning("Circuit breaker alert sent: %s", reason)


def send_alert(message: str, subject: str = "Trading Agent Alert") -> None:
    """Generic alert — use for any one-off notifications."""
    _send(message, subject=f"[Trading Agent] {subject}")


# ── Helper ─────────────────────────────────────────────────────────────────────

def _portfolio_line(state: dict) -> str:
    total   = state.get("total_value", 0)
    cash    = state.get("cash", 0)
    n_pos   = state.get("num_positions", 0)
    tpnl    = state.get("total_pnl", 0)
    tpnlpct = state.get("total_pnl_pct", 0)
    sign    = "+" if tpnl >= 0 else ""
    return (
        f"Portfolio: ${total:,.2f} | Cash: ${cash:,.2f} | "
        f"{n_pos} position(s) | Total P&L: {sign}${tpnl:,.2f} ({sign}{tpnlpct:.1f}%)"
    )
