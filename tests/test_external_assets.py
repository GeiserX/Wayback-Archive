"""Stylesheets, images and fonts of other hosts are part of the copy, when the archive has them."""

import json
import re
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urljoin, urlsplit

import pytest
from bs4 import BeautifulSoup

from tests.fake_wayback import ORIGIN, REPLAY, STATE_FILE, TS, Crawl, is_complete, local_path, make, page
from wayback_archive.downloader import WaybackDownloader

A, B, C = "https://a.test", "http://img.b.test", "https://c.test:8080"
PNG = b"\x89PNG"
HEAD = f"""<link rel="stylesheet" href="{A}/css/main.css?ver=2&amp;x=1"><link rel="stylesheet" href="/own.css">
<link rel="shortcut icon" href="{B}/fav.ico"><style>.s{{background:url({B}/block.png?a=1&b=2)}}</style>"""
BODY = f"""<img src="{REPLAY}im_/{B}/a.png" srcset="{B}/a.png 1x, {B}/a2.png?w=2&amp;h=1 2x"><a href="/next">n</a>
<div style="background:url({B}/style.png?a=1&amp;b=2)"></div><video poster="{B}/poster.jpg"></video>
<img data-src="{B}/lazy" src="//img.b.test/pic.php?id=1"><table background="{B}/t.gif"></table>
<div data-bg="url({B}/bg.png)"></div><div data-background="{B}/bg2.png"></div><img src="/own.png">"""
OTHERS = {
    A + "/css/main.css?ver=2&x=1": f'@import "{C}/more"; @font-face{{src:url(../f/x.woff2)}} a{{b:url(/top.png)}}',
    A + "/f/x.woff2": b"wOF2",
    A + "/top.png": PNG,
    C + "/more": f"i{{b:url(deep/i.svg#f)}} u{{b:url({ORIGIN}/site.png)}}",
    C + "/deep/i.svg": b"<svg/>",
    B + "/fav.ico": b"ico",
    B + "/block.png?a=1&b=2": PNG,
    B + "/a.png": PNG,
    B + "/a2.png?w=2&h=1": PNG,
    B + "/style.png?a=1&b=2": PNG,
    B + "/poster.jpg": b"\xff\xd8\xff",
    B + "/lazy": PNG,
    "http://img.b.test/pic.php?id=1": PNG,
    B + "/t.gif": b"GIF89a",
    B + "/bg.png": PNG,
    B + "/bg2.png": PNG,
    B + "/own-css.png": PNG,
}
OWN = {
    ORIGIN + "/": page(BODY, HEAD),
    ORIGIN + "/own.css": f"b{{c:url({B}/own-css.png)}}",
    ORIGIN + "/own.png": PNG,
    ORIGIN + "/site.png": PNG,
    ORIGIN + "/next": page(f'<img src="{B}/a.png"><img src="{B}/t.gif">'),
}


def references(out):
    """(file, reference) of everything the saved pages and stylesheets load."""
    for file in sorted(out.rglob("*")):
        if file.suffix == ".css":
            css = [file.read_text()]
        elif file.suffix == ".html" and file.read_bytes().startswith(b"<!DOCTYPE"):
            soup = BeautifulSoup(file.read_text(), "lxml")
            css = [s.string for s in soup.find_all("style")] + [t["style"] for t in soup.find_all(style=True)]
            css += [t["data-bg"] for t in soup.find_all(attrs={"data-bg": True})]
            for tag in soup.find_all(["img", "link", "video", "table", "div"]):
                for name in ("src", "href", "poster", "background", "data-src", "data-background"):
                    if tag.get(name):
                        yield file, tag[name]
                for part in filter(None, tag.get("srcset", "").split(", ")):
                    yield file, part.split()[0]
        else:
            continue
        for text in css:
            for found in re.findall(r"url\(([^)]+)\)|@import \"([^\"]+)\"", text):
                yield file, found[0] or found[1]


def check(out, complete=False):
    """Every reference names a saved file, or a file of another host at its real address."""
    count = 0
    for file, reference in references(out):
        count += 1
        if re.match(r"(?:https?:)?//", reference):
            absolute = urljoin("http:", reference)
            assert not complete and absolute.partition("#")[0] in OTHERS, (file, reference)
        else:
            target = Path(file.parent, unquote(urlsplit(reference).path))
            own = target.name in ("own.css", "own.png", "site.png")
            assert target.is_file() or (own and not complete), (file, reference)
    return count


