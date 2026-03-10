"""
social_scanner/twitter_scanner.py
-----------------------------------
X / Twitter cashtag mention tracker using API v2 recent tweet counts.
Gracefully returns zeros if TWITTER_BEARER_TOKEN is not set.
"""

import logging
from datetime import datetime, timezone, timedelta

import requests
import config

logger = logging.getLogger(__name__)

_COUNTS_URL = "https://api.twitter.com/2/tweets/counts/recent"


def scan_twitter(tickers: list, hours_back: int = 4) -> dict:
    """
    Track cashtag mention counts for each ticker via Twitter API v2.
    Returns: { "AAPL": 0.55, "TSLA": 0.80 }  (0-1 normalised)
    """
    if not tickers:
        return {}

    if not config.TWITTER_BEARER_TOKEN:
        logger.info("TWITTER_BEARER_TOKEN not set — skipping Twitter scan")
        return {t: 0.0 for t in tickers}

    headers    = {"Authorization": f"Bearer {config.TWITTER_BEARER_TOKEN}"}
    start_time = (
        datetime.now(timezone.utc) - timedelta(hours=hours_back)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    raw_counts = {}
    for ticker in tickers:
        try:
            resp = requests.get(
                _COUNTS_URL,
                headers=headers,
                params={
                    "query":      f"${ticker} -is:retweet lang:en",
                    "start_time": start_time,
                    "granularity": "hour",
                },
                timeout=10,
            )
            if resp.status_code == 200:
                raw_counts[ticker] = resp.json().get("meta", {}).get("total_tweet_count", 0)
            elif resp.status_code == 429:
                logger.warning("Twitter rate limit hit — skipping remaining tickers")
                break
            else:
                logger.warning("Twitter API %s for %s: %s", resp.status_code, ticker, resp.text[:80])
                raw_counts[ticker] = 0
        except Exception as e:
            logger.error("Twitter scan error for %s: %s", ticker, e)
            raw_counts[ticker] = 0

    if not raw_counts:
        return {t: 0.0 for t in tickers}

    max_count = max(raw_counts.values()) or 1
    scores = {t: round(min(c / max_count, 1.0), 4) for t, c in raw_counts.items()}
    # Tickers not fetched (e.g. after rate limit) get 0
    for t in tickers:
        scores.setdefault(t, 0.0)

    logger.info("Twitter scan: %d tickers", len(scores))
    return scores
