"""
analysis/fundamental.py
-------------------------
Fundamental analysis via Financial Modeling Prep API.

Scoring (max 100):
  Valuation     0-25  — P/E, P/B, EV/EBITDA, PEG
  Growth        0-25  — Revenue YoY/QoQ, EPS growth
  Health        0-25  — Debt/Equity, Current ratio, FCF, Interest coverage
  Profitability 0-25  — Gross margin, Op margin, ROE, ROIC

Quality Gates (any failure → trade skipped):
  - Market cap > $2B
  - Avg daily volume > 1M shares
  - No earnings within next 5 trading days
"""

import logging
from datetime import datetime, timezone, timedelta

import requests
import config

logger = logging.getLogger(__name__)


# ── FMP helper ────────────────────────────────────────────────────────────────

def _get(path: str):
    sep = "&" if "?" in path else "?"
    url = f"{config.FMP_BASE_URL}/{path}{sep}apikey={config.FMP_API_KEY}"
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error("FMP request failed (%s): %s", path, e)
        return None


# ── Scoring functions ─────────────────────────────────────────────────────────

def _score_valuation(ratios: dict) -> tuple:
    score, notes = 12, []

    pe = ratios.get("priceToEarningsRatioTTM")
    if pe is not None:
        if   pe < 0:    score -= 3; notes.append(f"P/E {pe:.1f} (negative earnings)")
        elif pe < 15:   score += 4; notes.append(f"P/E {pe:.1f} (value)")
        elif pe < 25:   score += 2; notes.append(f"P/E {pe:.1f} (fair)")
        elif pe < 40:   score -= 1; notes.append(f"P/E {pe:.1f} (elevated)")
        else:           score -= 4; notes.append(f"P/E {pe:.1f} (expensive)")

    pb = ratios.get("priceToBookRatioTTM")
    if pb is not None:
        if   0 < pb < 1.5: score += 3; notes.append(f"P/B {pb:.1f} (below book)")
        elif pb < 3:        score += 1
        elif pb > 5:        score -= 2; notes.append(f"P/B {pb:.1f} (pricey)")

    ev_eb = ratios.get("enterpriseValueMultipleTTM")
    if ev_eb and ev_eb > 0:
        if   ev_eb < 10: score += 3; notes.append(f"EV/EBITDA {ev_eb:.1f} (cheap)")
        elif ev_eb > 25: score -= 2; notes.append(f"EV/EBITDA {ev_eb:.1f} (expensive)")

    peg = ratios.get("priceToEarningsGrowthRatioTTM")
    if peg is not None:
        if   0 < peg < 1: score += 3; notes.append(f"PEG {peg:.2f} (undervalued growth)")
        elif peg < 2:      score += 1
        elif peg > 3:      score -= 2

    return max(0, min(25, score)), notes


def _score_growth(growth: dict) -> tuple:
    score, notes = 12, []

    rev = growth.get("revenueGrowth")
    if rev is not None:
        if   rev > 0.20: score += 5; notes.append(f"Revenue +{rev*100:.1f}% YoY (strong)")
        elif rev > 0.10: score += 3; notes.append(f"Revenue +{rev*100:.1f}% YoY")
        elif rev > 0:    score += 1
        else:            score -= 3; notes.append(f"Revenue {rev*100:.1f}% YoY (declining)")

    eps = growth.get("epsgrowth") or growth.get("epsGrowth")
    if eps is not None:
        if   eps > 0.20: score += 4; notes.append(f"EPS +{eps*100:.1f}%")
        elif eps > 0.10: score += 2
        elif eps < 0:    score -= 2; notes.append(f"EPS {eps*100:.1f}% (negative)")

    rev_q = growth.get("revenueGrowthQuarterlyYoy") or growth.get("revenueGrowthYoy")
    if rev_q and rev_q > 0.15:
        score += 2; notes.append(f"QoQ growth {rev_q*100:.1f}%")

    return max(0, min(25, score)), notes


def _score_health(ratios: dict) -> tuple:
    score, notes = 12, []

    de = ratios.get("debtToEquityRatioTTM")
    if de is not None:
        if   de < 0.5: score += 4; notes.append(f"D/E {de:.2f} (low debt)")
        elif de < 1.0: score += 2
        elif de < 2.0: score -= 1
        else:          score -= 4; notes.append(f"D/E {de:.2f} (high debt)")

    cr = ratios.get("currentRatioTTM")
    if cr is not None:
        if   cr > 2.0: score += 3; notes.append(f"Current ratio {cr:.1f} (healthy)")
        elif cr > 1.5: score += 2
        elif cr < 1.0: score -= 3; notes.append(f"Current ratio {cr:.1f} (liquidity risk)")

    fcf = ratios.get("freeCashFlowPerShareTTM")
    if fcf is not None:
        if   fcf > 0: score += 3; notes.append("Positive FCF")
        else:         score -= 2; notes.append("Negative FCF")

    ic = ratios.get("interestCoverageRatioTTM")
    if ic is not None:
        if   ic > 5:  score += 3
        elif ic < 2:  score -= 3; notes.append(f"Weak interest coverage {ic:.1f}×")

    return max(0, min(25, score)), notes


