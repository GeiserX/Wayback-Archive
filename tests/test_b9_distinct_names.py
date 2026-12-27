"""Different URLs get different files."""

import re
from urllib.parse import unquote

import pytest

from tests.fake_wayback import ORIGIN, Crawl, local_path, make, page


def links(html):
    return re.findall(r'(?:href|src)="([^"?]+)', html)


@pytest.mark.parametrize(
    "paths",
    [
        ["/%EC%E8%F0.html", "/%E4%EE%EC.html"],
        ["/%EC%E8/a.html", "/%E4%EE/a.html"],
        ["/s?q=%E9", "/s?q=%E8"],
        ["/a;1.html", "/a;2.html"],
        ["/a.jpg;w=100", "/a.jpg;w=200", "/a.jpg"],
        ["/img;x.png", "/img;y.png"],
        ["/viewtopic.php?f=2&t=1", "/viewtopic.php?f=2&t=2", "/viewtopic.php?f=2"],
        ["/watch?v=a", "/watch?v=b"],
        ["/index.html?t=1", "/index.html?t=2"],
    ],
)
def test_each_url_is_fetched_and_linked_to_its_own_file(out, paths):
    site = {ORIGIN + p: f"<html>{p}</html>" if not re.search("jpg|png", p) else p.encode() for p in paths}
    r = Crawl({ORIGIN + "/": page("".join(f'<a href="{p}">x</a>' for p in paths)), **site}, out)
    assert "Files failed: 0\n" in r.out and set(r.originals) == {ORIGIN + "/", *site}
    found = links(r["index.html"])
    assert len(found) == len(paths)
    for path, link in zip(paths, found, strict=True):
        assert path in (out / unquote(link)).read_text().replace("&amp;", "&")


@pytest.mark.parametrize(
    "url,name",
    [
        ("/caf%e9.html", "caf%E9.html"),
        ("/%C3%A9/%E9.html", "é/%E9.html"),
        ("/%E4%B8%AD.html", "中.html"),
        ("/a;1.html", "a;1.html"),
        ("/page;jsessionid=AB12", "page.html"),
        ("/page.jsp;JSESSIONID=AB12?a=1", "page__q86eda770a6.jsp.html"),
        ("/style.css?ver=5", "style.css"),
        ("/page?_=5&nocache", "page.html"),
        ("/s?q=%C3%A9", "s__qebf6c981ff.html"),
    ],
)
def test_names(out, url, name):
    assert local_path(out, url) == name


def test_a_versioned_stylesheet_without_extension_is_one_file(out):
    head = '<link rel="stylesheet" href="/style?ver=5"><link rel="stylesheet" href="/style?ver=6">'
    head += '<script src="/js.php?v=1"></script>'
    r = Crawl(
        {ORIGIN + "/": page("", head), ORIGIN + "/style?ver=5": "a{color:red}", ORIGIN + "/js.php?v=1": "x()"}, out
    )
    assert links(r["index.html"]) == ["style.css", "style.css", "js.php.js"]
    assert r["style.css"] == "a{color:red}" and r["js.php.js"] == "x()" and "Files failed: 0\n" in r.out


def test_the_first_reference_decides_what_v_means(out):
    d, _ = make({}, out)
    first = d._get_local_path(ORIGIN + "/x?v=1", "page")
    assert first == d._get_local_path(ORIGIN + "/x?v=1", "stylesheet") == d._get_local_path(ORIGIN + "/x?v=1")
    d, _ = make({}, out)
    first = d._get_local_path(ORIGIN + "/x?v=1", "stylesheet")
    assert first.name == "x.css" and first == d._get_local_path(ORIGIN + "/x?v=1")


def test_a_stylesheet_named_by_a_parameter(out):
    r = Crawl(
        {
            ORIGIN + "/": page("", '<link rel="stylesheet" href="/x;a.css">'),
            ORIGIN + "/x;a.css": "a{background:url(/b.png)}",
            ORIGIN + "/b.png": b"x",
        },
        out,
    )
    assert r["x;a.css"] == "a{background:url(b.png)}" and (out / "b.png").exists()


@pytest.mark.parametrize("charset,escaped", [("windows-1251", "%EA%ED%E8%E3%E8"), ("koi8-r", "%CB%CE%C9%C7%C9")])
def test_a_query_is_sent_in_the_encoding_of_its_page(out, charset, escaped):
    body = f'<html><head><meta charset="{charset}"></head><body><a href="l.php?c=книги">к</a><a href="/u">u</a>'
    site = {
        ORIGIN + "/": body.encode(charset),
        ORIGIN + f"/l.php?c={escaped}": page("books"),
        # The next page is UTF-8: its queries are too.
        ORIGIN + "/u": page('<a href="l.php?c=é">e</a>'),
        ORIGIN + "/l.php?c=é": page("e"),
    }
    r = Crawl(site, out)
    assert "Files failed: 0\n" in r.out and set(r.originals) == set(site)
    assert "books" in r[links(r["index.html"])[0]]


def test_a_letter_the_encoding_lacks_is_sent_as_a_browser_sends_it(out):
    d, _ = make({}, out)
    d._page_charset = "cp1252"
    assert d._crawl_url("/é?q=éж#é", ORIGIN + "/") == ORIGIN + "/é?q=%E9%26%231078%3B"


@pytest.mark.parametrize("paths", [["/.a.png", "/_a.png"], ["/.t/a.png", "/_t/a.png"], ["/..x.png", "/.x.png"]])
def test_a_leading_dot_does_not_share_a_file_with_an_underscore(out, paths):
    names = [local_path(out, p) for p in paths]
    assert len(set(names)) == 2 and not any(part.startswith(".") for n in names for part in n.split("/"))
