"""An address without a file type that answers with a picture is saved under the picture's own type."""

import pytest

from tests.fake_archive import saved as files
from tests.fake_wayback import ORIGIN, THROTTLED, Crawl, page

SVG = b'<?xml version="1.0"?><!-- badge --><svg xmlns="http://www.w3.org/2000/svg" width="90"></svg>'
PNG = b"\x89PNG\r\n\x1a\n" + bytes(20)
BADGE = "https://img.example.net/badge/license?style=flat&x=1"
OWN = ORIGIN + "/counter"


@pytest.mark.parametrize(
    "body, extension",
    [
        (PNG, ".png"),
        (SVG, ".svg"),
        (b"<!DOCTYPE svg PUBLIC 'x'><svg></svg>", ".svg"),
        (b"\xff\xd8\xff\xe0", ".jpg"),
        (b"GIF89a", ".gif"),
        (b"RIFF\n\0\0\0WEBPVP8 ", ".webp"),
        (b"\0\0\0\x20ftypavif", ".avif"),
        (b"\0\0\1\0\1\0", ".ico"),
        (b"BM\n\n\0\0\0\0\0\0", ".bmp"),
        (b"what is this", ".html"),
    ],
)
def test_named_by_the_answer(tmp_path, body, extension):
    run = Crawl({ORIGIN + "/": page('<img src="/counter">'), OWN: body}, tmp_path)
    assert files(tmp_path) == ["counter" + extension, "index.html"]
    assert f'src="counter{extension}"' in run["index.html"]
    assert len(run.urls) == 2 and "Downloading Image" in run.out


def test_every_reference_follows_the_name(tmp_path):
    other = page('<a href="/counter">full size</a><img srcset="/counter 2x">')
    run = Crawl(
        {
            ORIGIN + "/": page(
                f'<img src="{BADGE}"><img src="/counter"><i style="background:url(/counter)"></i>'
                f'<b data-src="/counter#a"></b><a href="/sub/other">o</a>',
                '<link rel="stylesheet" href="/css/a.css">',
            ),
            ORIGIN + "/css/a.css": b"a{background:url(../counter)}b{background:url('/counter#b')}",
            ORIGIN + "/sub/other": other,
            BADGE: SVG,
            OWN: PNG,
        },
        tmp_path,
    )
    badge = next((tmp_path / "img.example.net/badge").iterdir()).name
    assert badge.endswith(".svg") and f'src="img.example.net/badge/{badge}?style=flat&amp;x=1"' in run["index.html"]
    assert run["index.html"].count("counter.png") == 3 and "counter.html" not in run["index.html"]
    assert 'data-src="counter.png#a"' in run["index.html"]
    assert run["css/a.css"].count("../counter.png") == 2 and "html" not in run["css/a.css"]
    assert run["sub/other.html"].count("../counter.png") == 2
    assert run.originals.count(OWN) == 1


def test_a_picture_first_seen_as_a_page_keeps_the_name_that_its_links_have(tmp_path):
    run = Crawl({ORIGIN + "/": page('<a href="/counter">x</a>'), OWN: PNG}, tmp_path)
    assert files(tmp_path) == ["counter.html", "index.html"] and 'href="counter.html"' in run["index.html"]


def test_a_type_in_the_address_stays(tmp_path):
    Crawl({ORIGIN + "/": page('<img src="/a.gif">'), ORIGIN + "/a.gif": PNG}, tmp_path)
    assert files(tmp_path) == ["a.gif", "index.html"]


def test_the_name_of_another_picture_is_not_taken(tmp_path):
    site = {ORIGIN + "/": page('<img src="/counter.png"><img src="/counter">'), ORIGIN + "/counter.png": PNG + b"1"}
    run = Crawl({**site, OWN: PNG + b"2"}, tmp_path)
    assert (tmp_path / "counter.png").read_bytes() == PNG + b"1"
    other = next(name for name in files(tmp_path) if "~" in name)
    assert (tmp_path / other).read_bytes() == PNG + b"2" and f'src="{other}"' in run["index.html"]


def test_a_resumed_run_links_the_picture_it_gets(tmp_path):
    site = {ORIGIN + "/": page('<img src="/counter"><img src="/b.png">'), ORIGIN + "/b.png": PNG}
    first = Crawl({**site, OWN: THROTTLED}, tmp_path, max_files=2)
    assert "counter.html" in first["index.html"]
    second = Crawl({**site, OWN: PNG}, tmp_path)
    assert files(tmp_path) == ["b.png", "counter.png", "index.html"]
    assert 'src="counter.png"' in second["index.html"] and second.originals.count(OWN) == 1


def test_pictures_of_the_site_need_no_files_of_other_hosts(tmp_path):
    site = {ORIGIN + "/": page(f'<img src="/counter"><img src="{BADGE}">'), OWN: SVG, BADGE: SVG}
    run = Crawl(site, tmp_path, external_assets=False)
    assert files(tmp_path) == ["counter.svg", "index.html"] and BADGE not in run.originals
    assert 'src="counter.svg"' in run["index.html"] and "https://img.example.net/badge/" in run["index.html"]


def test_no_new_name_when_the_links_cannot_wait(tmp_path):
    Crawl({ORIGIN + "/": page('<img src="/counter">'), OWN: PNG}, tmp_path, make_internal_links_relative=False)
    assert files(tmp_path) == ["counter.html", "index.html"]
