"""
analysis/technical.py
-----------------------
Multi-timeframe technical analysis using the 'ta' library + yfinance.

Timeframes: Weekly (2y), Daily (1y), 4-Hour (resampled from 1H/60d)

Indicators computed:
  TREND:      SMA/EMA 20/50/200, Golden/Death Cross, Supertrend
  MOMENTUM:   RSI(14), MACD(12,26,9), Stochastic(14,3,3), Williams%R, ROC(10)
  VOLATILITY: Bollinger Bands(20,2), ATR(14), Historical Volatility(20d)
  VOLUME:     OBV, CMF(20), Volume ratio vs 20d avg
  S&R:        Pivot points (classic), Fibonacci retracement, 52w high/low
"""

import logging
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import ta
import yfinance as yf

logger = logging.getLogger(__name__)


# ── Data fetching ─────────────────────────────────────────────────────────────

def _fetch(ticker: str, period: str, interval: str) -> pd.DataFrame:
    try:
        df = yf.download(ticker, period=period, interval=interval,
                         progress=False, auto_adjust=True)
        if df.empty:
            return pd.DataFrame()
        # Flatten MultiIndex columns (yfinance sometimes returns them)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Close", "High", "Low", "Volume"])
        return df
    except Exception as e:
        logger.error("yfinance download failed (%s %s %s): %s", ticker, period, interval, e)
        return pd.DataFrame()


# ── Helper ────────────────────────────────────────────────────────────────────

def _f(series_val) -> float:
    """Safely convert a pandas value to a rounded float."""
    try:
        v = float(series_val)
        if np.isnan(v) or np.isinf(v):
            return None
        return round(v, 4)
    except Exception:
        return None


# ── Custom indicators ─────────────────────────────────────────────────────────

def _supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> str:
    """Return 'bullish' or 'bearish' Supertrend direction."""
    try:
        atr = ta.volatility.average_true_range(df["High"], df["Low"], df["Close"], window=period)
        hl2 = (df["High"] + df["Low"]) / 2
        upper = hl2 + multiplier * atr
        lower = hl2 - multiplier * atr

        close = df["Close"].values
        up    = upper.values.copy()
        lo    = lower.values.copy()
        trend = np.ones(len(close))  # 1 = bullish, -1 = bearish

        for i in range(1, len(close)):
            up[i] = min(up[i], up[i-1]) if close[i-1] > up[i-1] else up[i]
            lo[i] = max(lo[i], lo[i-1]) if close[i-1] < lo[i-1] else lo[i]
            if trend[i-1] == -1 and close[i] > up[i]:
                trend[i] = 1
            elif trend[i-1] == 1 and close[i] < lo[i]:
                trend[i] = -1
            else:
                trend[i] = trend[i-1]

        return "bullish" if trend[-1] == 1 else "bearish"
    except Exception:
        return "unknown"


def _vwap(df: pd.DataFrame) -> float:
    try:
        tp   = (df["High"] + df["Low"] + df["Close"]) / 3
        vwap = (tp * df["Volume"]).cumsum() / df["Volume"].cumsum()
        return _f(vwap.iloc[-1])
    except Exception:
        return None


def _pivot_points(df: pd.DataFrame) -> dict:
    if len(df) < 2:
        return {}
    p = df.iloc[-2]
    h, l, c = float(p["High"]), float(p["Low"]), float(p["Close"])
    pivot = (h + l + c) / 3
    return {
        "pivot": round(pivot, 2),
        "r1":    round(2 * pivot - l,       2),
        "r2":    round(pivot + (h - l),      2),
        "s1":    round(2 * pivot - h,        2),
        "s2":    round(pivot - (h - l),      2),
    }


def _fibonacci(df: pd.DataFrame, lookback: int = 60) -> dict:
    w    = df.tail(lookback)
    high = float(w["High"].max())
    low  = float(w["Low"].min())
    diff = high - low
    return {
        "swing_high": round(high, 2),
        "swing_low":  round(low,  2),
        "fib_236":    round(high - 0.236 * diff, 2),
        "fib_382":    round(high - 0.382 * diff, 2),
        "fib_500":    round(high - 0.500 * diff, 2),
        "fib_618":    round(high - 0.618 * diff, 2),
    }


# ── Core indicator computation ────────────────────────────────────────────────

