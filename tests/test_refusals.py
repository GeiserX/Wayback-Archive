"""Every way the Wayback Machine can refuse counts, and five in a row stop the run."""

import http.server
import json
import threading

import pytest
import requests

from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

TS = "20200101000000"
START = f"https://web.archive.org/web/{TS}/http://example.com/"
ARCHIVED = {"memento-datetime": "Wed, 01 Jan 2020 00:00:00 GMT"}
X = requests.exceptions


def _response(url, status=200, body=b"", **headers):
    response = requests.Response()
    response.status_code, response.url, response._content, response._content_consumed = status, url, body, True
    response.headers.update(headers)
    return response


def _down(url):
    raise X.ConnectionError("refused")


def _cut(url):
    raise X.ChunkedEncodingError("IncompleteRead")


def _status(code):
    return lambda url: _response(url, code)


PNG = lambda url: _response(url, 200, b"PNG")  # noqa: E731


def _then(first, later):
    """The capture asked for answers first, every other timestamp later."""
    return lambda url: first(url) if f"/web/{TS}" in url else later(url)


def _bad_capture(replacement, cdx=lambda url: _response(url, 200, json.dumps([["timestamp"], ["2019"]]).encode())):
    archived_403 = _then(lambda url: _response(url, 403, b"x", **{"memento-datetime": "x"}), replacement)
    return lambda url: cdx(url) if "/cdx/" in url else archived_403(url)


def _run(out, answer, pages=None, **options):
    """A crawl of a page with 30 images, each image request answered by answer."""
    images = "".join(f'<img src="/i{n}.png">' for n in range(30))
    pages = pages or {"http://example.com/": f"<!DOCTYPE html><html><body>{images}</body></html>".encode()}
    dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(out), **options))
    asked = []

    def get(url, params=None, **kwargs):
        asked.append(url)
        original = url.split("/", 5)[-1]
        return _response(url, 200, pages[original]) if original in pages else answer(url)

    dl.session.get = get
    error = None
    try:
        dl.download()
    except RuntimeError as e:
        error = str(e)
    state = out / dl.STATE_FILE
    return error, asked, json.loads(state.read_text()) if state.exists() else None


REFUSALS = {
    "throttled": _status(429),
    "unavailable": _status(503),
    "no connection": _down,
    "a body cut off every time": _cut,
    "a timeout": lambda url: (_ for _ in ()).throw(X.ReadTimeout("slow")),
    "404, then throttled": _then(_status(404), _status(429)),
    "404, then unavailable": _then(_status(404), _status(503)),
    "404, then no connection": _then(_status(404), _down),
    "404, then cut off": _then(_status(404), _cut),
    "replacement throttled": _bad_capture(_status(429)),
    "replacement unavailable": _bad_capture(_status(502)),
    "replacement without connection": _bad_capture(_down),
}


