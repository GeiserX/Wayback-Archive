"""Odd spellings of a URL are read as a browser reads them."""

import pytest

from tests.fake_wayback import ORIGIN, REPLAY, Crawl, make, page

PAGE = ORIGIN + "/docs/page.html"

SPELLINGS = [
    (f"{REPLAY}/{ORIGIN}/my photo.jpg", ORIGIN + "/my photo.jpg"),
    (f"{REPLAY}/{ORIGIN}/Bob's.html", ORIGIN + "/Bob's.html"),
    (f"{REPLAY}/{ORIGIN}/wiki/Inc.", ORIGIN + "/wiki/Inc."),
    (f"{REPLAY}/{ORIGIN}/File_(2).png", ORIGIN + "/File_(2).png"),
    (f"{REPLAY}/{ORIGIN}/page.html).", ORIGIN + "/page.html"),
    (f"url('{REPLAY}/{ORIGIN}/a.png') no-repeat", ORIGIN + "/a.png"),
    (f"url({REPLAY}/{ORIGIN}/a.png) no-repeat", ORIGIN + "/a.png"),
    ("images\\logo.gif", ORIGIN + "/docs/images/logo.gif"),
    ("\\about\\us.htm", ORIGIN + "/about/us.htm"),
    ("a.php?x=1\\2", ORIGIN + "/docs/a.php?x=1\\2"),
    ("http:\\\\example.com\\a.png", ORIGIN + "/a.png"),
    ("\\\\cdn.other.test\\a.png", "http://cdn.other.test/a.png"),
    ("/list?p=2 ", ORIGIN + "/list?p=2"),
    ("\n /list?p=2\t", ORIGIN + "/list?p=2"),
    ("/x\x1b]52;c;x\x07.png", ORIGIN + "/x%1B]52;c;x%07.png"),
    ("/y\x9b2J.png", ORIGIN + "/y%C2%9B2J.png"),
    ("/a\nb\t.png", ORIGIN + "/ab.png"),
]


@pytest.mark.parametrize("reference,url", SPELLINGS)
def test_the_link_and_the_request_agree(out, reference, url):
    d, _ = make({}, out)
    assert d._normalize_url(reference, PAGE) == url
    assert d._crawl_url(reference, PAGE) == url


def test_every_file_is_saved_and_linked(out):
    site = {
        ORIGIN + "/": page(
            f'<img src="images\\logo.gif"><img src="{REPLAY}im_/{ORIGIN}/my photo.jpg"><a href="\\up\\us.htm">u</a>'
            f'<a href="{REPLAY}/{ORIGIN}/Bob\'s.html">b</a><a href="/list?p=2 ">l</a>'
        ),
        ORIGIN + "/images/logo.gif": b"GIF89a",
        ORIGIN + "/my photo.jpg": b"jpg",
        ORIGIN + "/up/us.htm": page("us"),
        ORIGIN + "/Bob's.html": page("bob"),
        ORIGIN + "/list?p=2": page("list"),
    }
    r = Crawl(site, out)
    assert "Files failed: 0\n" in r.out and set(r.originals) == set(site)
    names = [p.name for p in out.glob("list__q*.html")]
    html = r["index.html"]
    assert len(names) == 1 and f'href="{names[0]}?p=2"' in html
    for link in ("images/logo.gif", "my%20photo.jpg", "up/us.htm", "Bob%27s.html"):
        assert f'"{link}"' in html


def test_a_backslash_does_not_make_another_host_internal(out):
    d, _ = make({}, out)
    assert not d._is_internal_url("\\\\cdn.other.test\\a.html") and not d._is_internal_url("http:\\\\other.test\\a")
    r = Crawl({ORIGIN + "/": page('<a href="\\\\other.test\\a.html">x</a>')}, out)
    assert r.originals == [ORIGIN + "/"]
