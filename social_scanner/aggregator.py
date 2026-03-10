"""
social_scanner/aggregator.py
------------------------------
Combines Reddit, Google Trends, News, and Twitter scores into a
single ranked ticker list. Discord signals bypass score filtering.

Combined score formula:
    score = reddit*0.30 + google*0.20 + news*0.25 + twitter*0.25
"""

import logging
from database import db
import config
from social_scanner.reddit_scanner  import scan_reddit
from social_scanner.trends_scanner  import scan_trends
from social_scanner.news_scanner    import scan_news
from social_scanner.twitter_scanner import scan_twitter

logger = logging.getLogger(__name__)

_MAX_REDDIT_CANDIDATES = 20  # feed top N reddit tickers into other scanners


def run_social_scan(top_n: int = 5) -> list:
    """
    Orchestrate all social scanners and return top N tickers.

    Returns list sorted by combined_score descending:
    [
      {
        "ticker": "AAPL",
        "combined_score": 0.74,
        "reddit_score": 0.80,
        "google_score": 0.60,
        "news_score": 0.70,
        "twitter_score": 0.72,
        "news_label": "bullish",
        "discord_signal": False,
        "reason": "High Reddit mentions + Google search spike"
      }, ...
    ]
    """
    logger.info("=== Starting social scan ===")

    # --- 1. Reddit (primary source) ---
    reddit_data = scan_reddit(hours_back=4)
    candidates  = list(reddit_data.keys())[:_MAX_REDDIT_CANDIDATES]

    # --- 2. Discord signals (always included, bypass score) ---
    unprocessed = db.get_unprocessed_signals()
    discord_tickers = {s["ticker"] for s in unprocessed if s["source"] == "discord"}
    for t in discord_tickers:
        if t not in candidates:
            candidates.append(t)
    # Mark them processed
    for s in unprocessed:
        if s["source"] == "discord":
            db.mark_signal_processed(s["id"])

    if not candidates:
        logger.warning("No candidates from any social source")
        return []

    # --- 3. Other scanners on the candidate list ---
    trends_data  = scan_trends(candidates)
    news_data    = scan_news(candidates)
    twitter_data = scan_twitter(candidates)

    # --- 4. Combine ---
    results = []
    for ticker in candidates:
        # Reddit score (Discord-only tickers get a strong base)
        r_score = reddit_data.get(ticker, {}).get("score", 0.0)
        if ticker in discord_tickers and ticker not in reddit_data:
            r_score = 0.85

        g_score = trends_data.get(ticker, 0.0)

        news_info = news_data.get(ticker, {})
        raw_news  = news_info.get("score", 0.0)
        n_score   = (raw_news + 1.0) / 2.0  # convert -1..1 → 0..1

        t_score = twitter_data.get(ticker, 0.0)

        # Skip event-risk tickers (earnings, FDA, etc.)
        if news_info.get("event_risk"):
            logger.info(
                "Skipping %s — event risk: %s",
                ticker, news_info.get("event_description", ""),
            )
            continue

        combined = (
            r_score * config.SOCIAL_WEIGHT_REDDIT  +
            g_score * config.SOCIAL_WEIGHT_GOOGLE  +
            n_score * config.SOCIAL_WEIGHT_NEWS    +
            t_score * config.SOCIAL_WEIGHT_TWITTER
        )

        # Build human-readable reason
        reasons = []
        if r_score > 0.4:
            cnt = reddit_data.get(ticker, {}).get("mentions", 0)
            reasons.append(f"{cnt} Reddit mentions" if cnt else "Reddit momentum")
        if g_score > 0.4:
            reasons.append("Google search spike")
        if news_info.get("label") in ("bullish", "bearish"):
            reasons.append(f"{news_info['label']} news")
        if ticker in discord_tickers:
            reasons.append("Discord signal")

        results.append({
            "ticker":        ticker,
            "combined_score": round(combined, 4),
            "reddit_score":   round(r_score, 4),
            "google_score":   round(g_score, 4),
            "news_score":     round(raw_news, 4),
            "twitter_score":  round(t_score, 4),
            "news_label":     news_info.get("label", "neutral"),
            "news_summary":   news_info.get("summary", ""),
            "discord_signal": ticker in discord_tickers,
            "reason":         " + ".join(reasons) or "Social momentum",
        })

        # Persist to DB
        db.insert_signal(ticker, "social", news_info.get("summary", ""), combined)

    # Discord signals always rank first, then by combined_score
    results.sort(key=lambda x: (x["discord_signal"], x["combined_score"]), reverse=True)
    top = results[:top_n]

    logger.info(
        "=== Social scan complete. Top %d: %s ===",
        len(top), [r["ticker"] for r in top],
    )
    return top
