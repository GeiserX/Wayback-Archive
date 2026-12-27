"""No page, stylesheet or script can stall the crawl.

Each input is of the kind that took quadratic or cubic time: a few KB of it
held a run for minutes. The sizes make that show (seconds each), while linear
work takes milliseconds.
"""

import html
import sys
import time

import pytest

from tests.fake_wayback import make
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

BASE = "http://example.com/d/p.html"
LIMIT = 5.0  # seconds of CPU


@pytest.fixture
def dl(tmp_path):
    config = Config(wayback_url="https://web.archive.org/web/20200101000000/http://example.com/", output_dir=tmp_path)
    downloader = WaybackDownloader(config)
    downloader.corrupted_fonts = {"http://example.com/d/bad.woff"}
    return downloader


def _page(dl, markup):
    return dl._process_html(markup, BASE)


def _refresh(dl, content):
    return _page(dl, f'<meta http-equiv="refresh" content="{html.escape(content)}">')


HOSTILE = {
    "unclosed url() in a stylesheet": lambda dl: dl._extract_css_urls("url(" + " " * 5000, BASE),
    "unclosed url() in a style attribute": lambda dl: _page(dl, f'<p style="background:url({" " * 5000}">x</p>'),
    "unclosed url() on a page with a base": lambda dl: _page(dl, f"<base href='/q/'><style>url({' ' * 4000}</style>"),
    "unclosed absolute url()": lambda dl: dl._rewrite_css_urls("url(/a" + " " * 240000, BASE, BASE),
    "unclosed relative url()": lambda dl: dl._rewrite_css_urls(
        "url(a" + " " * 240000 + "url(" + " " * 5000, BASE, BASE
    ),
    "unclosed url() in a font rule": lambda dl: dl._remove_corrupted_fonts_from_css(
        "@font-face{src:url(" + " " * 5000 + "}", BASE
    ),
    "unclosed comments": lambda dl: dl._extract_css_urls("/* " * 40000, BASE),
    "many different url()": lambda dl: dl._extract_css_urls("".join(f"url(i{n}.png)" for n in range(64000)), BASE),
    "spaces before a link": lambda dl: _page(dl, f'<a href="{" " * 14000}x">x</a>'),
    "closing brackets after a link": lambda dl: dl._extract_original_url_from_path(
        "/web/2020/http://example.com/" + ")" * 160000
    ),
    "spaces in a refresh": lambda dl: _refresh(dl, "0;url=" + " " * 5000 + "\nx\ny"),
    "extensions in an unclosed string": lambda dl: dl._extract_js_urls('"https://x/' + ".js" * 30000, BASE),
    "a long tag in a conditional comment": lambda dl: _page(
        dl, f"<!--[if IE]><{'a' * 80000}<x /web/2020/http://example.com/a.png <![endif]-->"
    ),
    "unclosed meta tags in an old charset": lambda dl: dl._decode_text(b"\xe9" + b"<meta" * 800000, None, True),
    "meta tags without a charset": lambda dl: dl._decode_text(
        (b"\xe9" + b"<meta" * 1100 + b"charset=" * 1400).ljust(330000, b"a"), None, True
    ),
    "a charset that no browser knows": lambda dl: dl._decode_text(
        b"<meta charset=punycode>-" + b"b" * 1000000 + b"\xe9", None, True
    ),
    "links in deeply nested tags": lambda dl: _page(dl, "<div>" * 5000 + "<a href=x>x</a>" * 5000),
    "links after unclosed font tags": lambda dl: _page(dl, "<li><font size=2><a href=x.html>x</a>\n" * 3000),
    "an external link around many elements": lambda dl: _page(
        dl, "<a href=http://other.example/>" + "<br>" * 40000 + "</a>"
    ),
    "a link of slashes": lambda dl: dl._output_relative_url(dl._get_local_path("http://example.com/" + "a/" * 60000)),
}


@pytest.mark.parametrize("hostile", HOSTILE.values(), ids=HOSTILE.keys())
def test_hostile_input_takes_linear_time(dl, hostile):
    tracer = sys.gettrace()
    sys.settrace(None)  # coverage counts lines, which costs more than the work
    try:
        start = time.process_time()
        hostile(dl)
        spent = time.process_time() - start
    finally:
        sys.settrace(tracer)
    assert spent < LIMIT