def snapshot(out):
    return {str(p.relative_to(out)): p.read_bytes() for p in out.rglob("*") if p.is_file() and p.name != STATE_FILE}


def test_everything_a_page_loads_is_saved_and_linked(out):
    r = Crawl({**OWN, **OTHERS}, out)
    assert "Files failed: 0\n" in r.out and sorted(r.originals) == sorted({*OWN, *OTHERS})
    assert all(url.startswith(f"https://web.archive.org/web/{TS}") for url in r.urls)
    assert check(out, complete=True) == 23
    assert (out / "c.test_8080/more.css").is_file() and (out / "c.test_8080/deep/i.svg").is_file()
    assert "url(deep/i.svg#f)" in r["c.test_8080/more.css"] and "url(../site.png)" in r["c.test_8080/more.css"]
    # Asked for as what they are, not as pages.
    assert f"https://web.archive.org/web/{TS}im_/{B}/lazy" in r.urls
    assert f"https://web.archive.org/web/{TS}cs_/{C}/more" in r.urls


def test_what_a_page_needs_most_comes_first(out):
    """Stylesheets of any host, the images of the page, what the stylesheets name, then other pages."""
    r = Crawl({**OWN, **OTHERS}, out)
    place = {url: n for n, url in enumerate(r.originals)}
    styles = [ORIGIN + "/own.css", A + "/css/main.css?ver=2&x=1", C + "/more"]
    in_styles = [A + "/f/x.woff2", A + "/top.png", C + "/deep/i.svg", B + "/own-css.png", ORIGIN + "/site.png"]
    images = [url for url in (*OTHERS, ORIGIN + "/own.png") if url not in styles + in_styles]
    order = [[ORIGIN + "/"], styles, images, in_styles, [ORIGIN + "/next"]]
    assert sorted(place) == sorted(sum(order, []))
    for before, after in zip(order, order[1:], strict=False):
        assert max(place[u] for u in before) < min(place[u] for u in after)


@pytest.mark.parametrize("missing", [(404, b"nf", {}), b"<!DOCTYPE html><title>gone</title>"])
def test_a_file_the_archive_lacks_keeps_its_address(out, missing):
    r = Crawl({**OWN, **dict.fromkeys(OTHERS, missing)}, out / "on")
    Crawl(OWN, out / "off", external_assets=False)
    assert "Files failed: 1" in r.out and "Corrupted fonts" not in r.out
    if missing[0] == 404:
        assert "HTTP 404); the copy keeps its address" in r.out
    for name in ("index.html", "own.css", "next.html"):
        assert (out / "on" / name).read_text() == (out / "off" / name).read_text()
    assert not any(p.is_file() for host in ("a.test", "img.b.test") for p in (out / "on" / host).rglob("*"))


def test_an_address_without_a_type_that_answers_with_a_page(out):
    r = Crawl({ORIGIN + "/": page(f'<img src="{B}/lazy">'), B + "/lazy": b"<p>gone <a href='/x'>x</a></p>"}, out)
    assert "HTML instead of an asset" in r.out and len(r.urls) == 2 and f'src="{B}/lazy"' in r["index.html"]


def test_a_run_in_parts_ends_like_a_run_in_one(out):
    site = {**OWN, **OTHERS}
    Crawl(site, out / "one")
    for limit in range(1, len(site)):
        Crawl(site, out / "parts", max_files=limit)
        check(out / "parts")
    Crawl(site, out / "parts")
    assert snapshot(out / "parts") == snapshot(out / "one") and is_complete(out / "parts")


@pytest.mark.parametrize("url", [B + "/a.png", C + "/more", ORIGIN + "/next"])
@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(143)])
def test_an_interrupted_run_links_what_it_has(out, url, error):
    site = {**OWN, **OTHERS}
    assert Crawl({**site, url: error}, out / "a").err is error
    check(out / "a")
    link = BeautifulSoup((out / "a/index.html").read_text(), "lxml").find("link", rel="stylesheet")["href"]
    assert link.startswith("a.test/css/") and (out / "a" / urlsplit(link).path).is_file()
    Crawl(site, out / "a")
    Crawl(site, out / "one")
    assert snapshot(out / "a") == snapshot(out / "one")


def test_a_killed_run_leaves_no_dead_link(out):
    """Nothing runs after a kill: the pages on disk have the addresses, and the next run links them."""
    site = {**OWN, **OTHERS}
    with patch.object(WaybackDownloader, "_link_external_files"):
        Crawl(site, out / "a", max_files=15)
    check(out / "a")
    assert B + "/a.png" in (out / "a/index.html").read_text()
    Crawl(site, out / "a")
    Crawl(site, out / "one")
    assert snapshot(out / "a") == snapshot(out / "one")


