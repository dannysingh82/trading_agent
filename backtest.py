"""
backtest.py
-----------
Rule-based historical backtest of the trading strategy (no Claude API).

Usage:
    python backtest.py                                     # last 90 days, default tickers
    python backtest.py --tickers AAPL NVDA --days 60
    python backtest.py --start 2025-01-01 --end 2025-12-31 --tickers NVDA TSLA
"""

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import ta
import yfinance as yf

# ── Constants (mirrors config.py) ─────────────────────────────────────────────
STARTING_CASH         = 2_000.00
MAX_POSITIONS         = 5
MAX_POSITION_SIZE_PCT = 0.10      # 10% per trade
CASH_RESERVE_PCT      = 0.25     # always keep 25% cash
MIN_SCORE_TO_TRADE    = 65       # 0-100
STOP_ATR_MULT         = 2.0      # stop = entry - 2*ATR
RR_RATIO              = 2.0      # target = entry + 2*(entry-stop)
MAX_HOLD_DAYS         = 10       # force-close after 10 days
LOOKBACK_BUFFER       = 60       # extra trading days for indicator warmup
DEFAULT_TICKERS       = ["AAPL", "NVDA", "MSFT", "TSLA", "AMZN"]


# ── Data download ─────────────────────────────────────────────────────────────

def _download(ticker: str, start: date, end: date) -> pd.DataFrame:
    """Download daily OHLCV with lookback buffer. Returns empty df on failure."""
    buf_start = start - timedelta(days=LOOKBACK_BUFFER * 2)  # calendar days ≈ 2x trading days
    try:
        df = yf.download(
            ticker,
            start=buf_start.strftime("%Y-%m-%d"),
            end=(end + timedelta(days=1)).strftime("%Y-%m-%d"),
            interval="1d",
            progress=False,
            auto_adjust=True,
        )
        if df.empty:
            print(f"  [WARN] No data for {ticker}")
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Close", "High", "Low", "Volume"])
        df.index = pd.to_datetime(df.index).normalize()
        return df
    except Exception as e:
        print(f"  [WARN] Download failed for {ticker}: {e}")
        return pd.DataFrame()


# ── Indicator scoring ─────────────────────────────────────────────────────────

def _safe_float(v) -> Optional[float]:
    try:
        f = float(v)
        return None if (np.isnan(f) or np.isinf(f)) else f
    except Exception:
        return None


def _score(df: pd.DataFrame) -> Optional[Dict]:
    """
    Score a sliced dataframe (up to current day) 0-100.
    Returns None if not enough data.
    """
    if len(df) < 30:
        return None

    c = df["Close"]
    h = df["High"]
    l = df["Low"]
    v = df["Volume"]

    price = _safe_float(c.iloc[-1])
    if price is None:
        return None

    score = 0

    # ── ATR (needed for stop/target) ──────────────────────────────────────────
    atr_series = ta.volatility.average_true_range(h, l, c, window=14)
    atr = _safe_float(atr_series.iloc[-1])

    # ── TREND (0-40) ──────────────────────────────────────────────────────────
    sma20  = ta.trend.sma_indicator(c, window=20)
    sma50  = ta.trend.sma_indicator(c, window=50)
    sma200 = ta.trend.sma_indicator(c, window=200)

    s20  = _safe_float(sma20.iloc[-1])
    s50  = _safe_float(sma50.iloc[-1])
    s200 = _safe_float(sma200.iloc[-1])

    # Price above each MA (+10 each, max 30)
    if s20  and price > s20:  score += 10
    if s50  and price > s50:  score += 10
    if s200 and price > s200: score += 10

    # Golden cross: SMA50 crossed above SMA200 recently (+10)
    if len(sma50) > 1 and s50 and s200:
        prev50  = _safe_float(sma50.iloc[-2])
        prev200 = _safe_float(sma200.iloc[-2])
        if prev50 and prev200 and s50 > s200 and prev50 <= prev200:
            score += 10

    # ── MOMENTUM (0-30) ───────────────────────────────────────────────────────
    rsi = _safe_float(ta.momentum.rsi(c, window=14).iloc[-1])

    # RSI zone scoring
    if rsi is not None:
        if 50 <= rsi <= 70:    score += 15   # ideal bullish zone
        elif 40 <= rsi < 50:   score += 8
        elif 70 < rsi <= 80:   score += 5    # getting overbought, partial credit
        # <30 oversold or >80 extreme: 0

    # MACD crossover (+15 if bullish cross)
    macd_obj = ta.trend.MACD(c)
    macd_v   = _safe_float(macd_obj.macd().iloc[-1])
    macd_s   = _safe_float(macd_obj.macd_signal().iloc[-1])
    if macd_v is not None and macd_s is not None:
        if macd_v > macd_s:
            score += 15

    # ── VOLUME (0-15) ─────────────────────────────────────────────────────────
    vol_avg   = v.rolling(20).mean().iloc[-1]
    vol_ratio = _safe_float(v.iloc[-1] / vol_avg) if vol_avg else None
    if vol_ratio is not None:
        if vol_ratio >= 2.0:   score += 15
        elif vol_ratio >= 1.5: score += 10
        elif vol_ratio >= 1.0: score += 5

    # ── VOLATILITY / SETUP (0-15) ─────────────────────────────────────────────
    bb     = ta.volatility.BollingerBands(c, window=20, window_dev=2)
    bb_pct = _safe_float(bb.bollinger_pband().iloc[-1])

    # Ideal: price in lower-middle BB (0.2-0.5) → trending up with room to go
    if bb_pct is not None:
        if 0.2 <= bb_pct <= 0.5:  score += 15
        elif 0.5 < bb_pct <= 0.7: score += 8
        elif bb_pct > 0.8:        score += 2   # near upper band, risky

    return {
        "score": min(score, 100),
        "price": price,
        "atr":   atr,
    }


