"""Redirects of the Wayback Machine: followed one by one, each checked first."""

import gzip
import http.server
import threading

import pytest
import requests

from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

ARCHIVE = "https://web.archive.org"
START = f"{ARCHIVE}/web/20200101000000im_/http://example.com/a.png"
FINAL = "/web/20200101000000im_/http://example.com/final.png"


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.seen.append((self.headers["Host"].split(":")[0], self.path))
        self.server.logins.append(self.headers["Authorization"])
        self.server.connections.add(self.client_address)
        status, headers, body = self.server.answer(self.path)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # the client hung up on a body it does not want

    def log_message(self, *args):
        pass


@pytest.fixture
def archive():
    """A loopback server that is every host: requests reach it as an HTTP proxy
    would, so the host each request was meant for is seen."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.handle_error = lambda *args: None  # a client that hung up is expected here
    server.seen, server.logins, server.connections = [], [], set()
    server.answer = lambda path: (200, {}, b"PNG")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def dl(archive, tmp_path, monkeypatch):
    config = Config(wayback_url=f"{ARCHIVE}/web/20200101000000/http://example.com/", output_dir=str(tmp_path))
    downloader = WaybackDownloader(config)
    real = requests.adapters.HTTPAdapter.send

    def send(self, request, **kwargs):
        """Any host is the loopback server; the answer keeps the URL it was asked as."""
        asked, host = request.url, requests.utils.urlparse(request.url).hostname
        path = asked.split(host, 1)[1]
        request.url, request.headers["Host"] = f"http://127.0.0.1:{archive.server_port}{path}", host
        response = real(self, request, **kwargs)
        response.url = request.url = asked
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return downloader


def _redirecting(location, body=b"", **headers):
    def answer(path):
        if path.endswith("/a.png"):
            return 302, {"Location": location, **headers}, body
        return 200, {}, b"PNG"

    return answer


class TestEachHopIsChecked:
    @pytest.mark.parametrize(
        "location",
        [
            "http://169.254.169.254/latest/meta-data/",
            "https://example.com/a",
            "//example.com/a",
            "http://web.archive.org@10.0.0.1/",
            "http://10.0.0.1\\.web.archive.org/",
            "https://web.archive.org.example.com/",
        ],
    )
    def test_another_host_is_never_asked(self, archive, dl, location):
        archive.answer = _redirecting(location)
        assert dl.download_file("http://example.com/a.png") is None
        assert {host for host, _ in archive.seen} == {"web.archive.org"}
        assert len(archive.seen) == 1

    def test_a_detour_over_another_host_is_not_taken(self, archive, dl):
        """That host answered with a redirect back, and the final URL looked right."""

        def answer(path):
            if path == "/bounce":
                return 302, {"Location": ARCHIVE + FINAL}, b""
            return _redirecting("http://internal.example/bounce")(path)

        archive.answer = answer
        assert dl.download_file("http://example.com/a.png") is None
        assert archive.seen == [("web.archive.org", START.removeprefix(ARCHIVE))]

    @pytest.mark.parametrize("location", [ARCHIVE + FINAL, FINAL, "//web.archive.org" + FINAL])
    def test_a_redirect_inside_the_archive_is_followed(self, archive, dl, location):
        archive.answer = _redirecting(location)
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert dl._last_final_url == ARCHIVE + FINAL
        assert len(archive.seen) == 2

    def test_query_parameters_go_to_the_first_url_only(self, archive, dl):
        archive.answer = lambda path: (
            (302, {"Location": "/cdx/2"}, b"") if path.startswith("/cdx/1") else (200, {}, b"")
        )
        dl._wayback_get(ARCHIVE + "/cdx/1", params={"url": "x"}, timeout=5)
        assert [path for _, path in archive.seen] == ["/cdx/1?url=x", "/cdx/2"]

    PREFIX = "/web/2019im_/http://example.com/"

    @pytest.mark.parametrize(
        "location",
        [
            ARCHIVE + "/save/http://other.example/",
            "https://archive.org/offline.html",
            "/",
            "/web/http://example.com/final.png",
            "/web/2019im_/http:/example.com/../../../../save/http://other.example/",
            "/web/2019im_/http:/example.com/%2e%2e/%2E%2E/.%2e/%2e./save/http://other.example/",
        ],
    )
    def test_a_page_that_is_no_capture_is_never_asked(self, archive, dl, location):
        archive.answer = _redirecting(location)
        assert dl.download_file("http://example.com/a.png") is None
        assert len(archive.seen) == 1

    @pytest.mark.parametrize("dots", ["../" * 7, "%2e%2E/" * 7, "x/../" + ".%2e/" * 7])
    @pytest.mark.parametrize("start", ["", ARCHIVE, "//web.archive.org"])
    def test_dots_stay_inside_the_archived_url(self, archive, dl, start, dots):
        archive.answer = _redirecting(start + self.PREFIX + dots + "save/http://other.example/")
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert [path for _, path in archive.seen][1:] == [self.PREFIX + "save/http://other.example/"]

    @pytest.mark.parametrize("location", ["", "  "])
    def test_an_empty_location_is_no_redirect(self, archive, dl, location):
        archive.answer = _redirecting(location)
        dl.download_file("http://example.com/a.png")
        assert len(archive.seen) == 1

    @pytest.mark.parametrize("host", ["web.archive.org", "archive.org"])
    def test_only_a_capture_url_is_asked_as_it_stands(self, dl, host):
        """A start page that is itself a capture of web.archive.org makes its links internal."""
        convert = dl._convert_to_wayback_url_with_timestamp
        assert convert(f"https://{host}/web/2019/http://a.example/") == f"https://{host}/web/2019/http://a.example/"
        saving = f"https://{host}/save/http://a.example/"
        assert convert(saving) == f"{ARCHIVE}/web/20200101000000/{saving}"

    def test_a_redirect_loop_ends(self, archive, dl):
        archive.answer = _redirecting(START)
        with pytest.raises(requests.exceptions.TooManyRedirects):
            dl._wayback_get(START, timeout=5)
        assert len(archive.seen) == dl.MAX_REDIRECTS + 1


class TestHopsAreAskedPolitely:
    """The waits and retries of web.archive.org also hold where a redirect leads."""

    @pytest.mark.parametrize("host", ["https://archive.org", "http://archive.org", "http://web.archive.org"])
    @pytest.mark.parametrize("status, headers", [(429, {"Retry-After": "0"}), (503, {})])
    def test_a_refused_hop_is_retried(self, archive, dl, host, status, headers):
        def answer(path):
            if path.endswith("/a.png"):
                return 302, {"Location": host + FINAL}, b""
            refuse = sum(seen == path for _, seen in archive.seen) == 1
            return (status, headers, b"") if refuse else (200, {}, b"PNG")

        archive.answer = answer
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert len(archive.seen) == 3

    def test_a_location_that_is_not_utf8_is_a_failed_file(self, archive, dl, capsys):
        archive.answer = _redirecting("/web/2020im_/http://example.com/caf\xe9.png")  # sent as latin-1
        closed = []
        real = requests.Response.close
        dl.session.hooks["response"].append(
            lambda response, **kwargs: setattr(response, "close", lambda: closed.append(1) or real(response))
        )
        assert dl.download_file("http://example.com/a.png") is None
        assert "not valid UTF-8" in capsys.readouterr().out
        assert len(archive.seen) == 1 and closed


class TestHopBodiesAreDropped:
    def test_a_huge_body_is_not_read_into_memory(self, archive, dl, monkeypatch):
        """10 MB in a 10 KB gzip body: requests expanded it whole, past the size cap."""
        archive.answer = _redirecting(FINAL, gzip.compress(b"A" * 10_000_000), **{"Content-Encoding": "gzip"})
        read = []
        real = requests.Response.iter_content

        def spy(self, *args, **kwargs):
            for chunk in real(self, *args, **kwargs):
                read.append(len(chunk))
                yield chunk

        monkeypatch.setattr(requests.Response, "iter_content", spy)
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert sum(read) == len(b"PNG")

    def test_a_live_cdn_redirect_is_not_read_either(self, archive, dl, monkeypatch):
        archive.answer = _redirecting("https://example.com/", b"A" * 1000)
        monkeypatch.setattr(requests.Response, "iter_content", lambda *a, **k: pytest.fail("read"))
        assert dl._fetch_from_live_cdn("https://code.jquery.com/a.png") is None
        assert [host for host, _ in archive.seen] == ["code.jquery.com"]

    def test_a_short_body_keeps_the_connection(self, archive, dl):
        archive.answer = _redirecting(FINAL, b"<html>moved</html>")
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert len(archive.connections) == 1


class TestOnlyTheWantedEnvironmentIsUsed:
    @pytest.mark.parametrize("entry", ["default", "machine web.archive.org", "machine code.jquery.com"])
    def test_no_netrc_login_is_sent(self, archive, dl, tmp_path, monkeypatch, entry):
        netrc = tmp_path / "netrc"
        netrc.write_text(f"{entry} login someone password secret\n")
        netrc.chmod(0o600)
        monkeypatch.setenv("NETRC", str(netrc))
        archive.answer = _redirecting(FINAL)
        assert dl.download_file("http://example.com/a.png") == b"PNG"
        assert dl._fetch_from_live_cdn("https://code.jquery.com/b.js") == b"PNG"
        assert archive.logins == [None, None, None]

    def test_proxy_and_certificates_still_come_from_the_environment(self, dl, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://user:pass@127.0.0.1:9")
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/some/ca.pem")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        sent = {}

        def send(self, request, **kwargs):
            sent.update(kwargs)
            raise requests.exceptions.ConnectionError("not sent")

        monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
        assert dl.download_file("http://example.com/a.png") is None
        assert sent["proxies"]["https"] == "http://user:pass@127.0.0.1:9"
        assert sent["verify"] == "/some/ca.pem"
