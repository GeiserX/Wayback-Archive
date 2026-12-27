import json

import pytest
import requests

import wayback_archive
from tests.fake_wayback import TS, URL, page
from wayback_archive import cli
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader


@pytest.fixture
def archive(monkeypatch):
    seen = []

    def get(self, url, **kwargs):
        seen.append((url, kwargs.get("params")))
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response._content_consumed = True
        response._content = (
            json.dumps([["timestamp"], [TS]]).encode()
            if url == WaybackDownloader.CDX_URL
            else page('<a href="/next">next</a>')
        )
        return response

    monkeypatch.setattr(requests.Session, "get", get)
    return seen


def test_domain_uses_latest_200_and_resumes_without_another_lookup(archive, out, capsys):
    cli.main(["example.com", "-o", str(out), "--max-files", "1"])
    assert f"https://web.archive.org/web/{TS}/https://example.com/" in capsys.readouterr().out
    assert archive[0][0] == WaybackDownloader.CDX_URL
    assert archive[0][1]["filter"] == "statuscode:200"
    assert archive[0][1]["limit"] == "-1"
    assert archive[0][1]["url"] == "https://example.com/"
    assert archive[1][0] == f"https://web.archive.org/web/{TS}if_/https://example.com/"
    archive.clear()
    with pytest.raises(RuntimeError, match="--timestamp"):
        wayback_archive.download("example.com", str(out), timestamp="2020")
    assert not archive
    wayback_archive.download("example.com", str(out))
    assert archive == [(f"https://web.archive.org/web/{TS}if_/https://example.com/next", None)]


def test_live_url_nearest_capture_and_flag_overrides_env(archive, out, monkeypatch):
    monkeypatch.setenv("TIMESTAMP", "2015")
    assert Config().timestamp == "2015"
    cli.main(["http://example.com/path?q=1#section", "--timestamp", "201912", "--max-files", "1", "-o", str(out)])
    query = archive[0][1]
    assert query["url"] == "http://example.com/path?q=1"
    assert query["closest"] == "20191201000000"
    assert query["sort"] == "closest"
    assert archive[1][0] == f"https://web.archive.org/web/{TS}if_/http://example.com/path?q=1"


@pytest.mark.parametrize("stamp", ["2", "20201", "20230229", "20200101240000", "2020a1", "2020010100000000"])
def test_invalid_dates_are_usage_errors(stamp, archive, capsys):
    with pytest.raises(SystemExit) as error:
        cli.main(["example.com", "--timestamp", stamp])
    assert error.value.code == 2 and "timestamp" in capsys.readouterr().err
    assert archive == []


def test_replay_does_not_take_a_second_date(archive, out):
    with pytest.raises(ValueError, match="already has a date"):
        wayback_archive.download(URL, str(out), timestamp="2015")
    assert archive == []


@pytest.mark.parametrize("data", [[], [["timestamp"], ["20209999000000"]], {"error": "busy"}])
def test_no_valid_capture_stops_before_replay(data, archive, out, monkeypatch):
    monkeypatch.setattr(requests.Response, "json", lambda self: data)
    with pytest.raises(RuntimeError, match="Nothing was saved from https://example.com/"):
        wayback_archive.download("https://example.com/", str(out))
    assert len(archive) == 1
