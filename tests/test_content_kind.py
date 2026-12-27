"""What a file is comes from its content and its URL, not from the machine the run is on."""

import gzip
import mimetypes

import pytest

from tests.fake_wayback import ORIGIN, URL, Crawl, page

LINK = '<html xmlns="http://www.w3.org/1999/xhtml"><body><a href="/b">b</a></body></html>'
XHTML = f'<?xml version="1.0" encoding="iso-8859-1"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN">{LINK}'
SVG = '<?xml version="1.0"?><!-- a --><svg xmlns="http://www.w3.org/2000/svg"><foreignObject><html/></foreignObject></svg>'
RSS = '<?xml version="1.0"?><rss><channel><description>&lt;html&gt; <html/></description></channel></rss>'


class TestPages:
    @pytest.mark.parametrize(
        "body",
        [
            XHTML,
            '<?xml version="1.0"?><!-- a --> <!-- b -->' + LINK,
            "<!-- saved -->" + LINK,
            "\ufeff" + LINK,
            "<!Doctype Html>" + LINK,
            'Welcome to my page<br><a href="/b">b</a>',
        ],
    )
    def test_a_start_page_is_asked_for_once_and_its_links_followed(self, tmp_path, body):
        crawl = Crawl({ORIGIN + "/": body, ORIGIN + "/b": page("b")}, tmp_path)
        assert crawl.originals == [ORIGIN + "/", ORIGIN + "/b"]
        assert 'href="b.html"' in crawl["index.html"]

    def test_the_xml_declaration_goes_with_its_old_charset(self, tmp_path):
        html = Crawl({ORIGIN + "/": XHTML}, tmp_path)["index.html"]
        assert html.startswith("<!DOCTYPE html PUBLIC") and "iso-8859-1" not in html

    def test_a_page_in_utf_16_is_a_page(self, tmp_path):
        assert "b.html" in Crawl({ORIGIN + "/": LINK.encode("utf-16")}, tmp_path)["index.html"]

    def test_a_linked_xhtml_file_is_a_page(self, tmp_path):
        crawl = Crawl({ORIGIN + "/": page('<a href="/p.xhtml">p</a>'), ORIGIN + "/p.xhtml": XHTML}, tmp_path)
        assert ORIGIN + "/b" in crawl.originals

    def test_the_wayback_interface_is_not_taken_for_the_page(self, tmp_path):
        site = {ORIGIN + "/": "<html><head><title>Wayback Machine</title></head></html>"}
        assert Crawl(site, tmp_path).urls[1] == URL


@pytest.mark.parametrize(
    "body", [SVG, RSS, '{"html": "<b>x</b>"}', '[{"a": "<p>"}]', "%PDF-1.4\n%\xe2 <a>", "a,b\n1,2\n"]
)
@pytest.mark.parametrize("path", ["/download/12", "/get.php"])
def test_what_is_no_page_is_saved_as_it_came(tmp_path, path, body):
    crawl = Crawl({ORIGIN + "/": page(f'<a href="{path}">d</a>'), ORIGIN + path: body}, tmp_path)
    assert crawl[path[1:] + ".html"] == body


def test_an_image_without_extension_is_asked_for_once(tmp_path):
    crawl = Crawl({ORIGIN + "/": page('<img src="/thumb/3">'), ORIGIN + "/thumb/3": b"\x89PNG\r\n"}, tmp_path)
    assert [u for u in crawl.urls if "thumb" in u] == [URL.replace("/http", "im_/http") + "thumb/3"]


def test_the_types_of_the_machine_do_not_count(tmp_path, monkeypatch):
    table = mimetypes.MimeTypes()
    table.add_type("text/plain", ".css")
    monkeypatch.setattr(mimetypes, "_db", table)
    monkeypatch.setattr(mimetypes, "guess_type", table.guess_type)
    site = {
        ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'),
        ORIGIN + "/s.css": "a{background:url(/i.png)}",
    }
    crawl = Crawl(site, tmp_path)
    assert crawl["s.css"] == "a{background:url(i.png)}" and ORIGIN + "/i.png" in crawl.originals


class TestCompressedFiles:
    def crawl(self, out, path, body):
        return Crawl({ORIGIN + "/": page(f'<a href="{path}">x</a>'), ORIGIN + path: body}, out)

    @pytest.mark.parametrize("path", ["/manual.html.gz", "/site.css.gz"])
    def test_a_compressed_file_is_not_decoded_as_text(self, tmp_path, path):
        body = gzip.compress(b"<html>caf\xe9</html>", mtime=0)
        self.crawl(tmp_path, path, body)
        assert (tmp_path / path[1:]).read_bytes() == body

    def test_one_the_server_had_decompressed_is_still_a_stylesheet(self, tmp_path):
        assert self.crawl(tmp_path, "/s.css.gz", "a{b:url(/i.png)}")["s.css.gz"] == "a{b:url(i.png)}"


RSS = b"<rss><channel><link>http://example.com/</link><description><![CDATA[<b>x</b>]]></description></channel></rss>"


@pytest.mark.parametrize(
    "body, content_type",
    [
        (RSS, "application/rss+xml; charset=utf-8"),
        (RSS, "text/xml"),
        (b"cb({'a': '<p>x</p>'})", "application/javascript"),
        (b"use the <b> tag & more", "text/plain"),
    ],
)
def test_what_the_server_calls_no_page_is_saved_as_it_came(tmp_path, body, content_type):
    site = {ORIGIN + "/": page('<a href="/feed">f</a>'), ORIGIN + "/feed": (200, body, {"Content-Type": content_type})}
    Crawl(site, tmp_path)
    assert (tmp_path / "feed.html").read_bytes() == body


@pytest.mark.parametrize("content_type", ["", "text/html", "application/octet-stream", "application/x-httpd-php", "x"])
@pytest.mark.parametrize("body", [b"<title>Old</title><p>page", b"<html><p>page"])
def test_an_old_page_is_a_page_under_any_vague_type(tmp_path, body, content_type):
    run = Crawl({ORIGIN + "/": (200, body, {"Content-Type": content_type})}, tmp_path)
    assert 'charset="utf-8"' in run["index.html"]


def test_a_whole_page_sent_as_plain_text_is_a_page(tmp_path):
    run = Crawl({ORIGIN + "/": (200, b"<html><body><p>x</body></html>", {"Content-Type": "text/plain"})}, tmp_path)
    assert 'charset="utf-8"' in run["index.html"]
