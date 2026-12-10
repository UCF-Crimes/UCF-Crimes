"""Post to X (formerly Twitter) through API v2.

Requests are signed with OAuth 1.0a (user context) here rather than through an OAuth
library, so the only dependency is ``requests``.

    client = XClient(XCredentials(consumer_key, consumer_secret, access_token, access_token_secret))
    post_id = client.post("Hello", images=[("map.png", "Map of the area")])
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

import requests

logger = logging.getLogger(__name__)

API_URL = "https://api.x.com/2"
# (connect, read) seconds. The read timeout limits each wait for data, not the whole response.
REQUEST_TIMEOUT = (10, 30)
UPLOAD_ATTEMPTS = 3
UPLOAD_RETRY_DELAY = 5
MAX_RATE_LIMIT_WAIT = 60
MAX_ALT_TEXT_LENGTH = 1000

IMAGE_TYPES = {
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


class XError(Exception):
    """An X API request failed. The message never contains credentials."""

    def __init__(self, message: str, *, status: int | None = None, rate_limit_reset: int | None = None):
        super().__init__(message)
        self.status = status
        self.rate_limit_reset = rate_limit_reset


@dataclass(frozen=True)
class XCredentials:
    """App (consumer) keys plus the posting account's access token."""

    consumer_key: str
    consumer_secret: str
    access_token: str
    access_token_secret: str

    def __repr__(self) -> str:
        return "XCredentials(<redacted>)"


def _percent_encode(value: str) -> str:
    return quote(value, safe="-._~")


def oauth1_header(
    method: str,
    url: str,
    credentials: XCredentials,
    *,
    form_params: Mapping[str, str] | None = None,
    nonce: str | None = None,
    timestamp: int | None = None,
) -> str:
    """Build an OAuth 1.0a HMAC-SHA1 ``Authorization`` header.

    Query parameters are always signed. Pass ``form_params`` only for
    ``application/x-www-form-urlencoded`` bodies; JSON and multipart bodies are not signed.
    """
    parts = urlsplit(url)
    base_url = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))
    oauth = {
        "oauth_consumer_key": credentials.consumer_key,
        "oauth_nonce": nonce or secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(timestamp if timestamp is not None else int(time.time())),
        "oauth_token": credentials.access_token,
        "oauth_version": "1.0",
    }
    params = [*oauth.items(), *parse_qsl(parts.query, keep_blank_values=True), *(form_params or {}).items()]
    param_string = "&".join(f"{key}={value}" for key, value in sorted(
        (_percent_encode(key), _percent_encode(value)) for key, value in params
    ))
    base_string = "&".join((method.upper(), _percent_encode(base_url), _percent_encode(param_string)))
    signing_key = f"{_percent_encode(credentials.consumer_secret)}&{_percent_encode(credentials.access_token_secret)}"
    digest = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    oauth["oauth_signature"] = base64.b64encode(digest).decode()
    return "OAuth " + ", ".join(f'{_percent_encode(key)}="{_percent_encode(value)}"' for key, value in sorted(oauth.items()))


