"""Publish report photos to Facebook and Instagram via the Graph API."""

import os
import time

import requests

# Pin the version: unversioned calls use the app's default (v21.0 for CrimeBot),
# which Meta retires on 2027-01-21.
GRAPH_API_VERSION = "v27.0"
GRAPH_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
MAX_ATTEMPTS = 5
REQUEST_TIMEOUT = 30
RETRY_DELAY = 5
CONTAINER_POLL_INTERVAL = 3
CONTAINER_TIMEOUT = 90


class MetaError(Exception):
    """Graph API error. The message never contains the access token."""


def _request_json(method, url, data=None, params=None, image_path=None):
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            if image_path is not None:
                with open(image_path, "rb") as photo:
                    files = {"image": (os.path.basename(image_path), photo, "image/png")}
                    resp = requests.request(method, url, data=data, params=params,
                                            files=files, timeout=REQUEST_TIMEOUT)
            else:
                resp = requests.request(method, url, data=data, params=params,
                                        timeout=REQUEST_TIMEOUT)
        except requests.RequestException as err:
            # Only GETs are safe to repeat when we don't know whether the request landed.
            if method != "GET" or attempt == MAX_ATTEMPTS:
                raise MetaError(f"{method} {url.split('?')[0]} failed: {type(err).__name__}") from None
            time.sleep(RETRY_DELAY)
            continue

        if resp.ok:
            return resp.json()

        try:
            detail = resp.json().get("error", {}).get("message", resp.text)
        except ValueError:
            detail = resp.text
        retryable = resp.status_code == 429 or (method == "GET" and resp.status_code >= 500)
        if not retryable or attempt == MAX_ATTEMPTS:
            raise MetaError(f"{method} {url.split('?')[0]} -> {resp.status_code}: {detail}")
        time.sleep(RETRY_DELAY)


def _wait_for_container(container_id, access_token):
    """Instagram processes the image asynchronously; publishing before it is FINISHED
    fails with "Media ID is not available"."""
    deadline = time.monotonic() + CONTAINER_TIMEOUT
    while True:
        status = _request_json(
            "GET", f"{GRAPH_URL}/{container_id}",
            params={"fields": "status_code", "access_token": access_token},
        ).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise MetaError(f"Instagram container {container_id} status {status}")
        if time.monotonic() > deadline:
            raise MetaError(f"Instagram container {container_id} not ready after {CONTAINER_TIMEOUT}s (status {status})")
        time.sleep(CONTAINER_POLL_INTERVAL)


def post_to_meta_both(fb_page_id, ig_user_id, file_path, message, access_token):
    """Upload the photo to Facebook, then publish the same image on Instagram."""
    fb_photo = _request_json(
        "POST", f"{GRAPH_URL}/{fb_page_id}/photos",
        data={"message": message, "access_token": access_token},
        image_path=file_path,
    )
    print("Posted to Facebook:", fb_photo.get("id"))

    details = _request_json(
        "GET", f"{GRAPH_URL}/{fb_photo['id']}",
        params={"fields": "images", "access_token": access_token},
    )
    container = _request_json(
        "POST", f"{GRAPH_URL}/{ig_user_id}/media",
        data={"caption": message, "image_url": details["images"][0]["source"],
              "access_token": access_token},
    )
    _wait_for_container(container["id"], access_token)
    published = _request_json(
        "POST", f"{GRAPH_URL}/{ig_user_id}/media_publish",
        data={"creation_id": container["id"], "access_token": access_token},
    )
    print("Posted to Instagram:", published.get("id"))
