"""
social_scanner/trends_scanner.py
----------------------------------
Google Trends search-spike detector using pytrends.
No API key required — uses public Google Trends data.
"""

import time
import logging
from pytrends.request import TrendReq

logger = logging.getLogger(__name__)


def scan_trends(tickers: list, baseline_days: int = 30) -> dict:
    """
    Check Google Trends search volume for candidate tickers.
    Compares recent 3-day average vs baseline to detect spikes.

    Returns: { "AAPL": 0.72, "TSLA": 0.91 }  (0-1 normalised)
    """
    if not tickers:
        return {}

    scores = {}
    try:
        pytrends = TrendReq(hl="en-US", tz=300)  # US Eastern

        # Process in batches of 5 (pytrends API limit)
        for i in range(0, len(tickers), 5):
            batch = tickers[i : i + 5]
            try:
                pytrends.build_payload(
                    batch,
                    cat=7,  # Finance category
                    timeframe=f"today {baseline_days}-d",
                    geo="US",
                )
                df = pytrends.interest_over_time()

                if df.empty:
                    for t in batch:
                        scores[t] = 0.0
                    continue

                for ticker in batch:
                    if ticker not in df.columns:
                        scores[ticker] = 0.0
                        continue

                    series = df[ticker].dropna()
                    if len(series) < 7:
                        scores[ticker] = 0.0
                        continue

                    recent   = float(series.iloc[-3:].mean())
                    baseline = float(series.iloc[:-3].mean())

                    if baseline == 0:
                        scores[ticker] = 0.5 if recent > 0 else 0.0
                    else:
                        # 2× spike → score 1.0; normalise linearly
                        scores[ticker] = round(min(recent / baseline / 2.0, 1.0), 4)

                time.sleep(1)  # avoid rate-limiting

            except Exception as e:
                logger.error("Trends error for batch %s: %s", batch, e)
                for t in batch:
                    scores[t] = 0.0

    except Exception as e:
        logger.error("Google Trends connection failed: %s", e)
        return {t: 0.0 for t in tickers}

    logger.info("Google Trends scan: %d tickers", len(scores))
    return scores