class TestEveryRefusalCounts:
    @pytest.mark.parametrize("answer", REFUSALS.values(), ids=REFUSALS.keys())
    def test_five_in_a_row_stop_the_run_and_are_asked_again(self, tmp_path, answer):
        error, asked, state = _run(tmp_path, answer)
        assert error and "refused 5 requests in a row" in error
        assert len({url.rsplit("/", 1)[-1] for url in asked if "/i" in url}) == 5
        # At the back: a file that is damaged for good must not block the rest.
        assert state["queue"] == [f"http://example.com/i{n}.png" for n in [*range(5, 30), *range(5)]]
        assert state["failed_urls"] == []

    def test_damaged_captures_do_not_stop_every_run_at_the_same_place(self, tmp_path):
        damaged = {f"i{n}.png" for n in range(10, 15)}
        answer = lambda url: _cut(url) if url.rsplit("/", 1)[-1] in damaged else _response(url, 200, b"PNG")  # noqa: E731
        first, _, state = _run(tmp_path, answer)
        assert first and len(state["queue"]) == 20
        second, _, state = _run(tmp_path, answer)
        assert {p.name for p in tmp_path.glob("*.png")} == {f"i{n}.png" for n in range(30)} - damaged
        # Only those five are left, so the run still says that it is not complete.
        assert second and state["queue"] == [f"http://example.com/i{n}.png" for n in range(10, 15)]

    @pytest.mark.parametrize("cdx", [_status(429), _status(503), _down])
    def test_a_refused_index_lookup_is_no_refusal_of_the_file(self, tmp_path, cdx):
        """The capture itself was served: an archived 403. Three failed lookups
        and two refused files used to stop a run whose other files were fine."""
        dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(tmp_path / "one")))
        dl.session.get = lambda url, params=None, **kwargs: _bad_capture(_down, cdx)(url)
        assert dl.download_file("http://example.com/a.png") is None
        assert dl._last_failure is None

        def answer(url):
            name = url.rsplit("/", 1)[-1]
            if name in ("i3.png", "i4.png"):
                return _status(503)(url)
            return (
                _bad_capture(_down, cdx)(url) if "/cdx/" in url or name in ("i0.png", "i1.png", "i2.png") else PNG(url)
            )

        error, _, state = _run(tmp_path / "two", answer)
        assert error is None and state is None
        assert len(list((tmp_path / "two").glob("*.png"))) == 25

    MISSING = {
        "404 everywhere": _status(404),
        "archived 503": lambda url: _response(url, 503, b"x", **ARCHIVED),
        "404, then an archived 503": _then(_status(404), lambda url: _response(url, 503, b"x", **ARCHIVED)),
        "archived 429": lambda url: _response(url, 429, b"x", **ARCHIVED),
        "a broken encoding": lambda url: (_ for _ in ()).throw(X.ContentDecodingError("bad gzip")),
    }

    @pytest.mark.parametrize("answer", MISSING.values(), ids=MISSING.keys())
    def test_a_missing_file_is_not_a_refusal(self, tmp_path, answer):
        no_better = lambda url: _response(url, 200, b'[["timestamp"]]') if "/cdx/" in url else answer(url)  # noqa: E731
        error, asked, state = _run(tmp_path, no_better)
        assert error is None and state is None
        assert len({url.rsplit("/", 1)[-1] for url in asked if "/i" in url}) == 30


class TestFallbackCaptures:
    """After a 404 up to three other timestamps are asked for."""

    @pytest.mark.parametrize(
        "answers, body, asked, failure",
        [
            ([_cut, _status(200)], b"PNG", 2, None),
            ([_status(503), _status(404), _status(200)], b"PNG", 3, None),
            ([_down, _status(503), _status(200)], None, 2, "unavailable"),
            ([_status(429), _status(200)], None, 1, "throttled"),
            ([_status(404), _cut, _status(404)], None, 3, "connection"),
        ],
        ids=["damaged, good", "refused, missing, good", "refused twice", "throttled", "one refused"],
    )
    def test_one_damaged_capture_does_not_hide_a_good_one(self, tmp_path, answers, body, asked, failure):
        dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(tmp_path)))
        later = []

        def get(url, **kwargs):
            if f"/web/{TS}" in url:
                return _response(url, 404)
            later.append(url)
            response = answers[len(later) - 1](url)
            response._content = b"PNG" if response.status_code == 200 else b""
            return response

        dl.session.get = get
        assert dl.download_file("http://example.com/a.png") == body
        assert len(later) == asked and dl._last_failure == failure


def _stylesheet(fonts):
    rules = "".join(f"@font-face{{font-family:f{n};src:url(/f{n}.woff)}}" for n in range(fonts))
    return {
        "http://example.com/": b'<!DOCTYPE html><html><head><link rel="stylesheet" href="/s.css"></head></html>',
        "http://example.com/s.css": rules.encode(),
    }