def test_an_edited_page_stays_as_it_is(out):
    site = {**OWN, **OTHERS}
    Crawl(site, out, max_files=1)
    (out / "index.html").write_text("mine")
    Crawl(site, out)
    assert (out / "index.html").read_text() == "mine"


@pytest.mark.parametrize("links", ["x", {"index.html": 1}, {"index.html": ["x", [[1, 2]]]}])
def test_a_damaged_state_stops_the_run(out, links):
    site = {**OWN, **OTHERS}
    Crawl(site, out, max_files=1)
    state = json.loads((out / STATE_FILE).read_text())
    (out / STATE_FILE).write_text(json.dumps({**state, "external_links": links}))
    r = Crawl(site, out)
    assert "damaged" in str(r.err) and not r.urls
    assert not Crawl(site, out, fresh=True).err and check(out, complete=True)


@pytest.mark.parametrize(
    "body",
    [
        '<script src="{}/x.js"></script>',
        '<iframe src="{}/x.html"></iframe>',
        '<iframe data-src="{}/x"></iframe>',
        '<embed src="{}/x.swf">',
        '<video src="{}/x.mp4"></video>',
        '<form action="{}/x"></form>',
        '<img src="{}/x.js">',
        '<img src="{}/">',
        '<img longdesc="{}/x">',
        '<link rel="canonical" href="{}/x"><link rel="alternate" href="{}/x.css"><link rel="preconnect" href="{}/x">',
        '<link rel="preload" as="script" href="{}/x">',
        '<a href="{}/x.png" class="btn">x</a>',
        '<div data-src="{}/x"></div>',
        '<div data-href="{}/x.png"></div>',
        '<meta property="og:image" content="{}/x.png">',
        '<img src="http://user@o.test/x.png">',
        '<img src="http://./x.png"><img src="http://../index.html"><img src="http://-x.test/a.png">',
        '<img src="http://10.0.0.1/x.png"><img src="http://localhost/x.png"><img src="http://[::1]/x.png">',
        '<img src="ftp://o.test/x.png">',
        '<img src="https://archive.org/images/x.png">',
        '<img src="https://www.facebook.com/tr?id=1"><img src="https://b.quantserve.com/p.gif">',
        '<img src="https://ad.doubleclick.net/x.gif"><img src="https://ads.o.test/x.gif">',
        '<p style="background:url(https://ad.doubleclick.net/x.gif)">x</p>',
    ],
)
def test_what_stays_external(out, body):
    body = body.replace("{}", "https://o.test")
    site = {ORIGIN + "/": page(body)}
    r = Crawl(site, out / "on", remove_trackers=False, remove_ads=False)
    assert r.originals == [ORIGIN + "/"]
    off = Crawl(site, out / "off", external_assets=False, remove_trackers=False, remove_ads=False)
    assert r["index.html"] == off["index.html"] and "wba" not in r["index.html"]


@pytest.mark.parametrize("option", [{"external_assets": False}, {"make_internal_links_relative": False}])
def test_off(out, option):
    r = Crawl({**OWN, **OTHERS}, out, **option)
    assert not any(url in OTHERS for url in r.originals)


@pytest.mark.parametrize("options", [{}, {"optimize_html": True, "minify_css": True}])
@pytest.mark.parametrize("saved", [True, False])
def test_odd_addresses(out, options, saved):
    urls = [
        B + p
        for p in ("/a.png?x='1'&amp=2&lt", '/b".png', "/c%20d.png?é=1", "/e=f.png?a=b", "/g(1).png", "/h/&amp;.png")
    ]
    body = "".join(f"<img src='{u.replace('&', '&amp;').replace(chr(39), '&#39;')}'><i>é</i>" for u in urls)
    body += f"<p style='background:url(\"{B}/i.png?a=1&amp;b=&quot;)'>x</p>"
    site = {ORIGIN + "/": page(body, f"<style>p{{b:url('{B}/j k.png?a=1&amp=2')}}</style>")}
    if saved:
        site.update(
            dict.fromkeys([*urls, B + "/i.png?a=1&b=", B + "/j k.png?a=1&amp=2", B + "/j%20k.png?a=1&amp=2"], PNG)
        )
    r = Crawl(site, out, **options)
    soup = BeautifulSoup(r["index.html"], "lxml")
    sources = [img["src"] for img in soup.find_all("img")]
    assert len(sources) == len(urls)
    for source, url in zip(sources, urls, strict=True):
        if saved:
            assert (out / unquote(source.partition("?")[0])).read_bytes() == PNG
        else:
            assert source == url
    css = re.search(r"url\((.*?)\)", soup.style.string)[1]
    assert (out / unquote(css.partition("?")[0])).is_file() if saved else css == B + "/j%20k.png?a=1&amp=2"


