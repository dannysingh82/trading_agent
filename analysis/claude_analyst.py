"""
analysis/claude_analyst.py
----------------------------
Main Claude reasoning engine. Combines technical + fundamental + social data
into a single composite trade recommendation.

Composite confidence score:
    technical    × 0.40
    fundamental  × 0.35
    social       × 0.25
"""

import json
import logging

import anthropic
import config
from typing import Optional
from analysis.technical    import analyse_technicals
from analysis.fundamental  import analyse_fundamentals

logger = logging.getLogger(__name__)

_TECHNICAL_PROMPT = """\
You are an expert technical analyst. Analyze the following indicator data for {ticker} \
(current price: ${price}).

WEEKLY INDICATORS:
{weekly}

DAILY INDICATORS:
{daily}

4-HOUR INDICATORS:
{h4}

PIVOT POINTS: {pivots}
FIBONACCI LEVELS: {fib}
VWAP: {vwap}

Respond with ONLY a JSON object (no markdown, no extra text):
{{
  "trend_assessment": "<bullish|bearish|neutral>",
  "trend_strength": "<strong|moderate|weak>",
  "trend_reasoning": "<2 sentences explaining the trend>",
  "key_support": <nearest support price as float>,
  "key_resistance": <nearest resistance price as float>,
  "momentum_assessment": "<bullish|bearish|neutral>",
  "volume_confirmed": <true|false>,
  "volume_reasoning": "<1 sentence>",
  "entry_score": <integer 0-100>,
  "entry_price_low": <float>,
  "entry_price_high": <float>,
  "stop_loss": <float — justify based on ATR/support>,
  "stop_loss_reasoning": "<1 sentence>",
  "take_profit": <float — must achieve at least 2:1 reward:risk>,
  "reward_risk_ratio": <float>,
  "timeframe_agreement": "<all|majority|mixed|conflicting>",
  "key_risks": ["<risk1>", "<risk2>", "<risk3>"],
  "plain_english_summary": "<3-4 sentences for a non-technical trader>"
}}"""


def _fmt(ind: dict) -> str:
    """Format an indicator dict as indented key: value lines."""
    if not ind:
        return "  No data"
    return "\n".join(
        f"  {k}: {v}" for k, v in ind.items()
        if v is not None and k != "price"
    )


def _call_claude(prompt: str, max_tokens: int = 1000) -> dict:
    """Call Claude and return parsed JSON, or {"error": ...} on failure."""
    try:
        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        resp   = client.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text.strip())
    except Exception as e:
        logger.error("Claude API call failed: %s", e)
        return {"error": str(e)}