# ── Position sizing (mirrors portfolio/risk.py) ───────────────────────────────

def _size_position(
    portfolio_value: float,
    cash: float,
    entry: float,
    stop: float,
) -> int:
    if entry <= 0 or stop >= entry:
        return 0
    risk_per_share = entry - stop
    if risk_per_share <= 0:
        return 0

    # 1% portfolio risk
    risk_dollars   = portfolio_value * 0.01
    shares_by_risk = int(risk_dollars / risk_per_share)

    # 10% portfolio cap
    max_cost   = portfolio_value * MAX_POSITION_SIZE_PCT
    shares_cap = int(max_cost / entry)

    shares = min(shares_by_risk, shares_cap)

    # Ensure we have enough cash (leaving 25% reserve)
    available_cash = cash - portfolio_value * CASH_RESERVE_PCT
    if available_cash <= 0:
        return 0
    max_shares_by_cash = int(available_cash / entry)
    shares = min(shares, max_shares_by_cash)

    return max(0, shares)


# ── Main backtest ──────────────────────────────────────────────────────────────

def run_backtest(
    tickers: List[str],
    start: date,
    end: date,
) -> None:
    print(f"\n=== Backtest: {start} → {end} | ${STARTING_CASH:,.0f} start ===")
    print(f"Tickers: {', '.join(tickers)}\n")
    print("Downloading data...", end="", flush=True)

    # Download all tickers upfront
    data: Dict[str, pd.DataFrame] = {}
    for ticker in tickers:
        data[ticker] = _download(ticker, start, end)
    print(" done.\n")

    # Build list of trading days in range
    all_dates = pd.bdate_range(start=start, end=end)
    if len(all_dates) == 0:
        print("No trading days in range.")
        return

    # Portfolio state
    cash       = STARTING_CASH
    positions  = {}  # ticker → {shares, entry, stop, target, atr, open_day_idx}
    trades     = []  # completed trades list
    peak_value = STARTING_CASH
    max_dd     = 0.0
    consec_losses = 0

    def _portfolio_value():
        pos_value = sum(
            p["shares"] * _get_price(ticker, day_idx)
            for ticker, p in positions.items()
        )
        return cash + pos_value

    def _get_price(ticker: str, day_idx: int) -> float:
        """Get close price for ticker on or before day_idx."""
        df = data.get(ticker)
        if df is None or df.empty:
            return 0.0
        day = all_dates[day_idx]
        subset = df[df.index <= day]
        if subset.empty:
            return 0.0
        return float(subset["Close"].iloc[-1])

    print("Simulating trading days...")

    for day_idx, day in enumerate(all_dates):
        day_date = day.date()
        pv = _portfolio_value()

        # Track drawdown
        if pv > peak_value:
            peak_value = pv
        dd = (peak_value - pv) / peak_value * 100
        if dd > max_dd:
            max_dd = dd

        # ── Check exits for open positions ────────────────────────────────────
        for ticker in list(positions.keys()):
            pos = positions[ticker]
            df  = data.get(ticker)
            if df is None or df.empty:
                continue

            # Today's OHLC
            today_rows = df[df.index.date == day_date]
            if today_rows.empty:
                continue

            today = today_rows.iloc[0]
            low   = float(today["Low"])
            high  = float(today["High"])
            close = float(today["Close"])
            hold_days = day_idx - pos["open_day_idx"]

            exit_price  = None
            exit_reason = None

            # Stop-loss hit (intraday low touches stop)
            if low <= pos["stop"]:
                exit_price  = pos["stop"]
                exit_reason = "stop_loss"

            # Take-profit hit (intraday high touches target)
            elif high >= pos["target"]:
                exit_price  = pos["target"]
                exit_reason = "take_profit"

            # Max hold period
            elif hold_days >= MAX_HOLD_DAYS:
                exit_price  = close
                exit_reason = "max_hold"

            if exit_price is not None:
                pnl = (exit_price - pos["entry"]) * pos["shares"]
                cash += exit_price * pos["shares"]
                trades.append({
                    "date_open":  pos["open_date"],
                    "date_close": day_date,
                    "ticker":     ticker,
                    "shares":     pos["shares"],
                    "entry":      pos["entry"],
                    "exit":       exit_price,
                    "pnl":        round(pnl, 2),
                    "reason":     exit_reason,
                    "hold_days":  hold_days,
                })
                if pnl > 0:
                    consec_losses = 0
                else:
                    consec_losses += 1
                del positions[ticker]

        # ── Score tickers and consider new entries ─────────────────────────────
        if len(positions) < MAX_POSITIONS and consec_losses < 3:
            # Score all tickers not already held
            candidates = []
            for ticker in tickers:
                if ticker in positions:
                    continue
                df = data.get(ticker)
                if df is None or df.empty:
                    continue
                # Slice data up to (not including) today to avoid lookahead
                subset = df[df.index < pd.Timestamp(day_date)]
                result = _score(subset)
                if result and result["score"] >= MIN_SCORE_TO_TRADE:
                    candidates.append((result["score"], ticker, result))

            # Sort by score descending, enter best ones
            candidates.sort(key=lambda x: x[0], reverse=True)

            for _, ticker, result in candidates:
                if len(positions) >= MAX_POSITIONS:
                    break

                atr   = result["atr"]
                if atr is None or atr <= 0:
                    continue

                # Entry at next day's open (lookahead-safe: use next day's open)
                df = data[ticker]
                next_days = df[df.index > pd.Timestamp(day_date)]
                if next_days.empty:
                    continue
                entry = float(next_days.iloc[0]["Open"])
                if entry <= 0:
                    continue

                stop   = entry - STOP_ATR_MULT * atr
                risk   = entry - stop
                target = entry + RR_RATIO * risk

                # Verify R:R (always 2:1 by construction, but guard against edge cases)
                if stop >= entry or target <= entry:
                    continue

                pv     = _portfolio_value()
                shares = _size_position(pv, cash, entry, stop)
                cost   = shares * entry

                if shares <= 0 or cost > cash - pv * CASH_RESERVE_PCT:
                    continue

                cash -= cost
                open_date = next_days.index[0].date()
                open_day_idx = day_idx + 1 if day_idx + 1 < len(all_dates) else day_idx

                positions[ticker] = {
                    "shares":       shares,
                    "entry":        entry,
                    "stop":         stop,
                    "target":       target,
                    "atr":          atr,
                    "open_date":    open_date,
                    "open_day_idx": open_day_idx,
                }

    # ── Close any remaining open positions at end of period ───────────────────
    last_day = all_dates[-1].date()
    for ticker, pos in list(positions.items()):
        df = data.get(ticker)
        close_price = 0.0
        if df is not None and not df.empty:
            rows = df[df.index.date <= last_day]
            if not rows.empty:
                close_price = float(rows["Close"].iloc[-1])
        if close_price <= 0:
            close_price = pos["entry"]
        hold_days = (last_day - pos["open_date"]).days
        pnl = (close_price - pos["entry"]) * pos["shares"]
        cash += close_price * pos["shares"]
        trades.append({
            "date_open":  pos["open_date"],
            "date_close": last_day,
            "ticker":     ticker,
            "shares":     pos["shares"],
            "entry":      pos["entry"],
            "exit":       close_price,
            "pnl":        round(pnl, 2),
            "reason":     "end_of_period",
            "hold_days":  hold_days,
        })

    # ── Print results ─────────────────────────────────────────────────────────
    final_value = cash   # all positions closed
    net_pnl     = final_value - STARTING_CASH
    pct_return  = net_pnl / STARTING_CASH * 100

    wins   = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    win_rate = len(wins) / len(trades) * 100 if trades else 0.0
    avg_hold = sum(t["hold_days"] for t in trades) / len(trades) if trades else 0.0

    best  = max(trades, key=lambda t: t["pnl"]) if trades else None
    worst = min(trades, key=lambda t: t["pnl"]) if trades else None

    print("\nTRADE LOG:")
    if not trades:
        print("  (no trades executed)")
    else:
        for t in trades:
            direction = "+" if t["pnl"] >= 0 else ""
            print(
                f"  {t['date_open']}  BUY  {t['ticker']:5s}  "
                f"{t['shares']:4d} @ ${t['entry']:>8.2f}"
                f"  → EXIT ${t['exit']:>8.2f}"
                f"  {direction}${t['pnl']:>8.2f}"
                f"  ({t['reason']}, {t['hold_days']}d)"
            )

    print("\nSUMMARY:")
    print(f"  Total trades:    {len(trades)}")
    print(f"  Win / Loss:      {len(wins)} / {len(losses)}  ({win_rate:.1f}% win rate)")
    if best:
        print(f"  Best trade:      {best['ticker']}  +${best['pnl']:,.2f}")
    if worst:
        print(f"  Worst trade:     {worst['ticker']}   ${worst['pnl']:,.2f}")
    print(f"  Net P&L:         {'+' if net_pnl >= 0 else ''}${net_pnl:,.2f}  ({'+' if pct_return >= 0 else ''}{pct_return:.1f}%)")
    print(f"  Final portfolio: ${final_value:,.2f}")
    print(f"  Max drawdown:    -{max_dd:.1f}%")
    print(f"  Avg hold (days): {avg_hold:.1f}")
    print()

    # ── Save JSON ─────────────────────────────────────────────────────────────
    results = {
        "start":          str(start),
        "end":            str(end),
        "tickers":        tickers,
        "starting_cash":  STARTING_CASH,
        "final_value":    round(final_value, 2),
        "net_pnl":        round(net_pnl, 2),
        "pct_return":     round(pct_return, 2),
        "total_trades":   len(trades),
        "wins":           len(wins),
        "losses":         len(losses),
        "win_rate":       round(win_rate, 2),
        "max_drawdown":   round(max_dd, 2),
        "avg_hold_days":  round(avg_hold, 1),
        "trades":         [
            {**t, "date_open": str(t["date_open"]), "date_close": str(t["date_close"])}
            for t in trades
        ],
    }
    with open("backtest_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("Results saved to backtest_results.json")


# ── CLI ────────────────────────────────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rule-based trading strategy backtest")
    parser.add_argument("--tickers", nargs="+", default=DEFAULT_TICKERS, metavar="T")
    parser.add_argument("--days",    type=int, default=90,   help="Last N calendar days (default 90)")
    parser.add_argument("--start",   type=str, default=None, help="Start date YYYY-MM-DD")
    parser.add_argument("--end",     type=str, default=None, help="End date YYYY-MM-DD (default today)")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    today = date.today()

    if args.start:
        start = datetime.strptime(args.start, "%Y-%m-%d").date()
        end   = datetime.strptime(args.end, "%Y-%m-%d").date() if args.end else today
    else:
        end   = today
        start = end - timedelta(days=args.days)

    if start >= end:
        print("Error: start must be before end.")
        sys.exit(1)

    tickers = [t.upper() for t in args.tickers]
    run_backtest(tickers, start, end)


if __name__ == "__main__":
    main()
