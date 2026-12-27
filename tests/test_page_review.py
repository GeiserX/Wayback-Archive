"""What a page says it loads is read once, against the right address, and nothing else is taken for it."""

import io
import re

import pytest
import requests
from bs4 import BeautifulSoup
from urllib3.response import HTTPResponse

from tests.fake_wayback import ORIGIN, REPLAY, Crawl, make, page, saved_html

# What every recorded replay page has in its head, on the archive's host or, as replay wrote it before, by its path.
ADDED = """<script src="{0}/_static/js/bundle-playback.js?v=1"></script><script src="{0}/_static/js/wombat.js?v=1"></script>
<script>window.RufflePlayer=window.RufflePlayer||{{}};window.RufflePlayer.config={{"autoplay": "on", "showSwfDownload": true}};</script>
<script src="{0}/_static/ruffle/0.7.1/ruffle.js"></script>
<link rel="stylesheet" href="{0}/_static/css/banner-styles.css?v=1"><link rel="stylesheet" href="{0}/_static/css/iconochive.css">"""


def crawl_at(out, how, body, head="", site=None, **options):
    """Crawl a page at /docs that is plain, redirects to /docs/, or has <base href="/docs/">, and the files it names."""
    base = '<base href="/docs/">' if how == "base" else ""
    site = {ORIGIN + "/": page('<a href="/docs">d</a>'), ORIGIN + "/docs": page(body, base + head), **(site or {})}
    if how == "redirect":
        site[ORIGIN + "/docs/"] = site[ORIGIN + "/docs"]
        site[ORIGIN + "/docs"] = (302, b"", {"Location": f"https://web.archive.org{REPLAY}if_/{ORIGIN}/docs/"})
    r = Crawl(site, out, **options)
    folder = "/" if how == "plain" else "/docs/"
    known = {ORIGIN + "/", ORIGIN + "/docs", ORIGIN + "/docs/"}
    return r["docs.html"], [u for u in r.originals if u not in known], ORIGIN + folder


WAYS = ["plain", "redirect", "base"]


@pytest.mark.parametrize("host", ["https://web-static.archive.org", "//web.archive.org", ""])
@pytest.mark.parametrize("how", WAYS)
def test_what_wayback_adds_is_removed_from_every_page(out, how, host):
    html, asked, _ = crawl_at(out, how, "<p>x</p>", ADDED.format(host))
    assert "_static" not in html and "RufflePlayer" not in html and asked == []


@pytest.mark.parametrize("how", WAYS)
def test_a_static_folder_of_the_site_stays(out, how):
    names = ["css/theme.css", "js/theme.js", "images/logo.png", "ruffle/a.js", "js/ruffle/ruffle.css"]
    tags = '<link rel="stylesheet" href="/_static/{}"><script src="/_static/{}"></script><img src="/_static/{}">'
    body = tags.format(*names[:3]) + f'<script src="/_static/{names[3]}"></script>'
    body += f'<link rel="stylesheet" href="/_static/{names[4]}">'
    files = {f"{ORIGIN}/_static/{name}": b"x{}" for name in names}
    html, asked, _ = crawl_at(out, how, body, ADDED.format(""), files)
    assert sorted(asked) == sorted(files) and html.count("_static/") == 5


ONE_FILE = [
    ("<div data-srcset='{}'></div>", "data-srcset"),
    ("<div data-lazy-srcset='{}'></div>", "data-lazy-srcset"),
    ("<img srcset='{}'>", "srcset"),
    ("<link rel='preload' as='image' imagesrcset='{}'>", "imagesrcset"),
    ("<img src='{}'>", "src"),
    ("<video poster='{}'></video>", "poster"),
    ("<table background='{}'></table>", "background"),
    ("<div background='{}'></div>", "background"),
    ("<object data='{}'></object>", "data"),
    *((f"<div {name}='{{}}'></div>", name) for name in ("data-src", "data-bg", "data-background")),
    *((f"<img {name}='{{}}'>", name) for name in ("data-src", "data-lazy-src", "data-original", "data-href")),
]


@pytest.mark.parametrize("written", ["photo.jpg?w=200", ".thumbs/a.jpg", "/a/b.jpg", ORIGIN + "/c.jpg?w=1"])
@pytest.mark.parametrize("how", WAYS)
def test_a_reference_is_rewritten_once(out, how, written):
    for number, (tag, name) in enumerate(ONE_FILE):
        folder = "/docs/" if how != "plain" else "/"
        url = written if "://" in written else ORIGIN + (written if written[0] == "/" else folder + written)
        html, asked, _ = crawl_at(out / str(number), how, tag.format(written), "", {url: b"x"})
        assert asked == [url], tag
        value = BeautifulSoup(html, "lxml").find(attrs={name: True})[name]
        assert (out / str(number) / value.partition("?")[0]).read_bytes() == b"x", tag


