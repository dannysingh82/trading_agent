"""
portfolio/portfolio.py
------------------------
Portfolio state management: cash balance, open positions, P&L tracking.

All state is persisted in SQLite; the portfolio survives restarts.
Cash is tracked via portfolio snapshots — the latest snapshot is the
source of truth for available cash.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

import config
from database import db

logger = logging.getLogger(__name__)


def get_portfolio_state() -> dict:
    """
    Return current portfolio state.

    Returns:
    {
      "cash": float,
      "positions_value": float,
      "total_value": float,
      "num_positions": int,
      "daily_pnl": float,
      "total_pnl": float,
      "total_pnl_pct": float,
      "positions": list[dict],   # each open position as a dict
    }
    """
    snapshot = db.get_latest_portfolio_snapshot()
    if snapshot:
        cash = snapshot["cash"]
    else:
        cash = config.STARTING_CASH

    positions = db.get_open_positions()
    pos_list = []
    positions_value = 0.0
    for p in positions:
        pv = (p["current_price"] or p["entry_price"]) * p["quantity"]
        positions_value += pv
        unrealised = (p["current_price"] or p["entry_price"]) - p["entry_price"]
        unrealised_pnl = unrealised * p["quantity"]
        pos_list.append({
            "id":            p["id"],
            "trade_id":      p["trade_id"],
            "ticker":        p["ticker"],
            "quantity":      p["quantity"],
            "entry_price":   p["entry_price"],
            "current_price": p["current_price"],
            "stop_loss":     p["stop_loss"],
            "take_profit":   p["take_profit"],
            "unrealised_pnl": unrealised_pnl,
            "opened_at":     p["opened_at"],
        })

    total_value  = cash + positions_value
    total_pnl    = total_value - config.STARTING_CASH
    total_pnl_pct = (total_pnl / config.STARTING_CASH) * 100 if config.STARTING_CASH else 0
    daily_pnl    = get_daily_pnl()

    return {
        "cash":            cash,
        "positions_value": positions_value,
        "total_value":     total_value,
        "num_positions":   len(pos_list),
        "daily_pnl":       daily_pnl,
        "total_pnl":       total_pnl,
        "total_pnl_pct":   total_pnl_pct,
        "positions":       pos_list,
    }


def get_portfolio_value() -> float:
    """Cash + current market value of all open positions."""
    state = get_portfolio_state()
    return state["total_value"]


def get_daily_pnl() -> float:
    """Sum of all realised P&L from trades closed today."""
    trades = db.get_todays_trades()
    return sum(t["pnl"] or 0.0 for t in trades if t["exit_price"] is not None)


def open_position(
    ticker: str,
    quantity: int,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confidence: float,
    alpaca_order_id: str = "",
    analysis_id: Optional[int] = None,
) -> int:
    """
    Record a new position. Deducts cost from cash and saves snapshot.

    Returns trade_id.
    """
    cost = entry_price * quantity
    state = get_portfolio_state()
    new_cash = state["cash"] - cost

    trade_id = db.insert_trade(
        ticker=ticker,
        direction="buy",
        quantity=quantity,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        confidence=confidence,
        alpaca_order_id=alpaca_order_id,
        analysis_id=analysis_id,
    )
    db.insert_position(
        trade_id=trade_id,
        ticker=ticker,
        quantity=quantity,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )

    positions = db.get_open_positions()
    positions_value = sum(
        (p["current_price"] or p["entry_price"]) * p["quantity"] for p in positions
    )
    db.insert_portfolio_snapshot(
        cash=new_cash,
        positions_value=positions_value,
        num_positions=len(positions),
        daily_pnl=get_daily_pnl(),
        total_pnl=new_cash + positions_value - config.STARTING_CASH,
        starting_cash=config.STARTING_CASH,
    )

    logger.info("Opened position: %s × %d @ $%.2f (trade_id=%d)", ticker, quantity, entry_price, trade_id)
    return trade_id


def close_position(trade_id: int, exit_price: float, exit_reason: str) -> float:
    """
    Close an open position. Returns realised P&L.
    Updates cash (adds proceeds) and removes position row.
    """
    positions = db.get_open_positions()
    pos = next((p for p in positions if p["trade_id"] == trade_id), None)
    if not pos:
        logger.warning("close_position: trade_id %d not found in open positions", trade_id)
        return 0.0

    proceeds = exit_price * pos["quantity"]
    pnl      = (exit_price - pos["entry_price"]) * pos["quantity"]

    db.close_trade(trade_id=trade_id, exit_price=exit_price, exit_reason=exit_reason)
    db.remove_position(trade_id=trade_id)

    # Recalculate cash
    state = get_portfolio_state()
    new_cash = state["cash"] + proceeds
    remaining = db.get_open_positions()
    positions_value = sum(
        (p["current_price"] or p["entry_price"]) * p["quantity"] for p in remaining
    )

    db.insert_portfolio_snapshot(
        cash=new_cash,
        positions_value=positions_value,
        num_positions=len(remaining),
        daily_pnl=get_daily_pnl() + pnl,
        total_pnl=new_cash + positions_value - config.STARTING_CASH,
        starting_cash=config.STARTING_CASH,
    )

    logger.info(
        "Closed position: trade_id=%d @ $%.2f | P&L $%.2f (%s)",
        trade_id, exit_price, pnl, exit_reason,
    )
    return pnl


def refresh_position_prices(price_map: dict) -> None:
    """
    Update current_price for all open positions using a {ticker: price} map.
    Called by the position monitor after fetching live prices.
    """
    for ticker, price in price_map.items():
        db.update_position_price(ticker.upper(), price)


def take_snapshot() -> None:
    """Save a portfolio snapshot at the current moment (no trade event)."""
    state = get_portfolio_state()
    db.insert_portfolio_snapshot(
        cash=state["cash"],
        positions_value=state["positions_value"],
        num_positions=state["num_positions"],
        daily_pnl=state["daily_pnl"],
        total_pnl=state["total_pnl"],
        starting_cash=config.STARTING_CASH,
    )


def format_portfolio_summary(state: Optional[dict] = None) -> str:
    """One-line portfolio summary for notifications."""
    if state is None:
        state = get_portfolio_state()
    sign = "+" if state["total_pnl"] >= 0 else ""
    return (
        f"Portfolio: ${state['total_value']:,.2f} | "
        f"Cash: ${state['cash']:,.2f} | "
        f"{state['num_positions']} position(s) | "
        f"Total P&L: {sign}${state['total_pnl']:,.2f} ({sign}{state['total_pnl_pct']:.1f}%)"
    )
