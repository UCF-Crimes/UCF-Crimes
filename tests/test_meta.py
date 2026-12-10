import json

import pytest
import requests

from clients import meta as meta_client
from clients.meta import MetaClient, MetaError, MetaPost

TOKEN = "EAAsecret-token"


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body if body is not None else {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr(meta_client.time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "caseout.png"
    path.write_bytes(b"\x89PNG fake")
    return path


def graph_error(status, message, code=100):
    return FakeResponse(status, {"error": {"message": message, "code": code, "error_subcode": 33, "fbtrace_id": "T1"}})


def test_publish_photo_full_flow(image, sleeps):
    session = FakeSession(
        FakeResponse(body={"id": "fb1", "post_id": "page_fb1"}),
        FakeResponse(body={"images": [{"source": "https://cdn/large.png"}, {"source": "https://cdn/small.png"}]}),
        FakeResponse(body={"id": "c1"}),
        FakeResponse(body={"status_code": "IN_PROGRESS"}),
        FakeResponse(body={"status_code": "FINISHED"}),
        FakeResponse(body={"id": "ig1"}),
    )
    post = MetaClient(TOKEN, session=session).publish_photo("page", "iguser", image, "Caption")

    assert post == MetaPost(facebook_photo_id="fb1", instagram_media_id="ig1")
    upload, details, container, _, _, publish = session.calls
    assert upload[1] == "https://graph.facebook.com/v27.0/page/photos"
    assert upload[2]["data"] == {"message": "Caption"}
    assert upload[2]["files"]["source"] == ("caseout.png", b"\x89PNG fake", "image/png")
    assert details[2]["params"] == {"fields": "images"}
    assert container[2]["data"] == {"image_url": "https://cdn/large.png", "caption": "Caption"}
    assert publish[2]["data"] == {"creation_id": "c1"}
    assert sleeps == [meta_client.CONTAINER_POLL_INTERVAL]


def test_token_is_sent_in_header_never_in_url_or_body(image, sleeps):
    session = FakeSession(FakeResponse(body={"id": "fb1"}), FakeResponse(body={"images": [{"source": "u"}]}))
    client = MetaClient(TOKEN, session=session)
    client.photo_url(client.post_page_photo("page", image, "c"))
    for _, url, kwargs in session.calls:
        assert kwargs["headers"] == {"Authorization": f"Bearer {TOKEN}"}
        assert TOKEN not in url + json.dumps(kwargs.get("data") or {}) + json.dumps(kwargs.get("params") or {})
    assert TOKEN not in repr(client)


def test_api_version_override():
    session = FakeSession(FakeResponse(body={"images": [{"source": "u"}]}))
    MetaClient(TOKEN, api_version="v26.0/", session=session).photo_url("p")
    assert session.calls[0][1] == "https://graph.facebook.com/v26.0/p"


def test_get_retries_server_and_connection_errors(sleeps):
    session = FakeSession(
        requests.ConnectionError(f"https://graph.facebook.com/p?access_token={TOKEN}"),
        FakeResponse(503),
        FakeResponse(body={"images": [{"source": "u"}]}),
    )
    assert MetaClient(TOKEN, session=session).photo_url("p") == "u"
    assert len(sleeps) == 2


def test_post_is_not_retried_on_server_error(image, sleeps):
    session = FakeSession(graph_error(500, "An unknown error has occurred.", code=1), FakeResponse(body={"id": "fb1"}))
    with pytest.raises(MetaError) as error:
        MetaClient(TOKEN, session=session).post_page_photo("page", image, "c")
    assert len(session.calls) == 1
    assert error.value.code == 1


def test_post_connection_error_is_not_retried_and_hides_token(image, sleeps):
    session = FakeSession(requests.ConnectionError(f"https://graph.facebook.com/page/photos {TOKEN}"))
    with pytest.raises(MetaError) as error:
        MetaClient(TOKEN, session=session).post_page_photo("page", image, "c")
    assert str(error.value) == "POST /page/photos failed: ConnectionError"
    assert len(session.calls) == 1


def test_rate_limited_post_is_retried(image, sleeps):
    session = FakeSession(graph_error(429, "Too many calls", code=4), FakeResponse(body={"id": "fb1"}))
    assert MetaClient(TOKEN, session=session).post_page_photo("page", image, "c") == "fb1"


def test_error_details_are_exposed(sleeps):
    session = FakeSession(graph_error(400, "Invalid OAuth access token.", code=190))
    with pytest.raises(MetaError) as error:
        MetaClient(TOKEN, session=session).photo_url("p")
    assert str(error.value) == "GET /p -> 400: Invalid OAuth access token."
    assert (error.value.status, error.value.code, error.value.subcode, error.value.trace_id) == (400, 190, 33, "T1")


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED"])
def test_container_failure_stops_waiting(status, sleeps):
    session = FakeSession(FakeResponse(body={"status_code": status}))
    with pytest.raises(MetaError, match=status):
        MetaClient(TOKEN, session=session).wait_for_container("c1")


def test_container_wait_is_bounded(monkeypatch, sleeps):
    clock = iter(range(0, 1000, 50))
    monkeypatch.setattr(meta_client.time, "monotonic", lambda: next(clock))
    session = FakeSession(*[FakeResponse(body={"status_code": "IN_PROGRESS"})] * 5)
    with pytest.raises(MetaError, match="not ready after 90s"):
        MetaClient(TOKEN, session=session).wait_for_container("c1")
    assert len(session.calls) <= 3


def test_rejects_long_instagram_caption_before_any_request(image):
    session = FakeSession()
    with pytest.raises(ValueError):
        MetaClient(TOKEN, session=session).publish_photo("page", "ig", image, "x" * 2201)
    assert session.calls == []


def test_rejects_unsupported_image(tmp_path):
    with pytest.raises(ValueError):
        MetaClient(TOKEN, session=FakeSession()).post_page_photo("page", tmp_path / "map.webp", "c")


def test_photo_without_images_raises(sleeps):
    session = FakeSession(FakeResponse(body={"id": "p"}))
    with pytest.raises(MetaError, match="no images"):
        MetaClient(TOKEN, session=session).photo_url("p")