def _score_profitability(ratios: dict) -> tuple:
    score, notes = 12, []

    gm = ratios.get("grossProfitMarginTTM")
    if gm is not None:
        if   gm > 0.50: score += 4; notes.append(f"Gross margin {gm*100:.0f}% (high)")
        elif gm > 0.30: score += 2
        elif gm < 0.15: score -= 2

    om = ratios.get("operatingProfitMarginTTM")
    if om is not None:
        if   om > 0.20: score += 3; notes.append(f"Op margin {om*100:.0f}%")
        elif om > 0.10: score += 1
        elif om < 0:    score -= 3; notes.append("Operating at a loss")

    roe = ratios.get("returnOnEquityTTM")
    if roe is not None:
        if   roe > 0.20: score += 3; notes.append(f"ROE {roe*100:.0f}%")
        elif roe > 0.10: score += 1
        elif roe < 0:    score -= 2

    roic = ratios.get("returnOnInvestedCapitalTTM") or ratios.get("returnOnCapitalEmployedTTM")
    if roic is not None:
        if   roic > 0.15: score += 3
        elif roic < 0:    score -= 2

    return max(0, min(25, score)), notes


# ── Quality gates ─────────────────────────────────────────────────────────────

def _check_quality_gates(profile: dict, ticker: str) -> tuple:
    """Returns (passed: bool, reason: str)."""
    mktcap = profile.get("marketCap", 0) or 0
    volume = profile.get("averageVolume", 0) or 0

    if mktcap < config.MIN_MARKET_CAP:
        return False, f"Market cap ${mktcap/1e9:.2f}B < minimum ${config.MIN_MARKET_CAP/1e9:.0f}B"

    if volume < config.MIN_AVG_DAILY_VOLUME:
        return False, f"Avg volume {volume:,} < minimum {config.MIN_AVG_DAILY_VOLUME:,}"

    # Earnings blackout
    data = _get(f"earnings?symbol={ticker}&limit=5")
    if data:
        now     = datetime.now(timezone.utc)
        cutoff  = now + timedelta(days=config.EARNINGS_BLACKOUT_DAYS)
        for ev in data:
            try:
                dt = datetime.strptime(ev.get("date", ""), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                if now <= dt <= cutoff:
                    days_away = (dt - now).days
                    return False, f"Earnings in {days_away}d ({ev['date']}) — blackout period"
            except Exception:
                pass

    return True, ""


# ── Public API ────────────────────────────────────────────────────────────────

def analyse_fundamentals(ticker: str) -> dict:
    """
    Full fundamental analysis for a ticker.

    Returns:
    {
      "ticker": str,
      "total_score": float,       # 0-100
      "valuation_score": float,
      "growth_score": float,
      "health_score": float,
      "profitability_score": float,
      "passed_quality_gate": bool,
      "quality_gate_reason": str,
      "valuation_notes": list,
      "growth_notes": list,
      "health_notes": list,
      "profitability_notes": list,
      "bonus_flags": list,
      "profile": { name, sector, industry, market_cap, avg_volume }
    }
    """
    logger.info("Fundamental analysis: %s", ticker)

    if not config.FMP_API_KEY:
        logger.warning("FMP_API_KEY not set — returning neutral fundamental score")
        return {
            "ticker": ticker, "total_score": 50,
            "passed_quality_gate": True, "quality_gate_reason": "",
            "error": "FMP API key not configured",
        }

    # Fetch data
    profile_raw = _get(f"profile?symbol={ticker}")
    ratios_raw  = _get(f"ratios-ttm?symbol={ticker}")
    key_met_raw = _get(f"key-metrics-ttm?symbol={ticker}")
    growth_raw  = _get(f"financial-growth?symbol={ticker}&limit=1")

    profile  = (profile_raw  or [{}])[0]
    ratios   = (ratios_raw   or [{}])[0]
    key_met  = (key_met_raw  or [{}])[0]
    growth   = (growth_raw   or [{}])[0]
    # Merge key-metrics into ratios so scoring functions find ROE/ROIC
    ratios   = {**ratios, **key_met}

    # Quality gates
    passed, gate_reason = _check_quality_gates(profile, ticker)

    # Score dimensions
    val_s,  val_n  = _score_valuation(ratios)
    grw_s,  grw_n  = _score_growth(growth)
    hlt_s,  hlt_n  = _score_health(ratios)
    prof_s, prof_n = _score_profitability(ratios)

    total = val_s + grw_s + hlt_s + prof_s

    # Bonus flags (informational only)
    flags = []
    div_yield = ratios.get("dividendYieldTTM") or ratios.get("dividendYieldPercentageTTM", 0) or 0
    if div_yield > 0.03:
        flags.append(f"Dividend yield {div_yield*100:.1f}%")
    if profile.get("isEtf") or profile.get("isFund"):
        flags.append("ETF — consider skipping")

    result = {
        "ticker":              ticker,
        "total_score":         total,
        "valuation_score":     val_s,
        "growth_score":        grw_s,
        "health_score":        hlt_s,
        "profitability_score": prof_s,
        "passed_quality_gate": passed,
        "quality_gate_reason": gate_reason,
        "valuation_notes":     val_n,
        "growth_notes":        grw_n,
        "health_notes":        hlt_n,
        "profitability_notes": prof_n,
        "bonus_flags":         flags,
        "profile": {
            "name":       profile.get("companyName"),
            "sector":     profile.get("sector"),
            "industry":   profile.get("industry"),
            "market_cap": profile.get("marketCap"),
            "avg_volume": profile.get("averageVolume"),
        },
    }

    logger.info(
        "Fundamentals %s: score=%d/100, gate=%s%s",
        ticker, total, "PASS" if passed else "FAIL",
        f" ({gate_reason})" if not passed else "",
    )
    return result
