"""
reports/reporter.py
---------------------
Daily summary and weekly performance report generator.
Reads from the trading_agent SQLite database.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import List

from database import db

logger = logging.getLogger(__name__)


def generate_daily_report(date: str = "") -> str:
    """
    Build a formatted daily close report for the given date (YYYY-MM-DD).
    Defaults to today if date not provided.
    """
    if not date:
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    trades = db.get_todays_trades()

    executed = [t for t in trades if t["exit_price"] is not None]
    open_tr  = [t for t in trades if t["exit_price"] is None]

    daily_pnl  = sum(t["pnl"] or 0.0 for t in executed)
    pnl_sign   = "+" if daily_pnl >= 0 else ""

    lines = [
        f"📈 Daily Summary — {date}",
        "=" * 40,
        f"Trades closed:   {len(executed)}",
        f"Positions open:  {len(open_tr)}",
        f"P&L today:       {pnl_sign}${daily_pnl:,.2f}",
        "",
    ]

    if executed:
        lines.append("Closed trades:")
        for t in executed:
            pnl  = t["pnl"] or 0.0
            sign = "+" if pnl >= 0 else ""
            lines.append(
                f"  ${t['ticker']}: {t['quantity']} shares | "
                f"Entry ${t['entry_price']:.2f} → Exit ${t['exit_price']:.2f} | "
                f"P&L {sign}${pnl:,.2f} ({t['exit_reason']})"
            )
        lines.append("")

    # Portfolio snapshot
    snapshot = db.get_latest_portfolio_snapshot()
    if snapshot:
        from config import STARTING_CASH
        total    = snapshot["total_value"]
        cash     = snapshot["cash"]
        tpnl     = total - STARTING_CASH
        tpnlpct  = (tpnl / STARTING_CASH) * 100 if STARTING_CASH else 0
        tsign    = "+" if tpnl >= 0 else ""
        lines += [
            f"💼 Portfolio total: ${total:,.2f}",
            f"   Cash:           ${cash:,.2f}",
            f"   Total P&L:      {tsign}${tpnl:,.2f} ({tsign}{tpnlpct:.1f}% from $2,000 start)",
        ]

    return "\n".join(lines)


def generate_weekly_report(week_start: str = "") -> str:
    """
    Build a formatted weekly review for the 7-day period starting on week_start (YYYY-MM-DD).
    Defaults to the most recent Monday.
    """
    if not week_start:
        today      = datetime.now(timezone.utc).date()
        week_start = (today - timedelta(days=today.weekday())).isoformat()

    week_end_dt = datetime.fromisoformat(week_start) + timedelta(days=7)
    week_end    = week_end_dt.strftime("%Y-%m-%d")

    with db.get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM trades
               WHERE entry_time >= ? AND entry_time < ?
               AND exit_price IS NOT NULL
               ORDER BY exit_time ASC""",
            (week_start, week_end),
        ).fetchall()

    if not rows:
        return f"📊 Weekly Review — Week of {week_start}\n\nNo completed trades this week."

    wins   = [r for r in rows if (r["pnl"] or 0) > 0]
    losses = [r for r in rows if (r["pnl"] or 0) <= 0]
    net    = sum(r["pnl"] or 0 for r in rows)
    sign   = "+" if net >= 0 else ""

    best  = max(rows, key=lambda r: r["pnl"] or 0)
    worst = min(rows, key=lambda r: r["pnl"] or 0)

    win_rate = (len(wins) / len(rows)) * 100 if rows else 0

    lines = [
        f"📊 Weekly Review — Week of {week_start}",
        "=" * 40,
        f"Total trades: {len(rows)} | Wins: {len(wins)} | Losses: {len(losses)} | Win rate: {win_rate:.0f}%",
        f"Net P&L:      {sign}${net:,.2f}",
        "",
        f"Best trade:  ${best['ticker']} {'+' if (best['pnl'] or 0)>=0 else ''}${best['pnl']:,.2f}",
        f"Worst trade: ${worst['ticker']} ${worst['pnl']:,.2f}",
        "",
    ]

    # Signal source breakdown
    source_stats = get_signal_source_performance(week_start, week_end)
    if source_stats:
        lines.append("Signal source performance:")
        for s in source_stats:
            lines.append(
                f"  {s['source']:12s}: {s['total_signals']:3d} signals | "
                f"{s['win_rate']*100:.0f}% win rate | "
                f"${s['total_pnl']:,.2f} P&L"
            )

    return "\n".join(lines)


def get_signal_source_performance(
    period_start: str = "",
    period_end: str = "",
) -> List[dict]:
    """
    Return a list of performance dicts per signal source for the given period.

    Each dict has: source, total_signals, signals_traded, wins, losses,
                   total_pnl, win_rate
    """
    if not period_start:
        today        = datetime.now(timezone.utc).date()
        period_start = (today - timedelta(days=30)).isoformat()
    if not period_end:
        period_end = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    with db.get_connection() as conn:
        # Get signals in period
        signals = conn.execute(
            "SELECT source, COUNT(*) as cnt FROM signals "
            "WHERE detected_at >= ? AND detected_at < ? GROUP BY source",
            (period_start, period_end),
        ).fetchall()

        # Get trades in period with their source (via analysis)
        # Since trades don't directly carry source, use the signals table join
        trades = conn.execute(
            """SELECT t.pnl, s.source
               FROM trades t
               JOIN signals s ON s.ticker = t.ticker
               WHERE t.exit_time >= ? AND t.exit_time < ?
               AND t.pnl IS NOT NULL
               GROUP BY t.id, s.source""",
            (period_start, period_end),
        ).fetchall()

    source_map: dict = {}
    for sig in signals:
        source_map.setdefault(sig["source"], {
            "source":         sig["source"],
            "total_signals":  0,
            "signals_traded": 0,
            "wins":           0,
            "losses":         0,
            "total_pnl":      0.0,
            "win_rate":       0.0,
        })
        source_map[sig["source"]]["total_signals"] = sig["cnt"]

    for t in trades:
        src = t["source"]
        if src not in source_map:
            source_map[src] = {
                "source": src, "total_signals": 0,
                "signals_traded": 0, "wins": 0, "losses": 0,
                "total_pnl": 0.0, "win_rate": 0.0,
            }
        s = source_map[src]
        s["signals_traded"] += 1
        pnl = t["pnl"] or 0.0
        s["total_pnl"] += pnl
        if pnl > 0:
            s["wins"] += 1
        else:
            s["losses"] += 1

    result = []
    for s in source_map.values():
        traded = s["signals_traded"]
        s["win_rate"] = s["wins"] / traded if traded > 0 else 0.0
        result.append(s)

    return sorted(result, key=lambda x: x["total_pnl"], reverse=True)
