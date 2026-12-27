"""Where the fix of one part meets the fix of another."""

import gzip
import io

import requests
from urllib3.response import HTTPResponse

from tests.fake_wayback import FONT_FILE, ORIGIN, Crawl, make, page

BROKEN = b"<!DOCTYPE html><html><body>404</body></html>"
LIVE = FONT_FILE  # the live copy has the same address, asked for without the archive's prefix


def test_a_broken_font_is_asked_for_once(tmp_path):
    css = "@font-face{src:url(/bad.woff2),url(/good.woff)}"
    site = {ORIGIN + "/": page("", f"<style>{css}</style>"), ORIGIN + "/bad.woff2": BROKEN, ORIGIN + "/good.woff": b"w"}
    crawl = Crawl(site, tmp_path)
    assert sorted(crawl.originals) == [ORIGIN + "/", ORIGIN + "/bad.woff2", ORIGIN + "/good.woff"]
    assert "Files failed: 1\n" in crawl.out and "Corrupted fonts detected and removed: 1\n" in crawl.out
    assert "bad.woff2" not in crawl["index.html"] and not (tmp_path / "bad.woff2").exists()


def test_a_font_recovered_live_by_the_probe_is_not_fetched_again(tmp_path):
    site = {ORIGIN + "/": page("", f"<style>@font-face{{src:url({FONT_FILE})}}</style>")}
    d, seen = make(site, tmp_path)
    archive = d.session.get

    def get(url, **kwargs):
        site[FONT_FILE] = BROKEN if "web.archive.org" in url else b"wOF2 live"
        return archive(url, **kwargs)

    d.session.get = get
    d.download()
    fonts = [url for url, _ in seen if url.endswith(FONT_FILE)]
    assert len(fonts) == 2 and fonts[1] == LIVE
    assert (tmp_path / "fonts.gstatic.com/s/r.woff2").read_bytes() == b"wOF2 live"
    assert "fonts.gstatic.com/s/r.woff2" in (tmp_path / "index.html").read_text()


def test_a_font_cut_during_its_probe_is_listed_as_incomplete(tmp_path, capsys):
    d, _ = make({ORIGIN + "/": page("", "<style>@font-face{src:url(/f.woff)}</style>")}, tmp_path)
    archive = d.session.get

    def get(url, **kwargs):
        if not url.endswith("/f.woff"):
            return archive(url, **kwargs)
        response = requests.Response()
        response.status_code, response.url = 200, url
        response.headers["Content-Encoding"] = "gzip"
        body = io.BytesIO(gzip.compress(b"wOFF" + bytes(range(200)))[:120])
        response.raw = HTTPResponse(body=body, headers=response.headers, preload_content=False, decode_content=False)
        return response

    d.session.get = get
    d.download()
    assert (tmp_path / "f.woff").read_bytes().startswith(b"wOFF")
    assert "Incomplete files: 1" in capsys.readouterr().out


def test_a_style_block_loses_a_broken_font_when_a_limited_run_goes_on(tmp_path):
    css = "@font-face{font-family:A;src:url(/bad.woff2),url(/good.woff)}"
    site = {
        ORIGIN + "/": page("é", f"<style>{css}</style>"),
        ORIGIN + "/bad.woff2": BROKEN,
        ORIGIN + "/good.woff": b"w",
    }
    assert "bad.woff2" in Crawl(site, tmp_path, max_files=1)["index.html"]
    resumed = Crawl(site, tmp_path)["index.html"]
    assert "bad.woff2" not in resumed and "good.woff" in resumed and "é" in resumed


def test_a_wiki_page_about_an_image_waits_with_the_pages(tmp_path):
    body = '<a href="/wiki/File:Cat.jpg">cat</a><a href="/b">b</a><img src="/x.png">'
    names = ["/", "/wiki/File:Cat.jpg", "/b"]
    crawl = Crawl({**{ORIGIN + n: page(body) for n in names}, ORIGIN + "/x.png": b"\x89PNG"}, tmp_path)
    assert crawl.originals == [ORIGIN + n for n in ("/", "/x.png", "/wiki/File:Cat.jpg", "/b")]


def test_a_query_is_sent_in_the_charset_of_a_page_that_names_an_unknown_one(tmp_path):
    body = '<html><head><meta charset="x-none"></head><body><a href="/s?q=ma\xf1ana">m</a></body></html>'
    crawl = Crawl({ORIGIN + "/": body.encode("latin-1")}, tmp_path)
    assert ORIGIN + "/s?q=ma%F1ana" in crawl.originals


def test_a_stylesheet_called_dot_css_is_read_as_one(tmp_path):
    site = {
        ORIGIN + "/": page("", '<link rel="stylesheet" href="/.css">'),
        ORIGIN + "/.css": "b{background:url(/i.png)}",
    }
    assert ORIGIN + "/i.png" in Crawl(site, tmp_path).originals


def test_an_imported_stylesheet_inlined_in_css_costs_no_memory(tmp_path):
    import tracemalloc

    d, _ = make({}, tmp_path)
    css = '@import url("data:text/css;base64,' + "A" * 2_000_000 + '");b{background:url(/i.png)}'
    tracemalloc.start()
    d._extract_css_urls(css, ORIGIN + "/s.css")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 30_000_000
