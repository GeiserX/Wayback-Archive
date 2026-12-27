"""A limited crawl should render the page it already saved."""

import pytest

from tests.fake_wayback import ORIGIN, Crawl, page


@pytest.mark.parametrize("limit", [2, 4, 7, None])
def test_render_before_navigation(tmp_path, limit):
    site = {
        "/": page(
            '<a href="one">1</a><a href="two">2</a><img src="first.png"><img src="second.png">'
            '<script src="app"></script>',
            '<link rel="stylesheet" href="style"><link rel="stylesheet" href="b.css">',
        ),
        "/style": b'@import url("more.css");',
        "/b.css": b"body{}",
        "/more.css": b'body{background:url("bg.png")}',
        "/app": b"init()",
        "/first.png": b"1",
        "/second.png": b"2",
        "/bg.png": b"3",
        "/one": page('<img src="one.png">'),
        "/one.png": b"4",
        "/two": page("end"),
    }
    files = {ORIGIN + path: body for path, body in site.items()}
    first = Crawl(files, tmp_path, max_files=limit)
    assert not first.err
    urls = first.originals
    if limit:
        assert len(urls) == limit
        rest = Crawl(files, tmp_path)
        assert not rest.err
        urls += rest.originals
    assert urls == list(files)


def test_linked_download_does_not_displace_an_image(tmp_path):
    files = {
        ORIGIN + "/": page('<a href="archive.tar">download</a><img src="hero.jpg">'),
        ORIGIN + "/hero.jpg": b"jpg",
    }
    assert Crawl(files, tmp_path, max_files=2).originals == list(files)
