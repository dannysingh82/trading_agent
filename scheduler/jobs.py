"""
scheduler/jobs.py
------------------
APScheduler job definitions — the daily schedule for the trading agent.

All times are US/Eastern (New York market time).

Daily schedule:
    06:30  social_scan_job
    07:00  morning_report_job + deep_analysis_job
    09:30  market_open_job
    11:30  midmorning_refresh_job
    14:00  afternoon_refresh_job
    15:30  eod_close_job
    16:00  market_close_report_job
    16:30  watchlist_update_job
    20:00  next_day_prep_job
    Sunday: weekly_review_job
    Every 2h market hours: continuous_scan_job
"""

import logging
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

import config

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler = None

# Holds the most recent scan results in memory so jobs can share state
_last_candidates: list = []


# ── Individual jobs ────────────────────────────────────────────────────────────

def social_scan_job():
    """06:30 ET — Scan Reddit, Google Trends, News, Twitter."""
    global _last_candidates
    logger.info("[JOB] social_scan_job starting")
    try:
        from social_scanner.aggregator import run_social_scan
        _last_candidates = run_social_scan(top_n=5)
        logger.info("[JOB] social_scan_job: %d candidates", len(_last_candidates))
    except Exception as e:
        logger.error("[JOB] social_scan_job failed: %s", e)


def deep_analysis_job():
    """07:00 ET — Full technical + fundamental analysis on Top 5 candidates."""
    logger.info("[JOB] deep_analysis_job starting")
    try:
        from analysis.claude_analyst import analyse_ticker
        candidates = _last_candidates or []
        if not candidates:
            logger.info("[JOB] deep_analysis_job: no candidates yet — running scan first")
            social_scan_job()
            candidates = _last_candidates

        results = []
        for c in candidates:
            ticker = c.get("ticker")
            if not ticker:
                continue
            try:
                result = analyse_ticker(ticker, social_data=c)
                results.append(result)
                logger.info(
                    "[JOB] deep_analysis: $%s signal=%s confidence=%.0f",
                    ticker,
                    result.get("trade_signal", "?").upper(),
                    result.get("confidence_score", 0),
                )
            except Exception as ex:
                logger.error("[JOB] analysis failed for %s: %s", ticker, ex)

        # Store analyses for trading job
        global _last_analyses
        _last_analyses = results
    except Exception as e:
        logger.error("[JOB] deep_analysis_job failed: %s", e)


_last_analyses: list = []


def morning_report_job():
    """07:00 ET — Send morning scan report via notifications."""
    logger.info("[JOB] morning_report_job starting")
    try:
        from notifications import notifier
        from portfolio.portfolio import get_portfolio_state
        state      = get_portfolio_state()
        candidates = _last_candidates or []
        notifier.send_morning_report(candidates, state)
    except Exception as e:
        logger.error("[JOB] morning_report_job failed: %s", e)


def market_open_job():
    """09:30 ET — First trading window: evaluate analyses, place (or queue) orders."""
    logger.info("[JOB] market_open_job starting")
    try:
        _execute_trade_decisions(_last_analyses)
    except Exception as e:
        logger.error("[JOB] market_open_job failed: %s", e)


def midmorning_refresh_job():
    """11:30 ET — Refresh analysis on watchlist + monitor positions."""
    logger.info("[JOB] midmorning_refresh_job starting")
    try:
        _monitor_positions()
        _refresh_watchlist()
    except Exception as e:
        logger.error("[JOB] midmorning_refresh_job failed: %s", e)


def afternoon_refresh_job():
    """14:00 ET — Afternoon re-analysis and position monitoring."""
    logger.info("[JOB] afternoon_refresh_job starting")
    try:
        _monitor_positions()
        _refresh_watchlist()
    except Exception as e:
        logger.error("[JOB] afternoon_refresh_job failed: %s", e)


def eod_close_job():
    """15:30 ET — Close any same-day (day-trade) positions."""
    logger.info("[JOB] eod_close_job starting")
    try:
        from portfolio.portfolio import get_portfolio_state
        from execution.alpaca_trader import close_all_positions
        from database.db import get_open_positions
        # Only close positions opened today (day-trade flag)
        # For now: leave swing positions open, just monitor
        _monitor_positions()
        logger.info("[JOB] eod_close_job: position check complete")
    except Exception as e:
        logger.error("[JOB] eod_close_job failed: %s", e)


