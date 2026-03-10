"""
analysis/sentiment.py
-----------------------
Claude-powered sentiment scoring for arbitrary text (headlines, posts, etc.).
Used by news_scanner and claude_analyst.
"""

import json
import logging

import anthropic
import config

logger = logging.getLogger(__name__)

_PROMPT = """Analyze the sentiment of the following texts regarding {ticker} as a stock investment.

Texts:
{texts}

Respond with ONLY a JSON object:
{{
  "score": <float -1.0 (very bearish) to 1.0 (very bullish)>,
  "label": "<bearish|neutral|bullish>",
  "key_themes": ["<theme1>", "<theme2>"],
  "event_risk": <true if mentions upcoming earnings/FDA/regulatory event in next 5 days>,
  "event_description": "<description if event_risk else empty>"
}}"""


def score_sentiment(texts: list, ticker: str = "the stock") -> dict:
    """
    Score sentiment of a list of text snippets.

    Returns:
    {
      "score": float,        # -1.0 to +1.0
      "label": str,          # bearish | neutral | bullish
      "key_themes": list,
      "event_risk": bool,
      "event_description": str
    }
    """
    default = {
        "score": 0.0, "label": "neutral",
        "key_themes": [], "event_risk": False, "event_description": "",
    }

    if not texts or not config.ANTHROPIC_API_KEY:
        return default

    combined = "\n".join(f"- {t}" for t in texts[:10])
    prompt   = _PROMPT.format(ticker=ticker, texts=combined)

    try:
        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        resp   = client.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=300,
            messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
    except Exception as e:
        logger.error("Sentiment scoring failed for %s: %s", ticker, e)
        return default
