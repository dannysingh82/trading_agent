"""
social_scanner/reddit_scanner.py
----------------------------------
Reddit ticker mention tracker using PRAW.
Scans configured subreddits for cashtag mentions in the last N hours.
"""

import re
import logging
from collections import defaultdict
from datetime import datetime, timezone, timedelta

import praw
import config

logger = logging.getLogger(__name__)

CASHTAG_RE = re.compile(r'\$([A-Z]{2,5})\b')

BLACKLIST = {
    'A', 'I', 'AM', 'AN', 'AS', 'AT', 'BE', 'BY', 'DD', 'DO', 'ETF',
    'FDA', 'FED', 'FOR', 'GDP', 'GO', 'IF', 'IN', 'IPO', 'IS', 'IT',
    'ME', 'MY', 'NO', 'NOT', 'NOW', 'OF', 'OK', 'ON', 'OR', 'OTC',
    'OUT', 'SEC', 'SO', 'TA', 'THE', 'TO', 'TOO', 'UP', 'US', 'USD',
    'WE', 'WSB', 'YOY', 'CEO', 'CTO', 'IMO', 'GDP', 'CPI', 'EPS',
    'ATH', 'ATL', 'DCA', 'YOLO', 'FOMO', 'HODL', 'TLDR', 'PE', 'PEG',
}


def _extract_tickers(text: str) -> set:
    tickers = set()
    for m in CASHTAG_RE.finditer(text):
        t = m.group(1).upper()
        if t not in BLACKLIST and 2 <= len(t) <= 5:
            tickers.add(t)
    return tickers


def scan_reddit(hours_back: int = 4) -> dict:
    """
    Scan subreddits for ticker mentions in the last N hours.
    Returns: { "AAPL": {"mentions": 42, "score": 0.87, "karma": 5000} }
    """
    if not config.REDDIT_CLIENT_ID or not config.REDDIT_CLIENT_SECRET:
        logger.warning("Reddit credentials not set — skipping Reddit scan")
        return {}

    try:
        reddit = praw.Reddit(
            client_id=config.REDDIT_CLIENT_ID,
            client_secret=config.REDDIT_CLIENT_SECRET,
            user_agent=config.REDDIT_USER_AGENT,
        )
    except Exception as e:
        logger.error("Reddit connection failed: %s", e)
        return {}

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    mentions: dict = defaultdict(lambda: {"count": 0, "karma": 0, "posts": []})

    for sub_name in config.REDDIT_SUBREDDITS:
        try:
            sub = reddit.subreddit(sub_name)
            for post in sub.new(limit=100):
                post_dt = datetime.fromtimestamp(post.created_utc, tz=timezone.utc)
                if post_dt < cutoff:
                    continue
                text = f"{post.title} {post.selftext}"
                for ticker in _extract_tickers(text):
                    mentions[ticker]["count"] += 1
                    mentions[ticker]["karma"] += max(post.score, 0)
                    if len(mentions[ticker]["posts"]) < 3:
                        mentions[ticker]["posts"].append(post.title[:80])

                # Top comments (no pagination — stay fast)
                try:
                    post.comments.replace_more(limit=0)
                    for comment in list(post.comments)[:15]:
                        for ticker in _extract_tickers(comment.body):
                            mentions[ticker]["count"] += 1
                            mentions[ticker]["karma"] += max(comment.score, 0)
                except Exception:
                    pass

        except Exception as e:
            logger.error("Error scanning r/%s: %s", sub_name, e)

    if not mentions:
        return {}

    max_count = max(v["count"] for v in mentions.values()) or 1
    result = {}
    for ticker, data in mentions.items():
        if data["count"] < 2:
            continue
        result[ticker] = {
            "mentions":  data["count"],
            "karma":     data["karma"],
            "score":     round(min(data["count"] / max_count, 1.0), 4),
            "top_posts": data["posts"],
        }

    logger.info("Reddit scan: %d tickers found across %s", len(result), config.REDDIT_SUBREDDITS)
    return result