def analyse_ticker(ticker: str, social_data: Optional[dict] = None) -> dict:
    """
    Full analysis pipeline for one ticker.

    Args:
        ticker:      Stock symbol e.g. "AAPL"
        social_data: Dict from aggregator.run_social_scan() for this ticker
                     (optional — used to include social score in composite)

    Returns a structured dict:
    {
      "ticker": str,
      "current_price": float,
      "confidence_score": float,       # 0-100 composite
      "technical_score": float,
      "fundamental_score": float,
      "social_score": float,
      "passed_quality_gate": bool,
      "quality_gate_reason": str,
      "technical_analysis": dict,      # Claude's technical JSON
      "fundamental_analysis": dict,    # scored dimensions
      "trade_signal": str,             # "buy" | "hold" | "skip"
      "entry_price_low": float,
      "entry_price_high": float,
      "stop_loss": float,
      "take_profit": float,
      "reward_risk_ratio": float,
      "plain_english_summary": str,
      "key_risks": list,
    }
    """
    logger.info("Full analysis: %s", ticker)

    # ── Technical ─────────────────────────────────────────────────────────────
    raw = analyse_technicals(ticker)
    if not raw.get("current_price"):
        return {"ticker": ticker, "error": "No price data available", "trade_signal": "skip"}

    price = raw["current_price"]
    ind   = raw["indicators"]

    tech_prompt = _TECHNICAL_PROMPT.format(
        ticker=ticker, price=price,
        weekly=_fmt(ind.get("weekly", {})),
        daily =_fmt(ind.get("daily",  {})),
        h4    =_fmt(ind.get("4h",     {})),
        pivots=json.dumps(raw.get("pivot_points", {})),
        fib   =json.dumps(raw.get("fibonacci",    {})),
        vwap  =raw.get("vwap", "N/A"),
    )
    tech_claude = _call_claude(tech_prompt, max_tokens=1000)
    tech_score  = float(tech_claude.get("entry_score", 50)) if "error" not in tech_claude else 50.0

    # ── Fundamental ───────────────────────────────────────────────────────────
    fund = analyse_fundamentals(ticker)
    fund_score = float(fund.get("total_score", 50))

    # Quality gate — if fails, skip
    if not fund.get("passed_quality_gate", True):
        return {
            "ticker":               ticker,
            "current_price":        price,
            "trade_signal":         "skip",
            "passed_quality_gate":  False,
            "quality_gate_reason":  fund.get("quality_gate_reason", ""),
            "technical_analysis":   tech_claude,
            "fundamental_analysis": fund,
            "confidence_score":     0,
        }

    # ── Social ────────────────────────────────────────────────────────────────
    soc_score = 0.0
    if social_data:
        raw_soc   = social_data.get("combined_score", 0.0)
        soc_score = raw_soc * 100  # normalise 0-1 → 0-100

    # ── Composite confidence ──────────────────────────────────────────────────
    confidence = (
        tech_score  * 0.40 +
        fund_score  * 0.35 +
        soc_score   * 0.25
    )

    # ── Trade signal ──────────────────────────────────────────────────────────
    if confidence >= config.MIN_CONFIDENCE_TO_TRADE:
        rr = tech_claude.get("reward_risk_ratio", 0)
        signal = "buy" if (rr or 0) >= config.MIN_REWARD_RISK_RATIO else "hold"
    else:
        signal = "skip"

    return {
        "ticker":               ticker,
        "current_price":        price,
        "confidence_score":     round(confidence, 1),
        "technical_score":      round(tech_score, 1),
        "fundamental_score":    round(fund_score, 1),
        "social_score":         round(soc_score, 1),
        "passed_quality_gate":  True,
        "quality_gate_reason":  "",
        "technical_analysis":   tech_claude,
        "fundamental_analysis": fund,
        "trade_signal":         signal,
        "entry_price_low":      tech_claude.get("entry_price_low"),
        "entry_price_high":     tech_claude.get("entry_price_high"),
        "stop_loss":            tech_claude.get("stop_loss"),
        "take_profit":          tech_claude.get("take_profit"),
        "reward_risk_ratio":    tech_claude.get("reward_risk_ratio"),
        "plain_english_summary": tech_claude.get("plain_english_summary", ""),
        "key_risks":            tech_claude.get("key_risks", []),
        "sector":               fund.get("profile", {}).get("sector", ""),
    }


def generate_trade_reasoning(analysis: dict) -> str:
    """Plain-English 3-5 sentence summary for notifications."""
    ca   = analysis.get("technical_analysis", {})
    fa   = analysis.get("fundamental_analysis", {})
    ticker = analysis.get("ticker", "UNKNOWN")
    price  = analysis.get("current_price", "N/A")
    conf   = analysis.get("confidence_score", 0)
    stop   = analysis.get("stop_loss", "N/A")
    target = analysis.get("take_profit", "N/A")
    rr     = analysis.get("reward_risk_ratio", "N/A")

    summary = ca.get("plain_english_summary", "Technical analysis complete.")
    fund_note = (
        f" Fundamentals score {fa.get('total_score', 0):.0f}/100"
        f" ({fa.get('profile', {}).get('sector', 'unknown sector')})."
        if fa and "error" not in fa else ""
    )

    return (
        f"${ticker} @ ${price}. {summary}{fund_note} "
        f"Stop: ${stop} | Target: ${target} | R:R {rr} | Confidence: {conf:.0f}/100."
    )