@pytest.mark.parametrize("name", ["data-bg", "data-background", "data-src", "data-image", "data-original"])
@pytest.mark.parametrize("how", WAYS)
def test_a_url_function_in_a_data_attribute(out, how, name):
    body = f"""<div {name}="url(a.png)"></div><p {name}=" URL('/b.png') "></p>"""
    folder = "" if how == "plain" else "docs/"
    files = {f"{ORIGIN}/{folder}a.png": b"x", ORIGIN + "/b.png": b"x"}
    html, asked, _ = crawl_at(out, how, body, "", files)
    assert sorted(asked) == sorted(files) and "%28" not in html
    assert re.sub("['\"]", "", " ".join(re.findall(r"url\([^)]*\)", html))) == f"url({folder}a.png) url(b.png)"


@pytest.mark.parametrize(
    "tag",
    [
        '<blockquote cite="Smith 2020">x</blockquote>',
        '<blockquote cite="Smith">x</blockquote>',
        '<q cite="ibid., p. 4">x</q>',
        '<img alt="" longdesc="A red house">',
        '<div data-background="dark"></div>',
        '<div data-src="slide-1"></div>',
        '<div data-original="A title"></div>',
    ],
)
@pytest.mark.parametrize("how", WAYS)
def test_words_are_no_address(out, how, tag):
    html, asked, _ = crawl_at(out, how, tag)
    assert tag.removesuffix(">").partition(">")[0] in html and asked == []


@pytest.mark.parametrize("how", WAYS)
def test_a_citation_that_is_an_address_is_followed(out, how):
    source = {ORIGIN + "/source.html": page("s")}
    html, asked, _ = crawl_at(out, how, '<q cite="/source.html">x</q>', "", source)
    assert 'cite="source.html"' in html and asked == [ORIGIN + "/source.html"]


def test_an_empty_compressed_file_is_complete(out, capsys):
    dl, asked = make({ORIGIN + "/": page("", '<link rel="stylesheet" href="/e.css">')}, out)
    get, hits = dl.session.get, []

    def served(url, **kwargs):
        if not url.endswith("/e.css"):
            return get(url, **kwargs)
        hits.append(url)
        answer = requests.Response()
        answer.status_code, answer.url = 200, url
        answer.headers["Content-Encoding"] = "gzip"
        answer.raw = HTTPResponse(
            body=io.BytesIO(b""), headers=answer.headers, preload_content=False, decode_content=False
        )
        return answer

    dl.session.get = served
    dl.download()
    assert len(hits) == 1 and "Incomplete" not in capsys.readouterr().out
    assert (out / "e.css").read_bytes() == b""


@pytest.mark.parametrize("relative", [True, False])
def test_a_script_that_sends_the_reader_on_keeps_the_place(out, relative):
    to = f"https://web.archive.org{REPLAY}/{ORIGIN}/about#/team"
    body = (
        f"""<script>location.href = "{to}"; x = "{to.replace("/", chr(92) + "/").replace("about", "i.svg")}"</script>"""
    )
    html = saved_html(out, body, site={ORIGIN + "/about": page("a")}, make_internal_links_relative=relative)
    start = "" if relative else ORIGIN + "/"
    assert f'location.href = "{start}about{".html" if relative else ""}#/team"' in html
    assert ('x = "i.svg#\\/team"' if relative else "i.svg#\\/team") in html


@pytest.mark.parametrize("block", [False, True])
def test_a_font_found_broken_after_a_refused_check_leaves_the_css(out, block):
    """The check at the stylesheet was refused, and the download later got the archive's error page."""
    css = "@font-face{src:url(ok.woff),url(bad.woff)}"
    start = page("", f"<style>{css}</style>" if block else '<link rel="stylesheet" href="/s.css">')
    site = {ORIGIN + "/": start, ORIGIN + "/s.css": css, ORIGIN + "/ok.woff": b"wOFF", ORIGIN + "/bad.woff": b"<html>"}
    d, _ = make(site, out)
    get, refused = d.session.get, []

    def refuse_the_check(url, **kwargs):
        response = get(url, **kwargs)
        if kwargs.get("timeout") == 5 and url.endswith("ok.woff"):
            refused.append(url)
            response.status_code = 429
        return response

    d.session.get = refuse_the_check
    d.download()
    assert len(refused) == 1 and "src:url(ok.woff)}" in (out / ("index.html" if block else "s.css")).read_text()