class TestFontProbes:
    @pytest.mark.parametrize("answer", [_status(429), _status(503), _down, _cut])
    @pytest.mark.parametrize("fonts", [5, 40])
    def test_refused_probes_count_toward_the_stop(self, tmp_path, fonts, answer):
        """40 fonts meant 40 refused probes before the first one counted."""
        error, asked, state = _run(tmp_path, answer, _stylesheet(fonts))
        assert error and "refused 5 requests in a row" in error
        assert len([url for url in asked if ".woff" in url]) == 5
        assert state["queue"] == [f"http://example.com/f{n}.woff" for n in [*range(4, fonts), *range(4)]]

    def test_an_archived_error_does_not_end_the_probes(self, tmp_path):
        dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(tmp_path)))
        asked = []
        dl.session.get = lambda url, **kwargs: asked.append(url) or _response(url, 503, b"x", **ARCHIVED)
        dl._check_and_remove_corrupted_fonts_in_css(_stylesheet(3)["http://example.com/s.css"].decode(), START)
        assert len(asked) == 3 and dl._probe_refusal is None

    def test_a_refused_font_is_probed_for_one_stylesheet_only(self, tmp_path):
        def asked_for_the_font(sheets):
            links = "".join(f'<link rel="stylesheet" href="/s{n}.css">' for n in range(sheets))
            pages = {"http://example.com/": f"<!DOCTYPE html><html><head>{links}</head></html>".encode()}
            font = _stylesheet(1)["http://example.com/s.css"]
            pages.update({f"http://example.com/s{n}.css": font for n in range(sheets)})
            return sum("f0.woff" in url for url in _run(tmp_path / str(sheets), _status(503), pages)[1])

        assert asked_for_the_font(4) == asked_for_the_font(1) > 0

    @pytest.mark.parametrize("max_files, probed", [(None, 3), (4, 3), (2, 2), (1, 1)])
    def test_only_font_rules_are_probed_and_only_up_to_max_files(self, tmp_path, max_files, probed):
        css = ".a{background:url(/icon.svg)} /* @font-face{src:url(/old.woff)} */ .b{mask:url(/m.svg)}"
        css += _stylesheet(3)["http://example.com/s.css"].decode()
        dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(tmp_path), max_files=max_files))
        asked = []
        dl.session.get = lambda url, **kwargs: asked.append(url.rsplit("/", 1)[-1]) or _response(url, 200, b"wOFF")
        dl._check_and_remove_corrupted_fonts_in_css(css, START)
        assert asked == [f"f{n}.woff" for n in range(probed)]

    def test_nothing_is_probed_once_max_files_is_reached(self, tmp_path):
        _, asked, _ = _run(tmp_path, _status(404), _stylesheet(8), max_files=2)
        assert [url for url in asked if ".woff" in url] == []


class _CutsBodies(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.hits += 1
        self.send_response(self.server.status)
        self.send_header("Content-Length", "2000")
        self.end_headers()
        self.wfile.write(b"x" * (500 if self.server.hits <= self.server.cuts else 2000))
        self.close_connection = True

    def log_message(self, *args):
        pass


@pytest.fixture
def cutting(tmp_path):
    """A downloader whose every request goes to a server that cuts bodies off."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _CutsBodies)
    server.status, server.cuts, server.hits = 200, 99, 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    dl = WaybackDownloader(Config(wayback_url=START, output_dir=str(tmp_path)))
    real = dl.session.get
    dl.session.get = lambda url, **kwargs: _as(url, real(f"http://127.0.0.1:{server.server_port}/", **kwargs))
    yield dl, server
    server.shutdown()
    server.server_close()


class TestCutBodies:
    @pytest.mark.parametrize(
        "cuts, hits, failure", [(0, 1, None), (1, 2, None), (2, 3, None), (3, 3, "connection"), (9, 3, "connection")]
    )
    def test_a_cut_file_is_asked_for_twice_more(self, cutting, cuts, hits, failure):
        dl, server = cutting
        server.cuts = cuts
        assert dl.download_file("http://example.com/a.png") == (None if failure else b"x" * 2000)
        assert server.hits == hits
        assert dl._last_failure == failure

    def test_a_cut_page_is_not_asked_for_again_without_if(self, cutting):
        dl, server = cutting
        assert dl.download_file("http://example.com/page") is None
        assert server.hits == 3 and dl._last_failure == "connection"

    def test_a_cut_404_page_is_a_missing_file(self, cutting):
        dl, server = cutting
        server.status = 404
        assert dl.download_file("http://example.com/a.png") is None
        # The capture and three other timestamps, once each.
        assert server.hits == 4 and dl._last_failure is None

    def test_another_cut_error_page_is_asked_for_once(self, cutting):
        dl, server = cutting
        server.status = 403
        assert dl.download_file("http://example.com/a.png") is None
        assert server.hits == 1


def _as(url, response):
    response.url = url
    return response
