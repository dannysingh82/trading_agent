# AI Trading Agent

An automated stock trading agent that monitors social signals, runs comprehensive technical and fundamental analysis, and manages a paper trading portfolio via Alpaca.

## Quick Start

```bash
# 1. Copy and fill in your API keys
cp .env.example .env

# 2. Install dependencies
pip install -r requirements.txt

# 3. Verify everything is set up
python test_imports.py

# 4. Start the agent (scheduled mode)
python main.py

# 5. Run one full cycle immediately (for testing)
python main.py --test
```

## Emergency Stop

```bash
python main.py --halt
# or:
touch HALT.txt
```

Delete `HALT.txt` to resume trading.

## Components

| Module | Purpose |
|---|---|
| `config.py` | Loads `.env`, exposes all settings as typed constants |
| `database/db.py` | SQLite schema and all DB helper functions |
| `discord_listener/listener.py` | Discord bot — detects ticker signals in channels |
| `social_scanner/` | Reddit, Google Trends, News, Twitter scanners + aggregator |
| `analysis/technical.py` | Full technical analysis across 3 timeframes |
| `analysis/fundamental.py` | FMP-based fundamental scoring (0–100) + quality gates |
| `analysis/claude_analyst.py` | Claude reasoning engine — produces final trade recommendation |
| `portfolio/portfolio.py` | Portfolio state (cash, positions, P&L) |
| `portfolio/risk.py` | Position sizing, circuit breakers |
| `execution/alpaca_trader.py` | Paper trade execution via Alpaca API |
| `notifications/notifier.py` | Email / Telegram alerts |
| `scheduler/jobs.py` | APScheduler daily job schedule |
| `reports/reporter.py` | Daily and weekly performance reports |

## Build Stages

The system is built in 10 stages. Tell Claude Code `"Build Stage X"` to proceed.

1. **Stage 1** — Project scaffold ✅
2. **Stage 2** — Discord listener
3. **Stage 3** — Social scanner
4. **Stage 4** — Technical analysis
5. **Stage 5** — Fundamental analysis
6. **Stage 6** — Portfolio & risk management
7. **Stage 7** — Alpaca paper trading execution
8. **Stage 8** — Notifications
9. **Stage 9** — Scheduler
10. **Stage 10** — Integration & full test

## Portfolio Rules

- Starting cash: $2,000
- Max position size: 10% of portfolio
- Cash reserve: minimum 25% always held
- Stop-loss: 2× ATR below entry
- Minimum reward:risk = 2:1
- Daily loss limit: 5% (halts new trades)
- Max 2 positions per sector

## Trading Mode

Set `APPROVAL_MODE=true` in `.env` (default) to require manual approval before every trade. Set to `false` to enable fully automated trading once you trust the system.
