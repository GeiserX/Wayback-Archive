"""A saved page has to work when it is opened from disk, where nothing but the file speaks for it."""

import pytest
from bs4 import BeautifulSoup

from tests.fake_wayback import FONT_CSS, ORIGIN, Crawl, page, saved_html

SRI = 'crossorigin="anonymous" integrity="sha256-AAAA"'


class TestTagsOfLocalFiles:
    @pytest.mark.parametrize(
        "tag",
        [
            f'<link rel="stylesheet" href="/a.css" {SRI}>',
            f'<link rel="preload" as="font" href="/a.woff2" {SRI}>',
            f'<script src="/a.js" {SRI}></script>',
            f'<img src="/a.png" {SRI}>',
            f'<video {SRI}><source src="{ORIGIN}/a.mp4"></video>',
        ],
    )
    def test_no_cors_request_and_no_stale_hash(self, tmp_path, tag):
        html = saved_html(tmp_path, tag)
        assert "crossorigin" not in html and "integrity" not in html

    @pytest.mark.parametrize(
        "tag",
        [
            f'<link rel="stylesheet" href="{FONT_CSS}" {SRI}>',
            f'<script src="https://cdn.other.com/a.js" {SRI}></script>',
            f'<link rel="stylesheet" href="//cdn.other.com/a.css" {SRI}>',
        ],
    )
    def test_a_remote_file_keeps_both(self, tmp_path, tag):
        html = saved_html(tmp_path, tag)
        assert "crossorigin" in html and "integrity" in html

    def test_a_link_to_the_live_site_keeps_both(self, tmp_path):
        html = saved_html(tmp_path, f'<script src="/a.js" {SRI}></script>', make_internal_links_relative=False)
        assert "crossorigin" in html and "integrity" in html

    def test_the_charset_attribute_follows_the_saved_file(self, tmp_path):
        crawl = Crawl(
            {
                ORIGIN + "/": page(
                    '<script charset="windows-1251" src="/m.js"></script>'
                    '<script charset="windows-1251" src="https://other.com/m.js"></script>',
                    '<link rel="stylesheet" charset="windows-1251" href="/m.css">',
                ),
                ORIGIN + "/m.js": (
                    200,
                    'alert("Привет")'.encode("cp1251"),
                    {"Content-Type": "text/javascript; charset=windows-1251"},
                ),
            },
            tmp_path,
        )
        soup = BeautifulSoup(crawl["index.html"], "lxml")
        assert [tag["charset"] for tag in soup.find_all("script")] == ["utf-8", "windows-1251"]
        assert soup.link["charset"] == "utf-8"
        assert crawl["m.js"] == 'alert("Привет")'


class TestDeclaredCharset:
    @pytest.mark.parametrize(
        "body",
        [
            b"<!DOCTYPE html><html><head><title>Caf\xe9</title></head><body>Espa\xf1a</body></html>",
            b"<!DOCTYPE html><p>Espa\xf1a</p>",
        ],
    )
    def test_a_page_that_names_none_gets_one(self, tmp_path, body):
        answer = (200, body, {"Content-Type": "text/html; charset=iso-8859-1"})
        html = Crawl({ORIGIN + "/": answer}, tmp_path)["index.html"]
        assert '<html><head><meta charset="utf-8"/>' in html and "España" in html

    @pytest.mark.parametrize(
        "meta",
        [
            '<meta charset="iso-8859-1">',
            '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">',
        ],
    )
    def test_a_page_that_names_one_keeps_only_that(self, tmp_path, meta):
        html = saved_html(tmp_path, "x", meta)
        assert html.count("<meta") == 1 and "utf-8" in html and "iso-8859-1" not in html


@pytest.mark.parametrize("name", ["Content-Security-Policy", "content-security-policy"])
def test_a_content_security_policy_does_not_block_the_saved_files(tmp_path, name):
    html = saved_html(tmp_path, "x", f'<meta http-equiv="{name}" content="default-src {ORIGIN}">')
    assert "default-src" not in html


def test_code_in_xmp_is_not_escaped_and_other_text_still_is(tmp_path):
    html = saved_html(tmp_path, "<xmp><b>bold</b> & more</xmp><p>1 &lt; 2 &amp; 3</p>")
    assert "<xmp><b>bold</b> & more</xmp>" in html
    assert "<p>1 &lt; 2 &amp; 3</p>" in html
