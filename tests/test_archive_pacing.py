import time
from unittest.mock import Mock

import pytest
import requests
from urllib3.exceptions import (
    ConnectTimeoutError,
    MaxRetryError,
    NewConnectionError,
    ProtocolError,
    ReadTimeoutError,
    SSLError,
)
from urllib3.response import HTTPResponse

from tests.fake_wayback import make
from wayback_archive.config import Config


def test_default_delay():
    assert Config().request_delay == 0.5


def test_retry_after_and_fallback(out):
    dl, _ = make({}, out)
    retry = dl.session.get_adapter(dl.CDX_URL).max_retries
    assert retry.get_retry_after(HTTPResponse(status=429)) == 60
    assert retry.get_retry_after(HTTPResponse(status=429, headers={"Retry-After": "bad"})) == 60
    assert retry.get_retry_after(HTTPResponse(status=503, headers={"Retry-After": "30"})) == 30
    assert retry.RETRY_AFTER_STATUS_CODES == {429, 503}


def test_cdx_spacing_includes_retries(out, monkeypatch):
    dl, _ = make({}, out, request_delay=0)
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    def advance(seconds):
        now[0] += seconds

    monkeypatch.setattr("wayback_archive.base._sleep", advance)
    dl.session.get = Mock(return_value=Mock(status_code=200, url=dl.CDX_URL, content=b""))
    dl._wayback_get(dl.CDX_URL)
    retry = dl.session.get_adapter(dl.CDX_URL).max_retries
    response = HTTPResponse(status=503, headers={"Retry-After": "1"})
    retry.increment("GET", "/cdx/search/cdx", response).sleep(response)
    assert now[0] == 2.5
    dl._wayback_get(dl.CDX_URL)
    assert now[0] == 5


def test_an_exhausted_429_delays_the_next_file(out, monkeypatch):
    dl, _ = make({"http://example.com/a": (429, b"", {}), "http://example.com/b": b"ok"}, out, request_delay=0)
    waits = []
    monkeypatch.setattr("wayback_archive.base._sleep", waits.append)
    dl.download_file("http://example.com/a")
    assert dl.download_file("http://example.com/b") == b"ok"
    assert len(waits) == 1 and 59 < waits[0] <= 60


@pytest.mark.parametrize(
    "answer, pause",
    [
        ((503, b"", {"Retry-After": "4"}), 4),
        ((503, b"", {}), 0),
        ((429, b"", {"memento-datetime": "date"}), 0),
        ((503, b"", {"memento-datetime": "date", "Retry-After": "4"}), 0),
    ],
)
def test_only_the_archives_own_refusal_delays_the_next_file(out, monkeypatch, answer, pause):
    dl, _ = make({"http://other.test/a.png": answer, "http://example.com/b": b"ok"}, out, request_delay=0)
    waits = []
    monkeypatch.setattr("wayback_archive.base._sleep", waits.append)
    assert dl.download_file("http://other.test/a.png") is None
    assert dl.download_file("http://example.com/b") == b"ok"
    assert [round(wait) for wait in waits] == ([pause] if pause else [])


def test_every_retry_is_announced(out, monkeypatch, capsys):
    dl, _ = make({}, out)
    retry = dl.session.get_adapter(dl.CDX_URL).max_retries
    for headers in ({"Retry-After": "2"}, {"Retry-After": "0"}):
        response = HTTPResponse(status=429, headers=headers)
        retry = retry.increment("GET", "/web/1/x", response)
        retry.sleep(response)
    retry.increment("GET", "/web/1/x", error=ReadTimeoutError(None, "/web/1/x", "slow")).sleep()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3 and all("before retrying" in line for line in lines)
    assert lines[0].strip() == "The Wayback Machine is busy (HTTP 429): waiting 2 s before retrying"
    assert "No answer in time" in lines[2]
    dl._pace("https://web.archive.org/web/1/y")
    assert not capsys.readouterr().out


def test_a_retry_after_of_zero_keeps_the_backoff(out, monkeypatch):
    dl, _ = make({}, out, request_delay=0)
    waits = []
    monkeypatch.setattr("wayback_archive.base._sleep", waits.append)
    retry = dl.session.get_adapter(dl.CDX_URL).max_retries
    for headers in ({"Retry-After": "0"}, {"Retry-After": "Wed, 01 Jan 2020 00:00:00 GMT"}):
        waits.clear()
        later = retry
        for _ in range(3):
            later = later.increment("GET", "/web/1/http://example.com/", HTTPResponse(status=503, headers=headers))
            later.sleep(HTTPResponse(status=503, headers=headers))
        assert waits[-2] >= 2 and waits[-1] >= 4


def test_a_long_wait_before_the_next_file_is_announced(out, monkeypatch, capsys):
    dl, _ = make({"http://example.com/a": (429, b"", {}), "http://example.com/b": b"ok"}, out)
    dl.download_file("http://example.com/a")
    capsys.readouterr()
    dl.download_file("http://example.com/b")
    assert "Waiting 60 seconds\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    "reason, asked",
    [
        (NewConnectionError(None, "no route"), 4),
        (ConnectTimeoutError("slow"), 4),
        (SSLError("UNEXPECTED_EOF_WHILE_READING"), 4),
        (SSLError("CERTIFICATE_VERIFY_FAILED"), 1),
        (ProtocolError("reset"), 1),  # the archive may have seen this one
    ],
)
def test_a_connection_that_cannot_be_opened_is_tried_again(out, monkeypatch, reason, asked):
    dl, _ = make({}, out, request_delay=0)
    waits = []
    monkeypatch.setattr("wayback_archive.base._sleep", waits.append)
    kind = requests.exceptions.SSLError if isinstance(reason, SSLError) else requests.exceptions.ConnectionError
    dl.session.get = Mock(side_effect=kind(MaxRetryError(None, "/", reason)))
    assert dl.download_file("http://example.com/a.png") is None and dl._last_failure == "connection"
    assert dl.session.get.call_count == asked and waits == [1, 2, 4][: asked - 1]


def test_a_short_drop_loses_no_file(out):
    dl, _ = make({"http://example.com/a.png": b"png"}, out)
    down = requests.exceptions.ConnectionError(MaxRetryError(None, "/", NewConnectionError(None, "no route")))
    dl.session.get = Mock(
        side_effect=[down, down, dl.session.get("https://web.archive.org/web/1/http://example.com/a.png")]
    )
    assert dl.download_file("http://example.com/a.png") == b"png" and dl._last_failure is None
