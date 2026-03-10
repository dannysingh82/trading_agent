"""
execution/alpaca_trader.py
----------------------------
Order placement and position monitoring via Alpaca paper trading API.

Always uses the paper trading endpoint (ALPACA_BASE_URL from config).

APPROVAL MODE:
    When config.APPROVAL_MODE is True, place_buy_order() saves the trade
    to pending_trades DB table and sends a notification to review it on
    the dashboard (localhost:5000/approvals). The order is NOT submitted
    to Alpaca until approved. The scheduler polls for approvals.
"""

import logging
import os
import time
from datetime import datetime, timezone
from typing import Optional

import config
from database import db

logger = logging.getLogger(__name__)

# Alpaca client is lazily initialised so missing keys don't crash imports
_api = None


def _get_api():
    global _api
    if _api is None:
        if not config.ALPACA_API_KEY or not config.ALPACA_SECRET_KEY:
            raise RuntimeError("Alpaca API keys not configured. Set them in the dashboard Settings.")
        import alpaca_trade_api as tradeapi
        _api = tradeapi.REST(
            key_id=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
            base_url=config.ALPACA_BASE_URL,
        )
    return _api


def is_market_open() -> bool:
    """Return True during regular NYSE market hours (09:30–16:00 ET)."""
    try:
        clock = _get_api().get_clock()
        return clock.is_open
    except Exception as e:
        logger.error("Could not check market clock: %s", e)
        # Fallback: check time manually
        from zoneinfo import ZoneInfo
        now_et = datetime.now(ZoneInfo("America/New_York"))
        weekday = now_et.weekday()  # 0=Mon, 6=Sun
        if weekday >= 5:
            return False
        t = now_et.time()
        from datetime import time as dtime
        return dtime(9, 30) <= t < dtime(16, 0)


def get_position(ticker: str) -> Optional[dict]:
    """
    Return current Alpaca position for ticker, or None if not held.

    Returns dict with qty, avg_entry_price, current_price, unrealized_pl
    """
    try:
        api = _get_api()
        pos = api.get_position(ticker.upper())
        return {
            "ticker":        pos.symbol,
            "quantity":      int(pos.qty),
            "entry_price":   float(pos.avg_entry_price),
            "current_price": float(pos.current_price),
            "market_value":  float(pos.market_value),
            "unrealized_pl": float(pos.unrealized_pl),
        }
    except Exception:
        return None


def get_all_positions() -> list:
    """Return all open Alpaca positions."""
    try:
        api   = _get_api()
        plist = api.list_positions()
        return [
            {
                "ticker":        p.symbol,
                "quantity":      int(p.qty),
                "entry_price":   float(p.avg_entry_price),
                "current_price": float(p.current_price),
                "market_value":  float(p.market_value),
                "unrealized_pl": float(p.unrealized_pl),
            }
            for p in plist
        ]
    except Exception as e:
        logger.error("Could not list Alpaca positions: %s", e)
        return []


def get_account() -> Optional[dict]:
    """Return Alpaca account info (cash, portfolio value, etc.)."""
    try:
        api = _get_api()
        acc = api.get_account()
        return {
            "cash":            float(acc.cash),
            "portfolio_value": float(acc.portfolio_value),
            "buying_power":    float(acc.buying_power),
            "equity":          float(acc.equity),
        }
    except Exception as e:
        logger.error("Could not get Alpaca account: %s", e)
        return None


def place_buy_order(
    ticker: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confidence: float = 0.0,
    reasoning: str = "",
    analysis_id: Optional[int] = None,
    analysis_json: str = "",
) -> dict:
    """
    Submit a bracket buy order to Alpaca.

    If APPROVAL_MODE is True, saves to pending_trades table instead
    and returns {"status": "pending_approval", "pending_id": int}.

    Returns:
    {
      "status":        "filled" | "pending_approval" | "error",
      "order_id":      str,
      "filled_price":  float,
      "pending_id":    int,   # only if pending_approval
    }
    """
    if os.path.exists(config.HALT_FILE):
        logger.warning("HALT.txt active — order cancelled for %s", ticker)
        return {"status": "error", "reason": "HALT.txt active"}

    if quantity <= 0:
        return {"status": "error", "reason": "quantity must be > 0"}

    # Approval mode: save to DB, notify via dashboard
    if config.APPROVAL_MODE:
        pending_id = db.insert_pending_trade(
            ticker=ticker,
            quantity=quantity,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            confidence=confidence,
            reasoning=reasoning,
            analysis_json=analysis_json,
            timeout_seconds=config.APPROVAL_TIMEOUT_SECONDS,
        )
        logger.info(
            "APPROVAL MODE: Pending trade #%d saved for %s — review at localhost:5000/approvals",
            pending_id, ticker,
        )
        return {"status": "pending_approval", "pending_id": pending_id}

    # Live / paper order submission
    return _submit_bracket_order(ticker, quantity, entry_price, stop_loss, take_profit)


