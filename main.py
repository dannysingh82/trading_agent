"""
main.py
--------
Entry point for the AI Trading Agent.

Ties together all components and starts the system.

Usage:
    python main.py              # Start normally (dashboard + scheduled jobs)
    python main.py --test       # Run one full cycle immediately (no scheduler wait)
    python main.py --scan-only  # Run social scan and print results, then exit
    python main.py --dashboard  # Start only the web dashboard (no trading)
    python main.py --halt       # Create HALT.txt to stop trading immediately

Startup sequence:
    1. Load config and configure logging
    2. Initialise SQLite database (create tables if needed)
    3. Check for HALT.txt (warn but continue — dashboard still starts)
    4. Start web dashboard on localhost:5000 in a background thread
    5. Start Discord listener in background thread (Stage 2+)
    6. Start APScheduler with all jobs (Stage 9+)
    7. Block until interrupted (Ctrl+C)

The --test flag skips the scheduler and runs:
    social scan → deep analysis on top 5 → (paper) trade decisions
    in one synchronous pass — useful for development and testing.
"""

import argparse
import logging
import os
import sys
import threading

import config
from database.db import init_db

logger = logging.getLogger(__name__)


def check_halt() -> bool:
    """Return True if HALT.txt exists in the project root."""
    return os.path.exists(config.HALT_FILE)


def start_dashboard(host: str = "127.0.0.1", port: int = 5000) -> threading.Thread:
    """Launch the Flask dashboard in a background daemon thread."""
    from dashboard.app import run_dashboard
    t = threading.Thread(target=run_dashboard, kwargs={"host": host, "port": port}, daemon=True)
    t.start()
    return t


def main() -> None:
    config.configure_logging()
    logger.info("AI Trading Agent starting up...")

    # Parse CLI arguments
    parser = argparse.ArgumentParser(description="AI Trading Agent")
    parser.add_argument("--test",       action="store_true", help="Run one full cycle immediately")
    parser.add_argument("--scan-only",  action="store_true", help="Run social scan only and exit")
    parser.add_argument("--dashboard",  action="store_true", help="Start web dashboard only (no trading)")
    parser.add_argument("--halt",       action="store_true", help="Create HALT.txt and exit")
    parser.add_argument("--port",       type=int, default=5000, help="Dashboard port (default: 5000)")
    args = parser.parse_args()

    if args.halt:
        with open(config.HALT_FILE, "w") as f:
            f.write("Trading halted by user via --halt flag\n")
        logger.warning("HALT.txt created. Trading will be stopped on next check.")
        sys.exit(0)

    # Initialise database (always, even if halted — dashboard needs it)
    init_db()
    logger.info("Database ready.")

    # Always start the dashboard so settings are accessible
    logger.info("Starting web dashboard at http://127.0.0.1:%d", args.port)
    start_dashboard(port=args.port)

    if args.dashboard:
        logger.info("Dashboard-only mode. Trading is disabled.")
        _block()
        return

    if check_halt():
        logger.warning(
            "HALT.txt detected — trading is paused. "
            "Remove it via the dashboard or: python main.py --halt (then delete HALT.txt)"
        )
        logger.info("Dashboard is still running at http://127.0.0.1:%d", args.port)
        _block()
        return

    if args.test:
        logger.info("--- TEST MODE: running one full cycle ---")
        _run_test_cycle()
        _block()
        return

    if args.scan_only:
        logger.info("--- SCAN ONLY MODE ---")
        from social_scanner.aggregator import run_social_scan
        candidates = run_social_scan(top_n=5)
        for i, c in enumerate(candidates, 1):
            logger.info(
                "  %d. $%s — score %.2f — %s",
                i, c["ticker"], c["combined_score"], c["reason"],
            )
        return

    # Normal mode: start all background services
    logger.info("Starting in normal mode. Dashboard: http://127.0.0.1:%d", args.port)

    # Discord listener (requires DISCORD_BOT_TOKEN)
    import config as _cfg
    if _cfg.DISCORD_BOT_TOKEN:
        from discord_listener.listener import start_discord_listener
        start_discord_listener()
        logger.info("Discord listener started")
    else:
        logger.info("DISCORD_BOT_TOKEN not set — Discord listener skipped")

    # APScheduler: all daily jobs
    from scheduler.jobs import start_scheduler
    start_scheduler()
    logger.info("Scheduler started. First jobs fire at market open (09:30 ET).")

    _block()


def _run_test_cycle() -> None:
    """Run one full social-scan → analysis cycle and print results."""
    import json
    from social_scanner.aggregator import run_social_scan
    from analysis.claude_analyst   import analyse_ticker, generate_trade_reasoning

    logger.info("Step 1/2: Social scan…")
    candidates = run_social_scan(top_n=5)

    if not candidates:
        logger.warning("No candidates found — try adding Reddit/News API keys")
        # Fall back to a hardcoded list for testing
        candidates = [
            {"ticker": t, "combined_score": 0.5, "reason": "manual test"}
            for t in ["AAPL", "NVDA", "MSFT"]
        ]

    logger.info("Step 2/2: Deep analysis on %d tickers…", len(candidates))
    for c in candidates:
        ticker  = c["ticker"]
        logger.info("Analysing %s…", ticker)
        result  = analyse_ticker(ticker, social_data=c)
        signal  = result.get("trade_signal", "skip")
        conf    = result.get("confidence_score", 0)
        reason  = generate_trade_reasoning(result)

        logger.info(
            "$%s | signal=%s | confidence=%.0f | %s",
            ticker, signal.upper(), conf, reason,
        )
        if result.get("quality_gate_reason"):
            logger.info("  Quality gate failed: %s", result["quality_gate_reason"])

    logger.info("--- Test cycle complete ---")


def _block() -> None:
    """Block the main thread until Ctrl+C."""
    import time
    try:
        while True:
            if check_halt():
                logger.warning("HALT.txt detected. All trading suspended.")
            time.sleep(30)
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received. Shutting down gracefully.")


if __name__ == "__main__":
    main()
