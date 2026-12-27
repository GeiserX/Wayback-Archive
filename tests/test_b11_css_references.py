"""CSS references are found and written whole."""

import time

import pytest

from tests.fake_wayback import FONT_CSS, FONT_FILE, ORIGIN, REPLAY, Crawl, make, page

SHEET = ORIGIN + "/css/s.css"


def crawl(out, css, site=(), **options):
    return Crawl(
        {ORIGIN + "/": page("", '<link rel="stylesheet" href="css/s.css">'), SHEET: css, **dict(site)}, out, **options
    )


def rewrite(out, css, **options):
    return make({}, out, **options)[0]._rewrite_css_urls(css, SHEET, SHEET)


@pytest.mark.parametrize("relative_links", [True, False])
@pytest.mark.parametrize(
    "form", ["@import url(theme);", '@import "theme";', '@import"theme";', "@import url( 'theme' );"]
)
def test_an_import_without_extension_is_a_stylesheet(out, form, relative_links):
    site = {ORIGIN + "/css/theme": "a{background:url(b.png)}", ORIGIN + "/css/b.png": b"x"}
    r = crawl(out, form, site, make_internal_links_relative=relative_links)
    assert (out / "css/theme.css").exists() and (out / "css/b.png").exists()
    assert sorted(set(r.originals)) == sorted([ORIGIN + "/", SHEET, *site])
    if relative_links:
        assert "theme.css" in r["css/s.css"]


@pytest.mark.parametrize(
    "css,written",
    [
        ('url("/i.php?t=a b")', "?t=a%20b)"),
        ('url("/i.png?t=a(1)")', "?t=a%281%29)"),
        ('url("i.png?w=a(1)")', "?w=a%281%29)"),
        (f'url("{REPLAY}im_/http://other.test/a (1).png")', "url(http://other.test/a%20%281%29.png)"),
        ("url(/s.svg#icon )", "url(../s.svg#icon)"),
    ],
)
def test_a_written_url_is_one_token(out, css, written):
    assert rewrite(out, css).endswith(written)


def test_a_written_url_is_one_token_without_relative_links(out):
    css = rewrite(out, '@import "/a (1).css"; a{b:url("/img/a b.png")}', make_internal_links_relative=False)
    assert css == f'@import "{ORIGIN}/a%20%281%29.css"; a{{b:url({ORIGIN}/img/a%20b.png)}}'


def test_strings_of_an_image_set_are_files(out):
    css = 'a{b:-webkit-image-set("/i/a.webp" type("image/webp") 1x, url(/i/b.png) 2x, \'../i/c d.png\' 3x);content:"/no.png"}'
    r = crawl(out, css, {ORIGIN + p: b"x" for p in ("/i/a.webp", "/i/b.png", "/i/c d.png")})
    assert "Files failed: 0\n" in r.out and len(r.originals) == 5
    assert r["css/s.css"] == (
        "a{b:-webkit-image-set(url(../i/a.webp) type(\"image/webp\") 1x, url(../i/b.png) 2x, url('../i/c d.png') 3x);"
        'content:"/no.png"}'
    )


def test_a_data_uri_keeps_every_byte(out):
    css = "a{b:url(\"data:image/svg+xml,%3Csvg%3E%3Cg fill='url(%23grad)' filter='url(#f)'/%3E%3C/svg%3E\")}"
    r = crawl(out, css)
    assert r["css/s.css"] == css and r.originals == [ORIGIN + "/", SHEET]


def test_a_root_relative_google_font_is_asked_where_it_is_linked(out):
    path = FONT_FILE.removeprefix("https://fonts.gstatic.com")
    site = {
        ORIGIN + "/": page("", f'<link rel="stylesheet" href="{FONT_CSS}">'),
        FONT_CSS: f"@font-face{{src:url({path})}}",
        FONT_FILE: b"wOF2",
    }
    r = Crawl(site, out)
    assert (out / "fonts.gstatic.com" / path[1:]).read_bytes() == b"wOF2" and "Files failed: 0\n" in r.out


@pytest.mark.parametrize(
    "css",
    [
        "@import" + " " * 200_000,
        "@import url(" * 20_000,
        'image-set("' * 20_000,
        "image-set(" * 20_000,
        '"image-set(' * 20_000,
    ],
)
def test_time_is_linear(out, css):
    d, _ = make({}, out)
    start = time.perf_counter()
    d._extract_css_urls(css, SHEET)
    d._rewrite_css_urls(css, SHEET, SHEET)
    assert time.perf_counter() - start < 5
