"""Publish report photos to Telegram (python-telegram-bot v20+, async API)."""

import asyncio
import logging

from telegram import Bot

# httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)


async def _send_photo(bot_token, chat_id, photo_path, caption):
    async with Bot(token=bot_token) as bot:
        with open(photo_path, "rb") as photo:
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                read_timeout=20,
                write_timeout=20,
            )


def send_photo(bot_token, chat_id, photo_path, caption):
    """Send a photo with a caption to a Telegram chat. Raises telegram.error.TelegramError on failure."""
    asyncio.run(_send_photo(bot_token, chat_id, photo_path, caption))