def market_close_report_job():
    """16:00 ET — Generate and send end-of-day P&L report."""
    logger.info("[JOB] market_close_report_job starting")
    try:
        from reports.reporter import generate_daily_report
        from notifications import notifier
        from portfolio.portfolio import get_portfolio_state, get_daily_pnl
        from database.db import get_todays_trades

        today    = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        state    = get_portfolio_state()
        trades   = get_todays_trades()
        executed = [t for t in trades if t["exit_price"] is not None]
        skipped  = [t for t in trades if t["exit_price"] is None]

        summary = {
            "date":             today,
            "trades_executed":  len(executed),
            "trades_skipped":   len(skipped),
            "daily_pnl":        get_daily_pnl(),
            "portfolio_state":  state,
            "open_positions":   state["positions"],
        }
        notifier.send_daily_close(summary)
        logger.info("[JOB] market_close_report_job: daily close sent")
    except Exception as e:
        logger.error("[JOB] market_close_report_job failed: %s", e)


def watchlist_update_job():
    """16:30 ET — Run a fresh social scan to build tomorrow's watchlist."""
    logger.info("[JOB] watchlist_update_job starting")
    try:
        social_scan_job()
        deep_analysis_job()
    except Exception as e:
        logger.error("[JOB] watchlist_update_job failed: %s", e)


def next_day_prep_job():
    """20:00 ET — Check earnings calendar and run news scan."""
    logger.info("[JOB] next_day_prep_job starting")
    try:
        from social_scanner.news_scanner import scan_news
        candidates = _last_candidates or []
        tickers    = [c.get("ticker") for c in candidates if c.get("ticker")]
        if tickers:
            scan_news(tickers)
        logger.info("[JOB] next_day_prep_job: news refreshed for %d tickers", len(tickers))
    except Exception as e:
        logger.error("[JOB] next_day_prep_job failed: %s", e)


def weekly_review_job():
    """Sunday morning — Generate and send weekly performance review."""
    logger.info("[JOB] weekly_review_job starting")
    try:
        from reports.reporter import generate_weekly_report
        from notifications import notifier
        report = generate_weekly_report()
        notifier.send_alert(report, subject="Weekly Performance Review")
        logger.info("[JOB] weekly_review_job: report sent")
    except Exception as e:
        logger.error("[JOB] weekly_review_job failed: %s", e)


def continuous_scan_job():
    """Every 2h during market hours — Re-scan social and update watchlist."""
    logger.info("[JOB] continuous_scan_job starting")
    try:
        from execution.alpaca_trader import is_market_open
        if not is_market_open():
            logger.debug("[JOB] continuous_scan_job: market closed, skipping")
            return
        social_scan_job()
    except Exception as e:
        logger.error("[JOB] continuous_scan_job failed: %s", e)


def expire_pending_trades_job():
    """Every 5 min — Expire stale pending trades that weren't approved in time."""
    try:
        from database.db import expire_pending_trades
        n = expire_pending_trades()
        if n:
            logger.info("[JOB] Expired %d pending trade(s)", n)
    except Exception as e:
        logger.error("[JOB] expire_pending_trades_job failed: %s", e)


# ── Trade execution logic ──────────────────────────────────────────────────────