def _submit_bracket_order(
    ticker: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
) -> dict:
    """Submit a bracket order (market entry + stop-loss + take-profit legs)."""
    try:
        api = _get_api()
        order = api.submit_order(
            symbol=ticker.upper(),
            qty=quantity,
            side="buy",
            type="market",
            time_in_force="day",
            order_class="bracket",
            stop_loss={"stop_price": round(stop_loss, 2)},
            take_profit={"limit_price": round(take_profit, 2)},
        )

        # Poll briefly for fill
        filled_price = entry_price
        for _ in range(5):
            time.sleep(1)
            o = api.get_order(order.id)
            if o.status == "filled":
                filled_price = float(o.filled_avg_price or entry_price)
                break

        logger.info(
            "Order filled: %s × %d @ $%.2f (order_id=%s)",
            ticker, quantity, filled_price, order.id,
        )
        return {
            "status":       "filled",
            "order_id":     order.id,
            "filled_price": filled_price,
        }
    except Exception as e:
        logger.error("Order submission failed for %s: %s", ticker, e)
        return {"status": "error", "reason": str(e)}


def execute_approved_trade(pending_id: int) -> dict:
    """
    Called after a pending trade is approved via the dashboard.
    Submits the bracket order to Alpaca and marks pending trade as executed.
    """
    pending_trades = db.get_pending_trades()
    trade = next((t for t in pending_trades if t["id"] == pending_id), None)
    if not trade:
        return {"status": "error", "reason": f"Pending trade {pending_id} not found"}

    result = _submit_bracket_order(
        ticker=trade["ticker"],
        quantity=trade["quantity"],
        entry_price=trade["entry_price"],
        stop_loss=trade["stop_loss"],
        take_profit=trade["take_profit"],
    )
    if result["status"] == "filled":
        db.decide_pending_trade(pending_id, "approved")
    return result


def close_position(ticker: str, quantity: int, reason: str = "manual") -> dict:
    """
    Submit a market sell order to close a position.

    Returns {"status": str, "order_id": str, "filled_price": float}
    """
    try:
        api   = _get_api()
        order = api.submit_order(
            symbol=ticker.upper(),
            qty=quantity,
            side="sell",
            type="market",
            time_in_force="day",
        )

        filled_price = 0.0
        for _ in range(5):
            time.sleep(1)
            o = api.get_order(order.id)
            if o.status == "filled":
                filled_price = float(o.filled_avg_price or 0)
                break

        logger.info("Closed position: %s × %d @ $%.2f (%s)", ticker, quantity, filled_price, reason)
        return {"status": "filled", "order_id": order.id, "filled_price": filled_price}
    except Exception as e:
        logger.error("Close order failed for %s: %s", ticker, e)
        return {"status": "error", "reason": str(e)}


def close_all_positions(reason: str = "eod") -> list:
    """Close every open Alpaca position (used for EOD or emergency)."""
    results = []
    positions = get_all_positions()
    for pos in positions:
        r = close_position(pos["ticker"], pos["quantity"], reason)
        results.append({"ticker": pos["ticker"], **r})
    return results


def get_latest_price(ticker: str) -> Optional[float]:
    """Fetch the latest trade price for a ticker from Alpaca."""
    try:
        api   = _get_api()
        trade = api.get_latest_trade(ticker.upper())
        return float(trade.price)
    except Exception as e:
        logger.debug("Could not get price for %s from Alpaca: %s", ticker, e)
        return None
