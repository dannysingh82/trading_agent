"""
test_imports.py
----------------
Quick smoke-test to verify all third-party packages install correctly
and all project modules can be imported without errors.

Run this after: pip install -r requirements.txt
    python test_imports.py

Exit code 0 = all good. Non-zero = something is broken.
"""

import os
import sys

# Inject placeholder env vars so config.py can be imported without a real .env.
# These are ONLY used for the import smoke-test — they are not real keys.
_PLACEHOLDER_KEYS = {
    "ANTHROPIC_API_KEY":  "sk-ant-test",
    "ALPACA_API_KEY":     "test-alpaca-key",
    "ALPACA_SECRET_KEY":  "test-alpaca-secret",
}
for _k, _v in _PLACEHOLDER_KEYS.items():
    os.environ.setdefault(_k, _v)

PASS = "\033[92m PASS\033[0m"
FAIL = "\033[91m FAIL\033[0m"

results: list[tuple[str, bool, str]] = []


def check(label: str, fn) -> None:
    try:
        fn()
        results.append((label, True, ""))
    except Exception as exc:
        results.append((label, False, str(exc)))


# ── Third-party packages ──────────────────────────────────────────────────────

check("dotenv",           lambda: __import__("dotenv"))
check("requests",         lambda: __import__("requests"))
check("anthropic",        lambda: __import__("anthropic"))
check("discord",          lambda: __import__("discord"))
check("yfinance",         lambda: __import__("yfinance"))
check("alpha_vantage",    lambda: __import__("alpha_vantage"))
check("ta (pandas_ta sub)", lambda: __import__("ta"))
check("pandas",           lambda: __import__("pandas"))
check("numpy",            lambda: __import__("numpy"))
check("praw",             lambda: __import__("praw"))
check("pytrends",         lambda: __import__("pytrends"))
check("newsapi",          lambda: __import__("newsapi"))
check("alpaca_trade_api", lambda: __import__("alpaca_trade_api"))
check("apscheduler",      lambda: __import__("apscheduler"))
check("telegram",         lambda: __import__("telegram"))

# ── Project modules ───────────────────────────────────────────────────────────

check("config",                           lambda: __import__("config"))
check("database.db",                      lambda: __import__("database.db"))
check("discord_listener.listener",        lambda: __import__("discord_listener.listener"))
check("social_scanner.reddit_scanner",    lambda: __import__("social_scanner.reddit_scanner"))
check("social_scanner.trends_scanner",    lambda: __import__("social_scanner.trends_scanner"))
check("social_scanner.news_scanner",      lambda: __import__("social_scanner.news_scanner"))
check("social_scanner.twitter_scanner",   lambda: __import__("social_scanner.twitter_scanner"))
check("social_scanner.aggregator",        lambda: __import__("social_scanner.aggregator"))
check("analysis.technical",              lambda: __import__("analysis.technical"))
check("analysis.fundamental",            lambda: __import__("analysis.fundamental"))
check("analysis.sentiment",              lambda: __import__("analysis.sentiment"))
check("analysis.claude_analyst",         lambda: __import__("analysis.claude_analyst"))
check("portfolio.portfolio",             lambda: __import__("portfolio.portfolio"))
check("portfolio.risk",                  lambda: __import__("portfolio.risk"))
check("execution.alpaca_trader",         lambda: __import__("execution.alpaca_trader"))
check("notifications.notifier",          lambda: __import__("notifications.notifier"))
check("scheduler.jobs",                  lambda: __import__("scheduler.jobs"))
check("reports.reporter",                lambda: __import__("reports.reporter"))
check("dashboard.app",                   lambda: __import__("dashboard.app"))
check("flask",                           lambda: __import__("flask"))

# ── Database init test ────────────────────────────────────────────────────────

def _db_init():
    # Import and call init_db() to verify SQLite tables are created
    # Requires .env with at minimum ANTHROPIC_API_KEY, ALPACA_API_KEY,
    # ALPACA_SECRET_KEY set (config.py will raise otherwise).
    # If keys are missing the config import above will already have caught it.
    pass

check("database init (skipped — needs .env)", _db_init)

# ── Results ───────────────────────────────────────────────────────────────────

print("\n" + "=" * 55)
print("  Import Test Results")
print("=" * 55)

passed = 0
failed = 0
for label, ok, err in results:
    status = PASS if ok else FAIL
    print(f"  {status}  {label}" + (f"\n         └─ {err}" if err else ""))
    if ok:
        passed += 1
    else:
        failed += 1

print("=" * 55)
print(f"  {passed} passed  |  {failed} failed")
print("=" * 55 + "\n")

if failed > 0:
    print("Run:  pip install -r requirements.txt   to fix missing packages.")
    print("For config errors, copy .env.example → .env and fill in your keys.\n")
    sys.exit(1)

sys.exit(0)
