"""Pages end in .html, stylesheets in .css, and files keep their name."""

import re

import pytest

from tests.fake_wayback import ORIGIN, Crawl, local_path, make, page


@pytest.mark.parametrize(
    "path,name",
    [
        ("/wiki/Dr._Who", "wiki/Dr._Who.html"),
        ("/release/2.0", "release/2.0.html"),
        ("/release/2.0/", "release/2.0/index.html"),
        ("/old.php3", "old.php3.html"),
        ("/list.do", "list.do.html"),
        ("/about.xhtml", "about.xhtml.html"),
        ("/cgi-bin/news.py", "cgi-bin/news.py.html"),
        ("/wiki/File:Cat.jpg", "wiki/File_Cat.jpg.html"),
        ("/wiki/Datei%3ACat.jpg", "wiki/Datei_Cat.jpg.html"),
        ("/wiki/File_talk:Cat.jpg", "wiki/File_talk_Cat.jpg.html"),
        ("/shots/12:30.jpg", "shots/12_30.jpg"),
        ("/a:b.jpg", "a_b.jpg"),
        ("/index.htm", "index.htm"),
        *(
            (f"/get/a.{e}", f"get/a.{e}")
            for e in "rar dmg flac 7z jar map dat glb js.map tar.gz PDF torrent el".split()
        ),
    ],
)
def test_local_name(out, path, name):
    assert local_path(out, path) == name


def test_the_names_do_not_depend_on_the_machine(out, monkeypatch):
    import mimetypes

    monkeypatch.setattr(mimetypes, "guess_type", lambda *a, **k: ("text/html", None))
    assert local_path(out, "/a.rar") == "a.rar" and local_path(out, "/v1.2") == "v1.2.html"


def test_pages_with_a_dot_are_pages(out):
    paths = ["/wiki/Dr._Who", "/release/2.0", "/release/2.0/", "/about.xhtml", "/cgi-bin/news.py", "/wiki/File:Cat.jpg"]
    site = {ORIGIN + p: page('<a href="/last">l</a>' if p == "/wiki/File:Cat.jpg" else "x") for p in paths}
    site[ORIGIN + "/"] = page("".join(f'<a href="{p}">x</a>' for p in paths) + '<img src="/wiki/Cat.jpg">')
    site[ORIGIN + "/wiki/Cat.jpg"] = b"\xff\xd8\xff"
    site[ORIGIN + "/last"] = page("last")
    r = Crawl(site, out)
    assert "Files failed: 0\n" in r.out and set(r.originals) == set(site) and len(r.urls) == len(site)
    for link in re.findall(r'(?:href|src)="([^"]+)"', r["index.html"]):
        assert (out / link).is_file(), link
    assert 'href="../last.html"' in r["wiki/File_Cat.jpg.html"]
    assert all("if_/" in u for u in r.urls if not u.endswith("/wiki/Cat.jpg"))


def test_a_file_with_an_unknown_suffix_keeps_its_bytes(out):
    body = b"\x01\x02 binary \xff"
    r = Crawl({ORIGIN + "/": page('<a href="/x.unheard">x</a>'), ORIGIN + "/x.unheard": body}, out)
    assert r["index.html"].count('href="x.unheard.html"') == 1
    assert (out / "x.unheard.html").read_bytes() == body


@pytest.mark.parametrize("path", ["/WebResource.axd?d=abc", "/theme/", "/theme/?v=2", "/MediaWiki:Common.css?a=raw"])
def test_a_stylesheet_at_any_address(out, path):
    url = ORIGIN + path
    r = Crawl(
        {
            ORIGIN + "/": page("", f'<link rel="stylesheet" href="{path}">'),
            url: "body{background:url(/bg.png)}",
            ORIGIN + "/bg.png": b"x",
        },
        out,
    )
    link = re.search(r'href="([^"?]+)', r["index.html"])[1]
    assert link.endswith(".css") and "url(" in r[link] and (out / "bg.png").exists()
    assert [u for u in r.urls if u.endswith(path)] == [f"https://web.archive.org/web/20200101000000cs_/{url}"]


def test_a_preload_does_not_make_a_stylesheet_a_page(out):
    hint = '<link rel="prefetch" href="/theme"><link rel="preload" as="style" href="/other">'
    site = {
        ORIGIN + "/": page('<a href="/b">b</a>', hint),
        ORIGIN + "/b": page("", '<link rel="stylesheet" href="/theme"><link rel="stylesheet" href="/other">'),
        ORIGIN + "/theme": "a{color:red}",
        ORIGIN + "/other": "b{color:red}",
    }
    r = Crawl(site, out)
    assert 'href="other.css"' in r["index.html"] and not (out / "other.html").exists()
    assert r["theme.css"] == "a{color:red}" and r["other.css"] == "b{color:red}"


def test_a_stylesheet_link_to_the_page_itself_does_not_rename_it(out):
    r = Crawl({ORIGIN + "/": page('<a href="/">home</a>', '<link rel="stylesheet" href="/">')}, out)
    assert r["index.html"].count('"index.html"') == 2 and r.originals == [ORIGIN + "/"]


def test_an_image_answered_with_html_still_fails(out):
    r = Crawl({ORIGIN + "/": page('<img src="/a.jpg">'), ORIGIN + "/a.jpg": page("no")}, out)
    assert "Files failed: 1\n" in r.out
    assert make({}, out)[0]._is_html_instead_of_asset(page("no"), ORIGIN + "/a.jpg")
