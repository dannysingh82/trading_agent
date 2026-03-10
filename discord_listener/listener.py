"""
discord_listener/listener.py
-----------------------------
Discord bot that monitors configured channels for stock trade signals.
Extracts ticker symbols and saves them to the signals table.

Attachment support:
  - .txt / .md / .csv  — decoded as UTF-8 text
  - .pdf               — text extracted with pdfplumber (first 20 pages max)
"""

import io
import re
import logging
import threading
from typing import Optional

import aiohttp
import discord
import pdfplumber
from database import db
import config

logger = logging.getLogger(__name__)

# Match $AAPL cashtags
CASHTAG_RE = re.compile(r'\$([A-Z]{1,5})\b')
# Match "BUY TSLA", "LONG NVDA", "calls on AAPL", etc.
ACTION_RE  = re.compile(r'\b(?:BUY|SELL|LONG|SHORT|CALLS?\s+ON|PUTS?\s+ON|BULLISH\s+ON|BEARISH\s+ON)\s+([A-Z]{1,5})\b', re.IGNORECASE)

# Words that match ticker patterns but are not tickers
BLACKLIST = {
    'A', 'I', 'AM', 'AN', 'AS', 'AT', 'BE', 'BY', 'DD', 'DO', 'GO',
    'IF', 'IN', 'IS', 'IT', 'ME', 'MY', 'NO', 'OF', 'OK', 'ON', 'OR',
    'SO', 'TO', 'UP', 'US', 'WE',
    'AND', 'ARE', 'BUT', 'FOR', 'GET', 'GOT', 'HAD', 'HAS', 'HIM',
    'HIS', 'HOW', 'ITS', 'NOT', 'NOW', 'OUR', 'OUT', 'THE', 'TOO',
    'WAS', 'WHO', 'WHY', 'YOU',
    # Finance/WSB slang that looks like tickers
    'ATH', 'ATL', 'CEO', 'CFO', 'COO', 'CTO', 'CPI', 'DCA', 'ETF',
    'FDA', 'FED', 'GDP', 'IMO', 'IPO', 'IRA', 'OTC', 'SEC', 'TA',
    'USD', 'WSB', 'YOY', 'QOQ', 'EPS', 'PE', 'FOMO', 'YOLO', 'HODL',
    'TLDR', 'FWIW', 'LMAO', 'IIRC', 'AFAIK', 'IMHO',
}


TEXT_EXTENSIONS = {".txt", ".md", ".csv"}
PDF_EXTENSION   = ".pdf"
MAX_PDF_PAGES   = 20
MAX_ATTACH_BYTES = 5 * 1024 * 1024  # 5 MB safety cap


async def _extract_attachment_text(attachment: discord.Attachment) -> Optional[str]:
    """Download an attachment and return its text content, or None if unsupported."""
    name = attachment.filename.lower()
    ext  = "." + name.rsplit(".", 1)[-1] if "." in name else ""

    if ext not in TEXT_EXTENSIONS and ext != PDF_EXTENSION:
        return None
    if attachment.size > MAX_ATTACH_BYTES:
        logger.warning("Attachment %s too large (%d bytes) — skipping", attachment.filename, attachment.size)
        return None

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(attachment.url) as resp:
                if resp.status != 200:
                    logger.warning("Failed to download attachment %s (HTTP %d)", attachment.filename, resp.status)
                    return None
                raw = await resp.read()
    except Exception as e:
        logger.error("Error downloading attachment %s: %s", attachment.filename, e)
        return None

    if ext == PDF_EXTENSION:
        try:
            with pdfplumber.open(io.BytesIO(raw)) as pdf:
                pages = pdf.pages[:MAX_PDF_PAGES]
                return "\n".join(p.extract_text() or "" for p in pages)
        except Exception as e:
            logger.error("PDF parse error for %s: %s", attachment.filename, e)
            return None
    else:
        try:
            return raw.decode("utf-8", errors="replace")
        except Exception as e:
            logger.error("Text decode error for %s: %s", attachment.filename, e)
            return None


def extract_tickers(text: str) -> list:
    """Return unique ticker symbols found in a message."""
    tickers = set()
    for m in CASHTAG_RE.finditer(text):
        t = m.group(1).upper()
        if t not in BLACKLIST and 2 <= len(t) <= 5:
            tickers.add(t)
    for m in ACTION_RE.finditer(text.upper()):
        t = m.group(1).upper()
        if t not in BLACKLIST and 2 <= len(t) <= 5:
            tickers.add(t)
    return list(tickers)


class TradingSignalBot(discord.Client):
    async def on_ready(self):
        logger.info("Discord bot connected as %s", self.user)
        if config.DISCORD_CHANNEL_IDS:
            logger.info("Monitoring channel IDs: %s", config.DISCORD_CHANNEL_IDS)
        else:
            logger.info("No channel filter — monitoring ALL channels")

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if config.DISCORD_CHANNEL_IDS and message.channel.id not in config.DISCORD_CHANNEL_IDS:
            return

        # Combine message text with any supported attachment text
        combined_text = message.content
        for attachment in message.attachments:
            attach_text = await _extract_attachment_text(attachment)
            if attach_text:
                logger.info(
                    "Parsed attachment %s (%d chars) from %s",
                    attachment.filename, len(attach_text), message.author.display_name,
                )
                combined_text += "\n" + attach_text

        tickers = extract_tickers(combined_text)
        for ticker in tickers:
            raw = (
                f"[#{message.channel.name}] {message.author.display_name}: "
                f"{message.content[:400]}"
            )
            if message.attachments:
                attach_names = ", ".join(a.filename for a in message.attachments)
                raw += f" [attachments: {attach_names}]"
            signal_id = db.insert_signal(ticker, "discord", raw, score=0.85)
            logger.info("Discord signal #%s: $%s | %s", signal_id, ticker, message.content[:60])

    async def on_error(self, event, *args, **kwargs):
        logger.exception("Discord error in event: %s", event)


def run_discord_bot() -> None:
    """Start the Discord bot. Blocking — intended to run in a background thread."""
    if not config.DISCORD_BOT_TOKEN:
        logger.warning("DISCORD_BOT_TOKEN not set — Discord listener disabled")
        return

    intents = discord.Intents.default()
    intents.message_content = True  # Enable in Discord Dev Portal → Bot → Message Content Intent

    client = TradingSignalBot(intents=intents)
    try:
        logger.info("Starting Discord bot…")
        client.run(config.DISCORD_BOT_TOKEN, log_handler=None)
    except discord.LoginFailure:
        logger.error("Invalid Discord token — check DISCORD_BOT_TOKEN in .env")
    except Exception:
        logger.exception("Discord bot crashed")


def start_discord_listener() -> threading.Thread:
    """Launch Discord bot in a daemon thread. Returns immediately."""
    t = threading.Thread(target=run_discord_bot, name="discord-listener", daemon=True)
    t.start()
    return t