def test_a_checked_stylesheet_is_checked_only_from_its_own_host(out):
    tag = f'<link rel="stylesheet" href="{A}/x.css" integrity="sha256-x" crossorigin="anonymous" charset="koi8-r">'
    site = {ORIGIN + "/": page("", tag)}
    kept = BeautifulSoup(Crawl(site, out / "missing")["index.html"], "lxml").link
    assert kept.attrs == BeautifulSoup(tag, "lxml").link.attrs
    Crawl({**site, A + "/x.css": "a:after{content:'д'}".encode("koi8-r")}, out / "saved")
    link = BeautifulSoup((out / "saved/index.html").read_text(), "lxml").link
    assert not {"integrity", "crossorigin"} & set(link.attrs) and link["charset"] == "utf-8"
    assert "д" in (out / "saved/a.test/x.css").read_text()


@pytest.mark.parametrize(
    "url,name",
    [
        ("http://o.test/shell.php", "o.test/shell.php.html"),
        ("http://O.test:80/%2e%2e/%2e%2e/a.png", "o.test/a.png"),
        ("http://o.test/..%2f..%2f..%2fa.png", "o.test/a.png"),
        ("http://o.test/.git/config.png", "o.test/_.git/config.png"),
        ("http://o.test/HEAD", "o.test/HEAD.html"),
        ("http://con.test/a.png", "con_.test/a.png"),
        ("http://bücher.test/a.png", "xn--bcher-kva.test/a.png"),
        ("http://o.test/a/?s=60", "o.test/a/index__q"),
        ("http://o.test/a.png?ver=3", "o.test/a.png"),
    ],
)
def test_names(out, url, name):
    assert local_path(out, url).startswith(name)


def test_a_site_folder_with_the_name_of_the_host(out):
    body = f'<img src="/img.b.test/a.png"><img src="{B}/a.png">'
    r = Crawl({ORIGIN + "/": page(body), ORIGIN + "/img.b.test/a.png": b"own", B + "/a.png": b"other"}, out)
    own, other = re.findall('src="([^"]+)"', r["index.html"])
    assert (out / own).read_bytes() == b"own" and (out / other).read_bytes() == b"other"


def test_one_lookup_is_spent_on_a_refused_image(out):
    site = {ORIGIN + "/": page(f'<img src="{B}/a.png">'), B + "/a.png": (403, b"no", {"memento-datetime": "x"})}
    assert len(Crawl(site, out).urls) == 3


def test_broken_fonts_leave_a_stylesheet_that_was_linked_later(out):
    css = f"@font-face{{src:url(/a.woff),url(/b.woff)}} p{{b:url({B}/a.png)}}"
    site = {
        ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'),
        ORIGIN + "/s.css": css,
        ORIGIN + "/a.woff": b"wOFF",
        ORIGIN + "/b.woff": b"<html>gone",
        B + "/a.png": PNG,
    }
    for limit in (2, 3, 4, None):
        r = Crawl(site, out, max_files=limit)
    assert r["s.css"] == "@font-face{src:url(a.woff)} p{b:url(img.b.test/a.png)}"


def test_a_start_page_that_moved_is_still_shown(out):
    moved = (302, b"", {"Location": f"https://web.archive.org{REPLAY}if_/https://new.test/"})
    r = Crawl(
        {ORIGIN + "/": moved, "https://new.test/": page('<img src="/a.png">'), "https://new.test/a.png": PNG}, out
    )
    assert f"Open: {out / 'index.html'}" in r.out and (out / "a.png").is_file()


def test_time_is_linear(out):
    body = "".join(f'<img src="{B}/{n}.png">' for n in range(5_000))
    d, _ = make({ORIGIN + "/": page(body)}, out, max_files=1)
    start = time.perf_counter()
    d.download()
    assert time.perf_counter() - start < 10
    assert len(json.loads((out / STATE_FILE).read_text())["queue"]) == 5_000
