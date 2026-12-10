import pytest
import requests

from clients import telegram as telegram_client
from clients.telegram import TelegramClient, TelegramError

TOKEN = "123456:SECRET-TOKEN"


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


def ok(result):
    return FakeResponse(200, {"ok": True, "result": result})


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr(telegram_client.time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "map.png"
    path.write_bytes(b"\x89PNG fake")
    return path


def test_send_photo_from_path(image, sleeps):
    session = FakeSession(ok({"message_id": 42}))
    message_id = TelegramClient(TOKEN, session=session).send_photo(-100123, image, caption="Case 1")

    assert message_id == 42
    url, kwargs = session.calls[0]
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendPhoto"
    assert kwargs["data"] == {"chat_id": "-100123", "caption": "Case 1"}
    assert kwargs["files"] == {"photo": ("map.png", b"\x89PNG fake")}
    assert kwargs["timeout"] == (10, 30)


def test_send_message_options(sleeps):
    session = FakeSession(ok({"message_id": 7}))
    TelegramClient(TOKEN, session=session).send_message(
        "@channel", "hi", parse_mode="HTML", disable_notification=True, disable_link_preview=True
    )
    assert session.calls[0][1]["data"] == {
        "chat_id": "@channel",
        "text": "hi",
        "parse_mode": "HTML",
        "disable_notification": "true",
        "link_preview_options": '{"is_disabled": true}',
    }


def test_rate_limit_waits_retry_after_then_succeeds(image, sleeps):
    session = FakeSession(
        FakeResponse(429, {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 3}}),
        ok({"message_id": 1}),
    )
    assert TelegramClient(TOKEN, session=session).send_photo(1, image) == 1
    assert sleeps == [3]


def test_long_rate_limit_is_not_waited_out(sleeps):
    session = FakeSession(
        FakeResponse(429, {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 3600}}),
    )
    with pytest.raises(TelegramError) as error:
        TelegramClient(TOKEN, session=session).send_message(1, "hi")
    assert error.value.retry_after == 3600
    assert sleeps == []


def test_connection_errors_retry_with_bounded_attempts(sleeps):
    session = FakeSession(*[requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")] * 3)
    with pytest.raises(TelegramError) as error:
        TelegramClient(TOKEN, session=session).send_message(1, "hi")
    assert len(session.calls) == 3
    assert len(sleeps) == 2
    assert TOKEN not in str(error.value)


def test_read_timeout_is_not_retried(sleeps):
    session = FakeSession(requests.ReadTimeout(f"https://api.telegram.org/bot{TOKEN}/sendMessage"), ok({"message_id": 1}))
    with pytest.raises(TelegramError) as error:
        TelegramClient(TOKEN, session=session).send_message(1, "hi")
    assert str(error.value) == "sendMessage failed: ReadTimeout"
    assert len(session.calls) == 1


def test_server_error_retried(sleeps):
    session = FakeSession(FakeResponse(502, None), ok({"message_id": 9}))
    assert TelegramClient(TOKEN, session=session).send_message(1, "hi") == 9


def test_api_error_is_reported_without_retry(sleeps):
    session = FakeSession(FakeResponse(400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}))
    with pytest.raises(TelegramError) as error:
        TelegramClient(TOKEN, session=session).send_message(1, "hi")
    assert str(error.value) == "sendMessage -> 400: Bad Request: chat not found"
    assert error.value.error_code == 400
    assert len(session.calls) == 1


def test_length_limits(image):
    client = TelegramClient(TOKEN, session=FakeSession())
    with pytest.raises(ValueError):
        client.send_message(1, "x" * 4097)
    with pytest.raises(ValueError):
        client.send_photo(1, image, caption="x" * 1025)


def test_repr_hides_token():
    assert TOKEN not in repr(TelegramClient(TOKEN, session=FakeSession()))