def _execute_trade_decisions(analyses: list) -> None:
    """
    For each analysis with signal='buy', check risk rules and place/queue the order.
    """
    if not analyses:
        logger.info("No analyses to trade on")
        return

    from portfolio.portfolio  import get_portfolio_state, open_position
    from portfolio.risk       import can_open_new_position, calculate_position_size, check_circuit_breakers
    from execution.alpaca_trader import place_buy_order, is_market_open
    from analysis.claude_analyst  import generate_trade_reasoning
    from notifications            import notifier
    import json

    if not is_market_open():
        logger.info("Market is closed — skipping trade execution")
        return

    state = get_portfolio_state()
    cb    = check_circuit_breakers(state)

    if cb["halt"]:
        logger.warning("Circuit breaker active: %s — no new trades", cb["reason"])
        notifier.send_circuit_breaker_alert(cb["reason"])
        return

    for analysis in analyses:
        if analysis.get("trade_signal") != "buy":
            continue

        ticker   = analysis["ticker"]
        sector   = analysis.get("sector", "")
        conf     = analysis.get("confidence_score", 0)
        entry_lo = analysis.get("entry_price_low")  or analysis.get("current_price", 0)
        entry_hi = analysis.get("entry_price_high") or entry_lo
        entry    = (entry_lo + entry_hi) / 2 if entry_hi else entry_lo
        stop     = analysis.get("stop_loss",   0)
        target   = analysis.get("take_profit", 0)

        # Pre-trade checks
        check = can_open_new_position(ticker, sector, conf, state)
        if not check["allowed"]:
            logger.info("Skip %s: %s", ticker, check["reason"])
            continue

        # Position sizing
        portfolio_value = state["total_value"]
        qty = calculate_position_size(
            portfolio_value=portfolio_value,
            entry_price=entry,
            stop_loss=stop,
        )
        if qty <= 0:
            logger.info("Skip %s: position size = 0 (insufficient funds or risk)", ticker)
            continue

        reasoning = generate_trade_reasoning(analysis)

        # Place or queue the order
        result = place_buy_order(
            ticker=ticker,
            quantity=qty,
            entry_price=entry,
            stop_loss=stop,
            take_profit=target,
            confidence=conf,
            reasoning=reasoning,
            analysis_json=json.dumps(analysis),
        )

        if result["status"] == "filled":
            trade_id = open_position(
                ticker=ticker, quantity=qty, entry_price=result["filled_price"],
                stop_loss=stop, take_profit=target, confidence=conf,
                alpaca_order_id=result.get("order_id", ""),
            )
            trade_dict = {
                "ticker": ticker, "quantity": qty,
                "entry_price": result["filled_price"],
                "stop_loss": stop, "take_profit": target,
                "confidence": conf, "reasoning": reasoning,
                "trade_id": trade_id,
            }
            state = get_portfolio_state()
            notifier.send_trade_alert(trade_dict, state)

        elif result["status"] == "pending_approval":
            trade_dict = {
                "ticker": ticker, "quantity": qty, "entry_price": entry,
                "stop_loss": stop, "take_profit": target,
                "confidence": conf, "reasoning": reasoning,
                "pending_id": result.get("pending_id"),
            }
            notifier.send_approval_request(trade_dict)


def _monitor_positions() -> None:
    """Refresh position prices and check circuit breakers / force-closes."""
    try:
        from portfolio.portfolio  import get_portfolio_state, close_position, refresh_position_prices
        from portfolio.risk       import check_circuit_breakers, positions_needing_force_close
        from execution.alpaca_trader import get_all_positions, close_position as alpaca_close
        from notifications            import notifier

        # Sync prices from Alpaca
        alpaca_positions = get_all_positions()
        price_map = {p["ticker"]: p["current_price"] for p in alpaca_positions}
        if price_map:
            refresh_position_prices(price_map)

        state = get_portfolio_state()
        cb    = check_circuit_breakers(state)

        # Force-close any positions down 15%
        for action in cb.get("actions", []):
            if action.startswith("force_close:"):
                parts    = action.split(":")
                fc_ticker    = parts[1]
                fc_trade_id  = int(parts[2]) if len(parts) > 2 else None

                # Find position
                pos = next((p for p in state["positions"] if p["ticker"] == fc_ticker), None)
                if pos and fc_trade_id:
                    close_r = alpaca_close(fc_ticker, pos["quantity"], "force_close_15pct")
                    if close_r["status"] == "filled":
                        pnl = close_position(fc_trade_id, close_r["filled_price"], "force_close_15pct")
                        state = get_portfolio_state()
                        notifier.send_close_alert(
                            {"ticker": fc_ticker, "quantity": pos["quantity"],
                             "entry_price": pos["entry_price"],
                             "exit_price": close_r["filled_price"],
                             "exit_reason": "force_close_15pct"},
                            pnl, state,
                        )

        # Check stop-loss / take-profit hits against Alpaca's actual data
        for pos in state["positions"]:
            current = pos.get("current_price") or pos["entry_price"]
            if current <= pos["stop_loss"]:
                logger.info("Stop-loss hit: %s @ %.2f", pos["ticker"], current)
                close_r = alpaca_close(pos["ticker"], pos["quantity"], "stop_loss")
                if close_r["status"] == "filled":
                    pnl = close_position(pos["trade_id"], close_r["filled_price"], "stop_loss")
                    state = get_portfolio_state()
                    notifier.send_close_alert(
                        {**pos, "exit_price": close_r["filled_price"], "exit_reason": "stop_loss"},
                        pnl, state,
                    )
            elif current >= pos["take_profit"]:
                logger.info("Take-profit hit: %s @ %.2f", pos["ticker"], current)
                close_r = alpaca_close(pos["ticker"], pos["quantity"], "take_profit")
                if close_r["status"] == "filled":
                    pnl = close_position(pos["trade_id"], close_r["filled_price"], "take_profit")
                    state = get_portfolio_state()
                    notifier.send_close_alert(
                        {**pos, "exit_price": close_r["filled_price"], "exit_reason": "take_profit"},
                        pnl, state,
                    )

    except Exception as e:
        logger.error("_monitor_positions failed: %s", e)


