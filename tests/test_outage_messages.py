"""What the user reads when the archive refuses, is down, is slow or cannot be reached."""

import re

import pytest
import requests

from tests.fake_wayback import ORIGIN, Crawl, page
from wayback_archive.downloader import WaybackDownloader

CDX = WaybackDownloader.CDX_URL
X = requests.exceptions


def start_error(out, monkeypatch, answer):
    """The error of a run that has to look up its start page."""
    monkeypatch.setattr("tests.fake_wayback.Config", lambda **options: _config(**options))
    run = Crawl({CDX: answer}, out)
    assert len(run.urls) == 1 and "capture could be looked up" not in run.out
    return str(run.err)


def _config(wayback_url, **options):
    from wayback_archive.config import Config

    return Config(wayback_url="example.com", **options)


@pytest.mark.parametrize(
    "answer, words",
    [
        ((429, b"", {}), "fewer requests"),
        ((503, b"", {}), "unavailable at the moment"),
        (X.ConnectionError("refused"), "Check your network connection"),
        (X.ReadTimeout("slow"), "did not answer in time"),
        ((403, b"AccessControlException: Blocked Site Error", {}), "gives no access to this site"),
        ((400, b"bad url", {}), "refused the search for captures (HTTP 400)"),
        (b"<html>", "no readable answer"),
        (b"[]", "has no usable copy of it. Check the spelling"),
    ],
)
def test_a_start_page_that_cannot_be_looked_up(tmp_path, monkeypatch, answer, words):
    error = start_error(tmp_path, monkeypatch, answer)
    assert error.startswith("Nothing was saved from https://example.com/: ") and words in error
    assert "CDX" not in error


def test_a_slow_archive_is_called_slow(tmp_path):
    run = Crawl({ORIGIN + "/": X.ReadTimeout("slow")}, tmp_path)
    assert f"Nothing was saved from {ORIGIN}/: the Wayback Machine did not answer in time" in str(run.err)


@pytest.mark.parametrize(
    "answer, words",
    [(X.ConnectionError("no route"), "Check your network connection"), ((503, b"", {}), "refused 5 requests")],
)
def test_a_lost_network_is_no_refusal(tmp_path, answer, words):
    names = [f"/{n}.png" for n in range(6)]
    site = {ORIGIN + "/": page("".join(f'<img src="{name}">' for name in names))}
    run = Crawl({**site, **{ORIGIN + name: answer for name in names}}, tmp_path)
    assert words in str(run.err) and bool(re.search("refused", str(run.err))) == ("refused" in words)