def _compute(df: pd.DataFrame) -> dict:
    """Compute all indicators on one timeframe's OHLCV dataframe."""
    if len(df) < 30:
        return {}

    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    price = _f(c.iloc[-1])

    # ── TREND ─────────────────────────────────────────────────────────────────
    sma20  = ta.trend.sma_indicator(c, window=20)
    sma50  = ta.trend.sma_indicator(c, window=50)
    sma200 = ta.trend.sma_indicator(c, window=200)
    ema20  = ta.trend.ema_indicator(c, window=20)
    ema50  = ta.trend.ema_indicator(c, window=50)
    ema200 = ta.trend.ema_indicator(c, window=200)

    def _pct_vs(ma):
        v = _f(ma.iloc[-1])
        return round((price / v - 1) * 100, 2) if v and price else None

    golden = (len(sma50) > 1 and len(sma200) > 1 and
              _f(sma50.iloc[-1]) and _f(sma200.iloc[-1]) and
              sma50.iloc[-1] > sma200.iloc[-1] and sma50.iloc[-2] <= sma200.iloc[-2])
    death  = (len(sma50) > 1 and len(sma200) > 1 and
              _f(sma50.iloc[-1]) and _f(sma200.iloc[-1]) and
              sma50.iloc[-1] < sma200.iloc[-1] and sma50.iloc[-2] >= sma200.iloc[-2])

    # ── MOMENTUM ──────────────────────────────────────────────────────────────
    macd_obj = ta.trend.MACD(c)
    macd_v   = _f(macd_obj.macd().iloc[-1])
    macd_s   = _f(macd_obj.macd_signal().iloc[-1])
    macd_h   = _f(macd_obj.macd_diff().iloc[-1])

    rsi_v   = _f(ta.momentum.rsi(c, window=14).iloc[-1])
    stoch   = ta.momentum.StochasticOscillator(h, l, c, window=14, smooth_window=3)
    stoch_k = _f(stoch.stoch().iloc[-1])
    stoch_d = _f(stoch.stoch_signal().iloc[-1])
    wr      = _f(ta.momentum.williams_r(h, l, c, lbp=14).iloc[-1])
    roc     = _f(ta.momentum.roc(c, window=10).iloc[-1])

    # ── VOLATILITY ────────────────────────────────────────────────────────────
    bb      = ta.volatility.BollingerBands(c, window=20, window_dev=2)
    bb_pct  = _f(bb.bollinger_pband().iloc[-1])
    atr_v   = _f(ta.volatility.average_true_range(h, l, c, window=14).iloc[-1])
    hist_v  = _f(c.pct_change().rolling(20).std().iloc[-1] * (252 ** 0.5) * 100)

    # ── VOLUME ────────────────────────────────────────────────────────────────
    obv_v      = _f(ta.volume.on_balance_volume(c, v).iloc[-1])
    cmf_v      = _f(ta.volume.chaikin_money_flow(h, l, c, v, window=20).iloc[-1])
    vol_avg    = v.rolling(20).mean().iloc[-1]
    vol_ratio  = _f(v.iloc[-1] / vol_avg) if vol_avg else None

    return {
        "price":            price,
        # Trend
        "sma_20":           _f(sma20.iloc[-1]),
        "sma_50":           _f(sma50.iloc[-1]),
        "sma_200":          _f(sma200.iloc[-1]),
        "ema_20":           _f(ema20.iloc[-1]),
        "ema_50":           _f(ema50.iloc[-1]),
        "ema_200":          _f(ema200.iloc[-1]),
        "pct_vs_sma20":     _pct_vs(sma20),
        "pct_vs_sma50":     _pct_vs(sma50),
        "pct_vs_sma200":    _pct_vs(sma200),
        "sma50_vs_sma200":  "above" if (_f(sma50.iloc[-1]) or 0) > (_f(sma200.iloc[-1]) or 0) else "below",
        "golden_cross":     bool(golden),
        "death_cross":      bool(death),
        "supertrend":       _supertrend(df),
        # Momentum
        "macd":             macd_v,
        "macd_signal":      macd_s,
        "macd_hist":        macd_h,
        "macd_cross":       "bullish" if macd_v and macd_s and macd_v > macd_s else "bearish",
        "rsi":              rsi_v,
        "rsi_signal":       "overbought" if rsi_v and rsi_v > 70 else ("oversold" if rsi_v and rsi_v < 30 else "neutral"),
        "stoch_k":          stoch_k,
        "stoch_d":          stoch_d,
        "williams_r":       wr,
        "roc":              roc,
        # Volatility
        "bb_upper":         _f(bb.bollinger_hband().iloc[-1]),
        "bb_lower":         _f(bb.bollinger_lband().iloc[-1]),
        "bb_mid":           _f(bb.bollinger_mavg().iloc[-1]),
        "bb_pct":           bb_pct,
        "bb_position":      "near_upper" if bb_pct and bb_pct > 0.8 else ("near_lower" if bb_pct and bb_pct < 0.2 else "middle"),
        "atr":              atr_v,
        "atr_pct":          round(atr_v / price * 100, 2) if atr_v and price else None,
        "hist_vol_20":      hist_v,
        # Volume
        "obv":              obv_v,
        "cmf":              cmf_v,
        "vol_ratio":        vol_ratio,
        "volume_signal":    "high" if vol_ratio and vol_ratio > 1.5 else ("low" if vol_ratio and vol_ratio < 0.7 else "normal"),
        # 52-week range
        "high_52w":         _f(h.tail(252).max()),
        "low_52w":          _f(l.tail(252).min()),
    }


# ── Public API ────────────────────────────────────────────────────────────────

def analyse_technicals(ticker: str) -> dict:
    """
    Run full multi-timeframe technical analysis.

    Returns:
    {
      "ticker": str,
      "current_price": float,
      "timestamp": str,
      "indicators": { "weekly": {...}, "daily": {...}, "4h": {...} },
      "pivot_points": {...},
      "fibonacci": {...},
      "vwap": float,
    }
    """
    logger.info("Technical analysis: %s", ticker)

    daily  = _fetch(ticker, "1y",  "1d")
    weekly = _fetch(ticker, "2y",  "1wk")
    hourly = _fetch(ticker, "60d", "1h")

    # Resample hourly → 4H
    h4 = pd.DataFrame()
    if not hourly.empty:
        try:
            h4 = hourly.resample("4h").agg(
                {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
            ).dropna()
        except Exception:
            pass

    result = {
        "ticker":        ticker,
        "timestamp":     datetime.now(timezone.utc).isoformat(),
        "current_price": _f(daily["Close"].iloc[-1]) if not daily.empty else None,
        "indicators": {
            "weekly": _compute(weekly),
            "daily":  _compute(daily),
            "4h":     _compute(h4),
        },
        "pivot_points": _pivot_points(daily) if not daily.empty else {},
        "fibonacci":    _fibonacci(daily)    if not daily.empty else {},
        "vwap":         _vwap(daily)         if not daily.empty else None,
    }

    logger.info("Technical analysis complete: %s @ $%s", ticker, result["current_price"])
    return result