def _error_detail(response: requests.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    errors = body.get("errors") or []
    messages = [error.get("message") or error.get("detail") for error in errors if isinstance(error, dict)]
    return "; ".join(filter(None, messages)) or body.get("detail") or body.get("title") or response.text[:300]


class XClient:
    """Minimal X API v2 client: upload images and create posts.

    Bounded by design: every request has a timeout, uploads are tried at most
    ``UPLOAD_ATTEMPTS`` times and no wait exceeds ``MAX_RATE_LIMIT_WAIT`` seconds.
    """

    def __init__(
        self,
        credentials: XCredentials,
        *,
        session: requests.Session | None = None,
        timeout: float | tuple[float, float] = REQUEST_TIMEOUT,
    ):
        self._credentials = credentials
        self._session = session or requests.Session()
        self._timeout = timeout

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> XClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def post(self, text: str, *, images: Iterable[tuple[str | Path, str | None]] = (), reply_to: str | None = None) -> str:
        """Upload each ``(image_path, alt_text)`` and publish them with ``text``. Returns the post ID."""
        media_ids = [self.upload_image(path, alt_text) for path, alt_text in images]
        return self.create_post(text, media_ids=media_ids, reply_to=reply_to)

    def create_post(self, text: str, *, media_ids: Sequence[str] = (), reply_to: str | None = None) -> str:
        """Publish a post, optionally with uploaded media or as a reply. Returns the post ID.

        Not retried: X would publish a second post if the first request had landed.
        """
        body: dict = {"text": text}
        if media_ids:
            body["media"] = {"media_ids": list(media_ids)}
        if reply_to:
            body["reply"] = {"in_reply_to_tweet_id": reply_to}
        return self._request("POST", "/tweets", json=body)["data"]["id"]

    def upload_image(self, image_path: str | Path, alt_text: str | None = None) -> str:
        """Upload an image (PNG, JPEG, GIF or WebP) and optionally set its alt text. Returns the media ID."""
        path = Path(image_path)
        media_type = IMAGE_TYPES.get(path.suffix.lower())
        if media_type is None:
            raise ValueError(f"Unsupported image type: {path.suffix or path.name}")
        if alt_text is not None and len(alt_text) > MAX_ALT_TEXT_LENGTH:
            raise ValueError(f"Alt text is {len(alt_text)} characters; X allows {MAX_ALT_TEXT_LENGTH}")

        image = path.read_bytes()
        media_id = self._request(
            "POST",
            "/media/upload",
            retry=True,
            data={"media_category": "tweet_image", "media_type": media_type},
            files={"media": (path.name, image, media_type)},
        )["data"]["id"]
        if alt_text:
            self._request(
                "POST",
                "/media/metadata",
                retry=True,
                json={"id": media_id, "metadata": {"alt_text": {"text": alt_text}}},
            )
        return media_id

    def _request(self, method: str, path: str, *, retry: bool = False, **kwargs) -> dict:
        """Send a signed request. With ``retry``, connection errors, 5xx and short rate limits are retried."""
        url = f"{API_URL}{path}"
        attempts = UPLOAD_ATTEMPTS if retry else 1
        for attempt in range(1, attempts + 1):
            headers = {"Authorization": oauth1_header(method, url, self._credentials)}
            try:
                response = self._session.request(method, url, headers=headers, timeout=self._timeout, **kwargs)
            except requests.RequestException as error:
                if attempt < attempts:
                    logger.warning("%s %s: %s; retrying in %ds (attempt %d of %d)",
                                   method, path, type(error).__name__, UPLOAD_RETRY_DELAY, attempt, attempts)
                    time.sleep(UPLOAD_RETRY_DELAY)
                    continue
                raise XError(f"{method} {path} failed: {type(error).__name__}") from None

            if response.ok:
                return response.json()

            reset = response.headers.get("x-rate-limit-reset")
            reset = int(reset) if reset and reset.isdigit() else None
            if response.status_code == 429:
                # Only wait out a short rate limit; a long one is reported to the caller.
                wait = max(reset - time.time(), 1) if reset else UPLOAD_RETRY_DELAY
                retryable = wait <= MAX_RATE_LIMIT_WAIT
            else:
                wait = UPLOAD_RETRY_DELAY
                retryable = response.status_code >= 500
            if attempt < attempts and retryable:
                logger.warning("%s %s: HTTP %d; retrying in %ds (attempt %d of %d)",
                               method, path, response.status_code, wait, attempt, attempts)
                time.sleep(wait)
                continue
            raise XError(
                f"{method} {path} -> {response.status_code}: {_error_detail(response)}",
                status=response.status_code,
                rate_limit_reset=reset,
            )
        raise AssertionError("unreachable")
