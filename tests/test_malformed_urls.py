"""An address no parser accepts costs its own link, not the page."""

import pytest

from tests.fake_wayback import ORIGIN, REPLAY, Crawl, page

BAD = ["http://[bad", "//[logo]", "http://[x/y.png", f"{REPLAY}/http://[bad", "http://a\u2100b.com/"]
PLACES = [
    '<a href="{}">x</a>',
    '<area href="{}">',
    '<img src="{}">',
    '<img srcset="{} 2x">',
    '<iframe src="{}"></iframe>',
    '<script src="{}"></script>',
    '<link rel="stylesheet" href="{}">',
    '<link rel="icon" href="{}">',
    '<table background="{}"><tr><td></table>',
    '<div style="background:url({})"></div>',
    "<style>@import '{0}'; @font-face{{src:url({0})}} b{{background:url({0})}}</style>",
    '<svg><use xlink:href="{}#i"></use></svg>',
    '<video poster="{}" data-src="{}"></video>',
    '<form action="{}"></form>',
    '<meta http-equiv="refresh" content="5; url={}">',
    '<base href="{}">',
    "<!--[if IE]><script src='{}'></script><![endif]-->",
    "<script>x = 'https://web.archive.org/web/20200101000000/http://[bad/a.js'; y = '{}';</script>",
]


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("place", PLACES)
def test_the_other_links_of_the_page_work(tmp_path, place, bad):
    body = place.format(bad, bad) + '<a href="/b">b</a><img src="/ok.png">'
    crawl = Crawl({ORIGIN + "/": page(body), ORIGIN + "/b": page("b"), ORIGIN + "/ok.png": b"\x89PNG"}, tmp_path)
    assert crawl.err is None and "Files failed: 0" in crawl.out
    assert sorted(crawl.originals) == [ORIGIN + "/", ORIGIN + "/b", ORIGIN + "/ok.png"]
    assert 'href="b.html"' in crawl["index.html"]


def test_a_stylesheet_keeps_its_other_references(tmp_path):
    css = "@font-face{src:url(http://[bad/f.woff)} a{background:url(//[x])} b{background:url(/ok.png)}"
    site = {ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'), ORIGIN + "/s.css": css}
    assert "url(ok.png)" in Crawl(site, tmp_path)["s.css"]


def test_the_malformed_link_stays_as_written(tmp_path):
    html = Crawl({ORIGIN + "/": page('<img src="http://[your-site]/a.png">')}, tmp_path)["index.html"]
    assert 'src="http://[your-site]/a.png"' in html
