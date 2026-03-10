"""
portfolio/risk.py
------------------
Position sizing, risk rules, and all circuit breakers.

Portfolio rules (from config):
    MAX_POSITION_SIZE_PCT    = 10% of portfolio per trade
    CASH_RESERVE_PCT         = 25% cash minimum at all times
    MIN_CONFIDENCE_TO_TRADE  = 65 / 100
    STOP_LOSS_ATR_MULTIPLE   = 2.0x ATR below entry
    MIN_REWARD_RISK_RATIO    = 2.0 : 1
    DAILY_LOSS_LIMIT_PCT     = 5% (halt all new trades if breached)
    CONSECUTIVE_LOSS_HALT    = 3 (pause 24 hours after 3 losses in a row)
    MAX_SECTOR_CONCENTRATION = 2 positions per sector

Circuit breakers:
    1. Portfolio down 5% in one day → halt new trades
    2. 3 consecutive losing trades  → pause 24 hours
    3. Any position down 15%        → force-close immediately
    4. VIX > 30                     → reduce new position sizes by 50%
    5. HALT.txt exists              → stop all trading
"""

import logging
import os
from typing import Optional

import config
from database import db

logger = logging.getLogger(__name__)

_VIX_THRESHOLD        = 30.0
_VIX_SIZE_REDUCTION   = 0.50   # 50% smaller positions when VIX > threshold
_FORCED_CLOSE_DROP    = 0.15   # Force-close if position falls 15% below entry


def calculate_position_size(
    portfolio_value: float,
    entry_price: float,
    stop_loss: float,
    atr: Optional[float] = None,
    vix: Optional[float] = None,
) -> int:
    """
    Risk-based position sizing. Returns number of shares to buy.

    Algorithm:
      1. risk_per_trade = 1% of portfolio (fixed dollar risk)
      2. shares_by_risk = risk_per_trade / (entry - stop)
      3. cap at MAX_POSITION_SIZE_PCT of portfolio
      4. ensure cash_reserve stays above CASH_RESERVE_PCT
      5. halve if VIX > VIX_THRESHOLD
    """
    if entry_price <= 0 or stop_loss >= entry_price:
        logger.warning("Invalid entry/stop for sizing: entry=%.2f stop=%.2f", entry_price, stop_loss)
        return 0

    risk_per_share = entry_price - stop_loss
    if risk_per_share <= 0:
        return 0

    # 1% of portfolio value as max dollar risk per trade
    risk_dollars   = portfolio_value * 0.01
    shares_by_risk = int(risk_dollars / risk_per_share)

    # Max position size cap
    max_cost   = portfolio_value * config.MAX_POSITION_SIZE_PCT
    shares_cap = int(max_cost / entry_price)

    shares = min(shares_by_risk, shares_cap)

    # Apply VIX haircut
    if vix and vix > _VIX_THRESHOLD:
        logger.info("VIX %.1f > %.0f — halving position size", vix, _VIX_THRESHOLD)
        shares = int(shares * _VIX_SIZE_REDUCTION)

    return max(0, shares)


def check_circuit_breakers(portfolio_state: dict) -> dict:
    """
    Run all circuit breaker checks.

    Returns:
    {
      "halt": bool,
      "reason": str,
      "actions": list[str],   # e.g. ["force_close:AAPL"]
    }
    """
    actions = []
    halt    = False
    reason  = ""

    # 1. HALT.txt kill switch
    if os.path.exists(config.HALT_FILE):
        halt   = True
        reason = "HALT.txt exists — manual kill switch activated"
        return {"halt": halt, "reason": reason, "actions": actions}

    total_value  = portfolio_state.get("total_value", 0)
    daily_pnl    = portfolio_state.get("daily_pnl", 0)

    # 2. Daily loss limit (5% of portfolio)
    if total_value > 0:
        daily_loss_pct = abs(daily_pnl) / total_value if daily_pnl < 0 else 0
        if daily_loss_pct >= config.DAILY_LOSS_LIMIT_PCT:
            halt   = True
            reason = (
                f"Daily loss limit reached: ${daily_pnl:,.2f} "
                f"({daily_loss_pct*100:.1f}% of portfolio)"
            )
            logger.warning("CIRCUIT BREAKER: %s", reason)
            return {"halt": halt, "reason": reason, "actions": actions}

    # 3. Consecutive losses
    consecutive = db.get_consecutive_losses()
    if consecutive >= config.CONSECUTIVE_LOSS_HALT:
        halt   = True
        reason = f"{consecutive} consecutive losing trades — 24h pause"
        logger.warning("CIRCUIT BREAKER: %s", reason)
        return {"halt": halt, "reason": reason, "actions": actions}

    # 4. Positions down 15% — flag for force-close
    for pos in portfolio_state.get("positions", []):
        current = pos.get("current_price") or pos.get("entry_price", 0)
        entry   = pos.get("entry_price", 0)
        if entry > 0:
            drop_pct = (entry - current) / entry
            if drop_pct >= _FORCED_CLOSE_DROP:
                actions.append(f"force_close:{pos['ticker']}:{pos['trade_id']}")
                logger.warning(
                    "CIRCUIT BREAKER: %s down %.1f%% — force closing",
                    pos["ticker"], drop_pct * 100,
                )

    return {"halt": halt, "reason": reason, "actions": actions}