@pytest.mark.parametrize("redirect", [False, True])
def test_a_very_long_base_does_not_multiply_the_page(dl, redirect):
    """Half a page of base address, resolved for thousands of links, took gigabytes."""
    base = "http://example.com/" + "b" * 3000 + "/"
    if redirect:
        dl._last_final_url = "https://web.archive.org/web/20200101000000/" + base
    tag = "" if redirect else f"<base href='{base}'>"
    page, links = _page(dl, tag + "".join(f"<a href='{n}.html'>x</a>" for n in range(50)))
    assert links == [f"http://example.com/d/{n}.html" for n in range(50)]
    assert "<base" not in page


def test_hundreds_of_identical_nested_external_links(dl):
    """bs4 compares two tags by content, all the way down, unless their attributes differ."""
    page, links = _page(dl, "<a href=/x>x</a>" + "<b>y<a href=//other.example/>" * 300 + "</a></b>z" * 300)
    assert links == ["http://example.com/x"]
    assert "other.example" not in page and page.count("<b>") == 300


class TestTheSameReferencesAreFound:
    @pytest.mark.parametrize(
        "url", ['url( "/x.png" )', "url('/x.png' )", "url( /x.png )", "URL (/x.png)", 'url(" /x.png")']
    )
    def test_spaces_inside_url(self, dl, url):
        assert dl._extract_css_urls(url, BASE) == ["http://example.com/x.png"]

    @pytest.mark.parametrize("url", ['url( "/x.png" )', "url( /x.png )"])
    def test_spaces_inside_a_rewritten_url(self, dl, url):
        assert dl._rewrite_css_urls(url, BASE, BASE) == "url(../x.png)"

    @pytest.mark.parametrize("src", ['url( "bad.woff" )', "url(bad.woff )", 'url( " bad.woff")'])
    def test_a_corrupted_font_is_dropped(self, dl, src):
        css = f"@font-face{{src:{src} format('woff'),url(good.woff)}}"
        assert dl._remove_corrupted_fonts_from_css(css, BASE) == "@font-face{src:url(good.woff)}"

    def test_a_base_applies_inside_quotes(self, dl):
        page, links = _page(dl, "<base href='/q/'><style>a{b:url( 'x.png' )} c{d:url(y.png)}</style>")
        assert links == ["http://example.com/q/x.png", "http://example.com/q/y.png"]
        assert "url(../q/x.png)" in page and "url(../q/y.png)" in page

    def test_a_comment_opener_inside_an_address_hides_nothing(self, dl):
        assert dl._extract_css_urls("/* url(no.png) */ url(/a/*) url(b.png)", BASE) == [
            "http://example.com/a/*",
            "http://example.com/d/b.png",
        ]

    @pytest.mark.parametrize(
        "path, original",
        [
            ("/web/2020/http://e.com/File_(2).png", "http://e.com/File_(2).png"),
            (" url( ' /web/2020im_/http://e.com/a(b).png');", "http://e.com/a(b).png"),
            ("/web/2020/http://e.com/a).;)),", "http://e.com/a"),
            ("/web/2020/http://e.com/(a))", "http://e.com/(a)"),
        ],
    )
    def test_wayback_addresses(self, dl, path, original):
        assert dl._extract_original_url_from_path(path) == original

    @pytest.mark.parametrize("content", ["5; url='/x'", ' 5 , URL = "/x" ', "5;url=/x", "5;url=\n/x"])
    def test_a_refresh(self, dl, content):
        page, links = _refresh(dl, content)
        assert 'content="5; url=../x.html"' in page and links == ["http://example.com/x"]

    def test_assets_named_in_a_script(self, dl):
        js = 'a("http://example.com/a.png","http://example.com/b","http://example.com/c.css?v=1")'
        assert dl._extract_js_urls(js, BASE) == ["http://example.com/a.png", "http://example.com/c.css?v=1"]


def test_unfinished_expressions_in_a_script(tmp_path):
    dl = make({}, tmp_path)[0]
    script = "[=/]" * 250_000
    started = time.process_time()
    assert dl._without_js_comments(script) == script
    assert time.process_time() - started < 3
    assert dl._without_js_comments("a = b\n/ 2; x = /[/]*'/; // gone\nc") == "a = b\n/ 2; x = /[/]*'/;  \nc"


def test_unclosed_character_classes_are_not_minified(tmp_path):
    dl = make({}, tmp_path, minify_js=True)[0]
    script = "=/[" * 200_000
    started = time.process_time()
    assert dl._minify_js(script) == script
    assert time.process_time() - started < 2
    assert dl._minify_js("a = /[a-z]/ ;  b") == "a=/[a-z]/;b"
