import json

import pytest
import requests

from clients import x as x_client
from clients.x import XClient, XCredentials, XError, oauth1_header

# Worked example from X's "Creating a signature" documentation.
DOC_CREDENTIALS = XCredentials(
    consumer_key="xvz1evFS4wEEPTGEFPHBog",
    consumer_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
    access_token="370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
    access_token_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
)
CREDENTIALS = XCredentials("ck", "cs", "at", "ats")


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body if body is not None else {}
        self.headers = headers or {}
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


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(x_client.time, "sleep", lambda seconds: None)


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "map.png"
    path.write_bytes(b"\x89PNG fake")
    return path


def test_signature_matches_documented_example():
    header = oauth1_header(
        "POST",
        "https://api.twitter.com/1.1/statuses/update.json?include_entities=true",
        DOC_CREDENTIALS,
        form_params={"status": "Hello Ladies + Gentlemen, a signed OAuth request!"},
        nonce="kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
        timestamp=1318622958,
    )
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in header


def test_post_uploads_image_sets_alt_text_and_creates_post(image):
    session = FakeSession(
        FakeResponse(body={"data": {"id": "m1"}}),
        FakeResponse(body={}),
        FakeResponse(body={"data": {"id": "p1"}}),
    )
    post_id = XClient(CREDENTIALS, session=session).post("hi", images=[(image, "Map")], reply_to="p0")

    assert post_id == "p1"
    upload, metadata, create = session.calls
    assert upload[1].endswith("/2/media/upload")
    assert upload[2]["files"]["media"] == ("map.png", b"\x89PNG fake", "image/png")
    assert metadata[2]["json"] == {"id": "m1", "metadata": {"alt_text": {"text": "Map"}}}
    assert create[2]["json"] == {"text": "hi", "media": {"media_ids": ["m1"]}, "reply": {"in_reply_to_tweet_id": "p0"}}
    assert all(call[2]["headers"]["Authorization"].startswith("OAuth ") for call in session.calls)


def test_upload_without_alt_text_skips_metadata(image):
    session = FakeSession(FakeResponse(body={"data": {"id": "m1"}}))
    assert XClient(CREDENTIALS, session=session).upload_image(image) == "m1"
    assert len(session.calls) == 1


def test_upload_retries_server_errors(image):
    session = FakeSession(FakeResponse(503), FakeResponse(body={"data": {"id": "m1"}}))
    assert XClient(CREDENTIALS, session=session).upload_image(image) == "m1"


def test_create_post_is_not_retried():
    session = FakeSession(FakeResponse(503, {"title": "Service Unavailable"}), FakeResponse(body={"data": {"id": "p1"}}))
    with pytest.raises(XError) as error:
        XClient(CREDENTIALS, session=session).create_post("hi")
    assert error.value.status == 503
    assert len(session.calls) == 1


def test_error_reports_api_message_and_rate_limit_reset():
    session = FakeSession(FakeResponse(429, {"title": "Too Many Requests", "detail": "Too Many Requests"},
                                       headers={"x-rate-limit-reset": "4102444800"}))
    with pytest.raises(XError) as error:
        XClient(CREDENTIALS, session=session).create_post("hi")
    assert "429: Too Many Requests" in str(error.value)
    assert error.value.rate_limit_reset == 4102444800


def test_connection_error_does_not_leak_credentials():
    session = FakeSession(requests.ConnectionError("https://api.x.com/2/tweets ats cs"))
    with pytest.raises(XError) as error:
        XClient(CREDENTIALS, session=session).create_post("hi")
    assert str(error.value) == "POST /tweets failed: ConnectionError"
    assert "cs" not in repr(CREDENTIALS)


def test_rejects_unsupported_images_and_long_alt_text(tmp_path, image):
    client = XClient(CREDENTIALS, session=FakeSession())
    with pytest.raises(ValueError):
        client.upload_image(tmp_path / "map.bmp")
    with pytest.raises(ValueError):
        client.upload_image(image, "x" * 1001)


def test_server_error_wait_ignores_rate_limit_reset(image, monkeypatch):
    sleeps = []
    monkeypatch.setattr(x_client.time, "sleep", sleeps.append)
    # X sends x-rate-limit-reset on every response; a 5xx must not wait until then.
    session = FakeSession(
        FakeResponse(503, headers={"x-rate-limit-reset": "4102444800"}),
        FakeResponse(body={"data": {"id": "m1"}}),
    )
    XClient(CREDENTIALS, session=session).upload_image(image)
    assert sleeps == [x_client.UPLOAD_RETRY_DELAY]


def test_long_rate_limit_is_not_waited_out(image, monkeypatch):
    sleeps = []
    monkeypatch.setattr(x_client.time, "sleep", sleeps.append)
    session = FakeSession(FakeResponse(429, headers={"x-rate-limit-reset": "4102444800"}))
    with pytest.raises(XError):
        XClient(CREDENTIALS, session=session).upload_image(image)
    assert sleeps == []
