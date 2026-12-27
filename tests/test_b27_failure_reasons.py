import pytest
import requests

from tests.fake_wayback import ORIGIN, Crawl, page


@pytest.mark.parametrize(
    "failure, reason",
    [
        (requests.ConnectionError(), "connection"),
        (requests.exceptions.SSLError(), "TLS"),
        ((503, b"", {}), "HTTP 503"),
        ((429, b"", {}), "HTTP 429"),
        ((403, b"", {}), "HTTP 403"),
        ((404, b"", {}), "no usable"),
    ],
)
def test_start_failure(tmp_path, failure, reason):
    run = Crawl({ORIGIN + "/": failure}, tmp_path)
    assert isinstance(run.err, RuntimeError)
    assert reason in str(run.err) and reason in run.out


def test_failure_reason_survives_resume(tmp_path):
    site = {
        ORIGIN + "/": page('<img src="missing.png"><a href="next">next</a>'),
        ORIGIN + "/missing.png": (403, b"", {}),
        ORIGIN + "/next": page("next"),
    }
    first = Crawl(site, tmp_path, max_files=2)
    assert "Failed to download" in first.out and "HTTP 403" in first.out
    second = Crawl(site, tmp_path)
    assert f"{ORIGIN}/missing.png (HTTP 403)" in second.out


def test_start_write_error(tmp_path, monkeypatch):
    from wayback_archive.downloader import WaybackDownloader

    def deny(*args, **kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(WaybackDownloader, "_write_file", deny)
    result = Crawl({ORIGIN + "/": page("ok")}, tmp_path)
    assert "permission denied" in str(result.err)
