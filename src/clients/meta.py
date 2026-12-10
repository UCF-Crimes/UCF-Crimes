"""Publish photos to a Facebook Page and its linked Instagram account through the Graph API.

    with MetaClient(page_access_token) as meta:
        post = meta.publish_photo(page_id, instagram_user_id, "map.png", "Caption")

Instagram can't take an upload directly: the photo goes to Facebook first, and
Instagram fetches it from the Facebook CDN URL.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

GRAPH_URL = "https://graph.facebook.com"
# Pinned: unversioned calls get the app's default version, which Meta retires on its own schedule.
GRAPH_API_VERSION = "v27.0"
# (connect, read) seconds. The read timeout limits each wait for data, not the whole response.
REQUEST_TIMEOUT = (10, 30)
MAX_ATTEMPTS = 3
RETRY_DELAY = 5
CONTAINER_POLL_INTERVAL = 3
CONTAINER_TIMEOUT = 90
MAX_INSTAGRAM_CAPTION_LENGTH = 2200

IMAGE_TYPES = {".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png"}


class MetaError(Exception):
    """A Graph API request failed. The message never contains the access token."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: int | None = None,
        subcode: int | None = None,
        trace_id: str | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.subcode = subcode
        self.trace_id = trace_id


@dataclass(frozen=True)
class MetaPost:
    facebook_photo_id: str
    instagram_media_id: str


class MetaClient:
    """Minimal Graph API client for Page photos and Instagram image posts.

    Bounded by design: every request has a timeout, each call is tried at most
    ``MAX_ATTEMPTS`` times, and waiting for Instagram is capped at ``CONTAINER_TIMEOUT``.
    """

    def __init__(
        self,
        access_token: str,
        *,
        api_version: str = GRAPH_API_VERSION,
        session: requests.Session | None = None,
        timeout: float | tuple[float, float] = REQUEST_TIMEOUT,
    ):
        self._base_url = f"{GRAPH_URL}/{api_version.strip('/')}"
        self._headers = {"Authorization": f"Bearer {access_token}"}
        self._session = session or requests.Session()
        self._timeout = timeout

    def __repr__(self) -> str:
        return "MetaClient(<redacted>)"

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> MetaClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def publish_photo(self, page_id: str, instagram_user_id: str, image_path: str | Path, caption: str) -> MetaPost:
        """Post the photo to the Facebook Page, then publish the same image on Instagram."""
        _check_instagram_caption(caption)
        photo_id = self.post_page_photo(page_id, image_path, caption)
        media_id = self.publish_instagram_image(instagram_user_id, self.photo_url(photo_id), caption)
        return MetaPost(facebook_photo_id=photo_id, instagram_media_id=media_id)

    def post_page_photo(self, page_id: str, image_path: str | Path, caption: str, *, published: bool = True) -> str:
        """Upload a photo to the Page's timeline. Returns the photo ID."""
        path = Path(image_path)
        media_type = IMAGE_TYPES.get(path.suffix.lower())
        if media_type is None:
            raise ValueError(f"Unsupported image type: {path.suffix or path.name}")
        data = {"message": caption}
        if not published:
            data["published"] = "false"
        return self._request(
            "POST",
            f"/{page_id}/photos",
            data=data,
            files={"source": (path.name, path.read_bytes(), media_type)},
        )["id"]

    def photo_url(self, photo_id: str) -> str:
        """Return the URL of the largest rendition of a Facebook photo."""
        images = self._request("GET", f"/{photo_id}", params={"fields": "images"}).get("images") or []
        if not images:
            raise MetaError(f"Photo {photo_id} has no images")
        return images[0]["source"]

    def publish_instagram_image(self, instagram_user_id: str, image_url: str, caption: str) -> str:
        """Create an Instagram container from a public image URL, wait for it, and publish it. Returns the media ID."""
        _check_instagram_caption(caption)
        container_id = self._request(
            "POST", f"/{instagram_user_id}/media", data={"image_url": image_url, "caption": caption}
        )["id"]
        self.wait_for_container(container_id)
        return self._request("POST", f"/{instagram_user_id}/media_publish", data={"creation_id": container_id})["id"]

    def wait_for_container(self, container_id: str, *, timeout: float = CONTAINER_TIMEOUT) -> None:
        """Wait until Instagram has processed a container; publishing earlier fails with "Media ID is not available"."""
        deadline = time.monotonic() + timeout
        while True:
            status = self._request("GET", f"/{container_id}", params={"fields": "status_code"}).get("status_code")
            if status == "FINISHED":
                return
            logger.debug("Instagram container %s status %s", container_id, status)
            if status in ("ERROR", "EXPIRED"):
                raise MetaError(f"Instagram container {container_id} status {status}")
            if time.monotonic() >= deadline:
                raise MetaError(f"Instagram container {container_id} not ready after {timeout:g}s (status {status})")
            time.sleep(CONTAINER_POLL_INTERVAL)

    def delete(self, object_id: str) -> None:
        """Delete a Graph object, such as a Page photo."""
        self._request("DELETE", f"/{object_id}")

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """Send a request and return its JSON body.

        Retried: GETs after connection errors or 5xx (safe to repeat), and any request
        answered 429 (Meta did not process it). A failed POST is otherwise never repeated,
        because it may already have published.
        """
        url = f"{self._base_url}{path}"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            last = attempt == MAX_ATTEMPTS
            try:
                response = self._session.request(method, url, headers=self._headers, timeout=self._timeout, **kwargs)
            except requests.RequestException as error:
                if not last and method == "GET":
                    logger.warning("%s %s: %s; retrying in %ds (attempt %d of %d)",
                                   method, path, type(error).__name__, RETRY_DELAY, attempt, MAX_ATTEMPTS)
                    time.sleep(RETRY_DELAY)
                    continue
                raise MetaError(f"{method} {path} failed: {type(error).__name__}") from None

            if response.ok:
                return response.json()

            retryable = response.status_code == 429 or (method == "GET" and response.status_code >= 500)
            if not last and retryable:
                logger.warning("%s %s: HTTP %d; retrying in %ds (attempt %d of %d)",
                               method, path, response.status_code, RETRY_DELAY, attempt, MAX_ATTEMPTS)
                time.sleep(RETRY_DELAY)
                continue
            raise _error_from(method, path, response)
        raise AssertionError("unreachable")


def _check_instagram_caption(caption: str) -> None:
    if len(caption) > MAX_INSTAGRAM_CAPTION_LENGTH:
        raise ValueError(f"Caption is {len(caption)} characters; Instagram allows {MAX_INSTAGRAM_CAPTION_LENGTH}")


def _error_from(method: str, path: str, response: requests.Response) -> MetaError:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    detail = error.get("error_user_msg") or error.get("message") or response.text[:300]
    return MetaError(
        f"{method} {path} -> {response.status_code}: {detail}",
        status=response.status_code,
        code=error.get("code"),
        subcode=error.get("error_subcode"),
        trace_id=error.get("fbtrace_id"),
    )
