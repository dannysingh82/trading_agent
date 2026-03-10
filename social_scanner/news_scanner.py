"""
social_scanner/news_scanner.py
--------------------------------
NewsAPI headline fetcher + Claude sentiment scorer.
Flags event risk (earnings, FDA decisions) that disqualify tickers from trading.
"""

import json
import logging
from datetime import datetime, timezone, timedelta

import anthropic
from newsapi import NewsApiClient
import config

logger = logging.getLogger(__name__)

_SENTIMENT_PROMPT = """You are a financial news analyst. Analyze these recent headlines for {ticker}.

Headlines:
{headlines}

Respond with ONLY a JSON object:
{{
  "score": <float -1.0 (very bearish) to 1.0 (very bullish)>,
  "label": "<bearish|neutral|bullish>",
  "summary": "<one sentence summary>",
  "event_risk": <true if earnings report, FDA decision, or major regulatory event within 5 days>,
  "event_description": "<describe event if event_risk is true, else empty string>"
}}"""


def fetch_news(ticker: str, days_back: int = 2) -> list:
    """Fetch recent headlines for a ticker from NewsAPI."""
    if not config.NEWS_API_KEY:
        return []
    try:
        client  = NewsApiClient(api_key=config.NEWS_API_KEY)
        from_dt = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%d")
        resp = client.get_everything(
            q=ticker, from_param=from_dt, language="en",
            sort_by="relevancy", page_size=10,
        )
        return resp.get("articles", [])
    except Exception as e:
        logger.error("NewsAPI fetch failed for %s: %s", ticker, e)
        return []


def score_news_sentiment(ticker: str, articles: list) -> dict:
    """Use Claude to score sentiment for a list of articles."""
    default = {"score": 0.0, "label": "neutral", "summary": "No data.", "event_risk": False, "event_description": ""}

    if not articles:
        return default
    if not config.ANTHROPIC_API_KEY:
        logger.warning("Anthropic key not set — returning neutral sentiment")
        return default

    headlines = "\n".join(
        f"- {a.get('title', '')} ({a.get('source', {}).get('name', '')})"
        for a in articles[:8]
    )
    prompt = _SENTIMENT_PROMPT.format(ticker=ticker, headlines=headlines)

    try:
        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        resp   = client.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=300,
            messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        # Strip markdown fences if present
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
    except Exception as e:
        logger.error("Claude sentiment scoring failed for %s: %s", ticker, e)
        return default


def scan_news(tickers: list) -> dict:
    """
    Scan news for a list of tickers.
    Returns: { "AAPL": {"score": 0.7, "label": "bullish", "event_risk": False, ...} }
    """
    results = {}
    for ticker in tickers:
        articles  = fetch_news(ticker)
        sentiment = score_news_sentiment(ticker, articles)
        results[ticker] = sentiment
        logger.info(
            "News %s: %s (%.2f)%s",
            ticker, sentiment["label"], sentiment["score"],
            " ⚠ EVENT RISK" if sentiment.get("event_risk") else "",
        )
    return results