def _refresh_watchlist() -> None:
    """Re-run deep analysis on current watchlist candidates."""
    try:
        if _last_candidates:
            deep_analysis_job()
    except Exception as e:
        logger.error("_refresh_watchlist failed: %s", e)


# ── Scheduler control ─────────────────────────────────────────────────────────

def start_scheduler() -> None:
    """Initialise and start the APScheduler with all jobs."""
    global _scheduler
    if _scheduler and _scheduler.running:
        logger.warning("Scheduler already running")
        return

    _scheduler = BackgroundScheduler(timezone="America/New_York")

    # Daily schedule (US/Eastern)
    _scheduler.add_job(social_scan_job,          CronTrigger(hour=6,  minute=30, day_of_week="mon-fri"))
    _scheduler.add_job(morning_report_job,        CronTrigger(hour=7,  minute=0,  day_of_week="mon-fri"))
    _scheduler.add_job(deep_analysis_job,         CronTrigger(hour=7,  minute=0,  day_of_week="mon-fri"))
    _scheduler.add_job(market_open_job,           CronTrigger(hour=9,  minute=30, day_of_week="mon-fri"))
    _scheduler.add_job(midmorning_refresh_job,    CronTrigger(hour=11, minute=30, day_of_week="mon-fri"))
    _scheduler.add_job(afternoon_refresh_job,     CronTrigger(hour=14, minute=0,  day_of_week="mon-fri"))
    _scheduler.add_job(eod_close_job,             CronTrigger(hour=15, minute=30, day_of_week="mon-fri"))
    _scheduler.add_job(market_close_report_job,   CronTrigger(hour=16, minute=0,  day_of_week="mon-fri"))
    _scheduler.add_job(watchlist_update_job,      CronTrigger(hour=16, minute=30, day_of_week="mon-fri"))
    _scheduler.add_job(next_day_prep_job,         CronTrigger(hour=20, minute=0,  day_of_week="mon-fri"))

    # Weekly review (Sunday 08:00 ET)
    _scheduler.add_job(weekly_review_job, CronTrigger(day_of_week="sun", hour=8, minute=0))

    # Continuous scan every 2h during market hours (10:00, 12:00, 14:00)
    _scheduler.add_job(continuous_scan_job, CronTrigger(hour="10,12,14", minute=0, day_of_week="mon-fri"))

    # Expire stale pending trades every 5 minutes
    _scheduler.add_job(expire_pending_trades_job, "interval", minutes=5)

    _scheduler.start()
    logger.info(
        "Scheduler started with %d jobs (timezone: America/New_York)",
        len(_scheduler.get_jobs()),
    )


def stop_scheduler() -> None:
    """Gracefully shut down the scheduler."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
    _scheduler = None