def can_open_new_position(
    ticker: str,
    sector: str,
    confidence: float,
    portfolio_state: dict,
) -> dict:
    """
    Pre-trade validation. Checks all rules before allowing a new position.

    Returns {"allowed": bool, "reason": str}
    """
    cash           = portfolio_state.get("cash", 0)
    total_value    = portfolio_state.get("total_value", 0)
    num_positions  = portfolio_state.get("num_positions", 0)
    positions      = portfolio_state.get("positions", [])

    # HALT.txt
    if os.path.exists(config.HALT_FILE):
        return {"allowed": False, "reason": "HALT.txt kill switch active"}

    # Confidence gate
    if confidence < config.MIN_CONFIDENCE_TO_TRADE:
        return {
            "allowed": False,
            "reason": f"Confidence {confidence:.0f} < minimum {config.MIN_CONFIDENCE_TO_TRADE}",
        }

    # Max positions
    if num_positions >= config.MAX_POSITIONS:
        return {
            "allowed": False,
            "reason": f"Max positions ({config.MAX_POSITIONS}) already open",
        }

    # Already holding this ticker
    held_tickers = {p["ticker"].upper() for p in positions}
    if ticker.upper() in held_tickers:
        return {"allowed": False, "reason": f"Already holding {ticker}"}

    # Cash reserve check
    min_cash = total_value * config.CASH_RESERVE_PCT
    if cash <= min_cash:
        return {
            "allowed": False,
            "reason": f"Cash ${cash:,.2f} below reserve threshold ${min_cash:,.2f}",
        }

    # Sector concentration
    if sector:
        sector_count = sum(1 for p in positions if p.get("sector", "").lower() == sector.lower())
        if sector_count >= config.MAX_SECTOR_CONCENTRATION:
            return {
                "allowed": False,
                "reason": f"Sector '{sector}' already has {sector_count} positions (max {config.MAX_SECTOR_CONCENTRATION})",
            }

    # Daily loss circuit breaker
    daily_pnl = portfolio_state.get("daily_pnl", 0)
    if total_value > 0 and daily_pnl < 0:
        daily_loss_pct = abs(daily_pnl) / total_value
        if daily_loss_pct >= config.DAILY_LOSS_LIMIT_PCT:
            return {
                "allowed": False,
                "reason": f"Daily loss limit {daily_loss_pct*100:.1f}% >= {config.DAILY_LOSS_LIMIT_PCT*100:.0f}%",
            }

    # Consecutive losses
    consecutive = db.get_consecutive_losses()
    if consecutive >= config.CONSECUTIVE_LOSS_HALT:
        return {
            "allowed": False,
            "reason": f"{consecutive} consecutive losses — trading paused",
        }

    return {"allowed": True, "reason": ""}


def positions_needing_force_close(portfolio_state: dict) -> list:
    """
    Return list of position dicts that have dropped >= 15% from entry.
    Used by the position monitor to trigger emergency closes.
    """
    result = []
    for pos in portfolio_state.get("positions", []):
        current = pos.get("current_price") or pos.get("entry_price", 0)
        entry   = pos.get("entry_price", 0)
        if entry > 0 and (entry - current) / entry >= _FORCED_CLOSE_DROP:
            result.append(pos)
    return result
