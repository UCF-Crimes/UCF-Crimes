"""Send messages and photos through the Telegram Bot API.

Plain HTTPS calls with ``requests``; no bot framework or event loop.

    client = TelegramClient(bot_token)
    client.send_photo(chat_id, "map.png", caption="Hello")
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

API_URL = "https://api.telegram.org"
# (connect, read) seconds. The read timeout limits each wait for data, not the whole response.
REQUEST_TIMEOUT = (10, 30)
MAX_ATTEMPTS = 3
RETRY_DELAY = 5
MAX_RETRY_AFTER = 60
MAX_MESSAGE_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024


class TelegramError(Exception):
    """A Bot API call failed. The message never contains the bot token."""

    def __init__(self, message: str, *, error_code: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.error_code = error_code
        self.retry_after = retry_after


class TelegramClient:
    """Minimal Telegram Bot API client.

    Bounded by design: every request has a timeout, each call is tried at most
    ``MAX_ATTEMPTS`` times and no wait exceeds ``MAX_RETRY_AFTER`` seconds.
    """

    def __init__(
        self,
        bot_token: str,
        *,
        session: requests.Session | None = None,
        timeout: float | tuple[float, float] = REQUEST_TIMEOUT,
    ):
        self._base_url = f"{API_URL}/bot{bot_token}"
        self._session = session or requests.Session()
        self._timeout = timeout

    def __repr__(self) -> str:
        return "TelegramClient(<redacted>)"

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> TelegramClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def get_me(self) -> dict:
        """Return the bot's own user record; a cheap way to check the token."""
        return self._call("getMe")

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str | None = None,
        disable_notification: bool = False,
        disable_link_preview: bool = False,
    ) -> int:
        """Send a text message. Returns the new message ID."""
        if len(text) > MAX_MESSAGE_LENGTH:
            raise ValueError(f"Message is {len(text)} characters; Telegram allows {MAX_MESSAGE_LENGTH}")
        data = self._options(chat_id, parse_mode, disable_notification)
        data["text"] = text
        if disable_link_preview:
            data["link_preview_options"] = '{"is_disabled": true}'
        return self._call("sendMessage", data=data)["message_id"]

    def send_photo(
        self,
        chat_id: int | str,
        photo: str | Path | bytes,
        *,
        caption: str | None = None,
        parse_mode: str | None = None,
        disable_notification: bool = False,
    ) -> int:
        """Send a photo from a file path or bytes, with an optional caption. Returns the new message ID."""
        if caption is not None and len(caption) > MAX_CAPTION_LENGTH:
            raise ValueError(f"Caption is {len(caption)} characters; Telegram allows {MAX_CAPTION_LENGTH}")
        data = self._options(chat_id, parse_mode, disable_notification)
        if caption:
            data["caption"] = caption
        if isinstance(photo, bytes):
            content, name = photo, "photo.png"
        else:
            path = Path(photo)
            content, name = path.read_bytes(), path.name
        return self._call("sendPhoto", data=data, files={"photo": (name, content)})["message_id"]

    @staticmethod
    def _options(chat_id: int | str, parse_mode: str | None, disable_notification: bool) -> dict:
        data = {"chat_id": str(chat_id)}
        if parse_mode:
            data["parse_mode"] = parse_mode
        if disable_notification:
            data["disable_notification"] = "true"
        return data

    def _call(self, method: str, *, data: dict | None = None, files: dict | None = None):
        """Call a Bot API method and return its ``result``.

        Retried: failures to connect (nothing was sent), 5xx responses and rate limits
        (honouring ``retry_after`` up to a minute). Read timeouts are not retried, because
        Telegram may already have delivered the message.
        """
        url = f"{self._base_url}/{method}"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            last = attempt == MAX_ATTEMPTS
            try:
                response = self._session.post(url, data=data, files=files, timeout=self._timeout)
            except requests.ConnectionError as error:
                if not last:
                    logger.warning("%s: %s; retrying in %ds (attempt %d of %d)",
                                   method, type(error).__name__, RETRY_DELAY, attempt, MAX_ATTEMPTS)
                    time.sleep(RETRY_DELAY)
                    continue
                raise TelegramError(f"{method} failed: {type(error).__name__}") from None
            except requests.RequestException as error:
                raise TelegramError(f"{method} failed: {type(error).__name__}") from None

            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.ok and body.get("ok"):
                return body["result"]

            error_code = body.get("error_code", response.status_code)
            retry_after = (body.get("parameters") or {}).get("retry_after")
            if not last and error_code == 429 and retry_after is not None and retry_after <= MAX_RETRY_AFTER:
                logger.warning("%s: rate limited; retrying in %ds (attempt %d of %d)", method, retry_after, attempt, MAX_ATTEMPTS)
                time.sleep(retry_after)
                continue
            if not last and response.status_code >= 500:
                logger.warning("%s: HTTP %d; retrying in %ds (attempt %d of %d)",
                               method, response.status_code, RETRY_DELAY, attempt, MAX_ATTEMPTS)
                time.sleep(RETRY_DELAY)
                continue
            description = body.get("description") or f"HTTP {response.status_code}"
            raise TelegramError(f"{method} -> {error_code}: {description}", error_code=error_code, retry_after=retry_after)
        raise AssertionError("unreachable")
