"""A file whose capture is an archived 404 or 403: one question to the index, one other capture."""

import pytest

from tests.fake_wayback import FONT_CSS, FONT_FILE, ORIGIN, TS, Crawl, is_complete, make, page
from wayback_archive.downloader import WaybackDownloader

CDX = WaybackDownloader.CDX_URL
GONE = (404, b"gone", {"memento-datetime": "date"})
FORBIDDEN = (403, b"no", {"memento-datetime": "date"})
ROWS = b'[["timestamp"],["20000729092651"]]'
LOGO = ORIGIN + "/logo.gif"


def crawl(out, site, **options):
    return Crawl({ORIGIN + "/": page('<img src="logo.gif">'), **site}, out, **options)


def test_nearest_good_capture_of_a_missing_picture(tmp_path):
    run = crawl(tmp_path, {(TS, LOGO): GONE, CDX: ROWS, ("20000729092651", LOGO): b"GIF"})
    assert (tmp_path / "logo.gif").read_bytes() == b"GIF"
    # The missing capture, the question, the good capture. No guessed dates.
    assert len(run.urls) == 4 and run.urls[-1] == f"https://web.archive.org/web/20000729092651im_/{LOGO}"
    question = next(options["params"] for url, options in run.raw if url == CDX)
    assert question["closest"] == TS
    # An error page that was archived with status 200 is no picture.
    assert question["filter"] == ["statuscode:200", "!mimetype:text/html"]


@pytest.mark.parametrize("rows", [b"[]", (403, b"Blocked Site Error", {})])
def test_no_good_capture_is_a_failure_for_good(tmp_path, rows):
    run = crawl(tmp_path, {LOGO: GONE, CDX: rows})
    assert len(run.urls) == 3 and "Files failed: 1" in run.out
    assert "Finished, but 1 file failed" in run.out and is_complete(tmp_path)


def test_a_picture_that_was_never_captured_costs_one_request(tmp_path):
    assert len(crawl(tmp_path, {LOGO: (404, b"not archived", {})}).urls) == 2


@pytest.mark.parametrize("bad", [GONE, FORBIDDEN])
def test_a_file_waits_for_an_index_that_does_not_answer(tmp_path, bad):
    site = {(TS, LOGO): bad, ("20000729092651", LOGO): b"GIF"}
    first = crawl(tmp_path, {**site, CDX: (503, b"", {})})
    assert first.err is None and not (tmp_path / "logo.gif").exists()
    assert "the capture index did not answer" in first.out
    assert "Not complete yet: 1 file left" in first.out and "Files failed: 0" in first.out
    second = crawl(tmp_path, {**site, CDX: ROWS})
    assert (tmp_path / "logo.gif").read_bytes() == b"GIF" and "\nComplete: " in second.out
    assert first.urls[0] not in second.urls


def test_a_silent_index_does_not_stop_the_run(tmp_path):
    names = [f"/{n}.png" for n in range(12)]
    site = {ORIGIN + name: GONE for name in names[:9]} | {ORIGIN + name: b"PNG" for name in names[9:]}
    site[ORIGIN + "/"] = page("".join(f'<img src="{name}">' for name in names))
    run = Crawl({**site, CDX: (503, b"", {})}, tmp_path)
    assert run.err is None and len(list(tmp_path.glob("*.png"))) == 3
    assert run.urls.count(CDX) == 3 and "did not answer: 9\n" in run.out


@pytest.mark.parametrize("bad", [GONE, FORBIDDEN])
def test_a_file_of_another_host_gets_the_nearest_good_capture(tmp_path, bad):
    other = "https://cdn.example.net/a.png"
    site = {ORIGIN + "/": page(f'<img src="{other}">'), (TS, other): bad, CDX: ROWS}
    run = crawl(tmp_path, {**site, ("20000729092651", other): b"GIF"})
    assert len(run.urls) == 4 and (tmp_path / "cdn.example.net/a.png").read_bytes() == b"GIF"
    assert 'src="cdn.example.net/a.png"' in run["index.html"]


def test_files_of_other_hosts_share_one_limit_and_leave_that_of_the_site(tmp_path, monkeypatch):
    monkeypatch.setattr(WaybackDownloader, "CDX_MAX_LOOKUPS", 2)
    others = [f"https://cdn{n}.example.net/a.png" for n in range(4)]
    site = {ORIGIN + "/": page("".join(f'<img src="{url}">' for url in others) + '<img src="logo.gif">')}
    run = Crawl({**site, **dict.fromkeys(others, GONE), LOGO: FORBIDDEN, CDX: b"[]"}, tmp_path)
    assert run.urls.count(CDX) == 3 and run.out.count("Already looked for 2 other captures") == 2
    assert run.out.count("; the copy keeps its address") == 8


@pytest.mark.parametrize("url", [FONT_CSS, FONT_FILE, "https://code.jquery.com/jquery-3.7.1.min.js"])
def test_the_live_cdn_only_after_an_answer(tmp_path, url):
    dl, seen = make({url: b"LIVE", (TS, url): (503, b"", {})}, tmp_path)
    assert dl.download_file(url) is None and dl._last_failure == "unavailable"
    assert len(seen) == 1
    dl, seen = make({url: b"LIVE", (TS, url): GONE}, tmp_path)
    assert dl.download_file(url) == b"LIVE" and len(seen) == 2


def test_no_live_jquery_for_one_that_the_archive_refused(tmp_path):
    name = "jquery.min.js"
    site = {ORIGIN + "/": page(f'<script src="{name}"></script>'), ORIGIN + "/" + name: (503, b"", {})}
    run = Crawl(site, tmp_path)
    assert all(url.startswith("https://web.archive.org/") for url in run.urls)
    assert "Refused or not answered by the Wayback Machine: 1\n" in run.out


def test_the_limit_and_the_silent_index_are_both_told(out):
    site = {
        ORIGIN + "/": page('<img src="a.png"><a href="b">b</a><a href="c">c</a>'),
        ORIGIN + "/a.png": GONE,
        CDX: (503, b"", {}),
    }
    run = Crawl({**site, ORIGIN + "/b": page("b"), ORIGIN + "/c": page("c")}, out, max_files=3)
    lines = run.out.splitlines()
    assert "Stopped at the file limit (3)" in lines and any(line.startswith("Waiting: 2 files.") for line in lines)
    assert "  Not found yet, because the index of the Wayback Machine did not answer: 1" in lines
