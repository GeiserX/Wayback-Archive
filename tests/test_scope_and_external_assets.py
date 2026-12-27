"""The scope options together with the files of other hosts."""

import pytest

from tests.fake_archive import saved
from tests.fake_wayback import ORIGIN, Crawl, page

CDN = "http://cdn.example.net"
SITE = {
    ORIGIN + "/": page(
        '<img src="http://cdn.example.net/a.png"><a href="/next">n</a>',
        '<link rel="stylesheet" href="http://cdn.example.net/s.css">',
    ),
    ORIGIN + "/next": page('<img src="http://cdn.example.net/b.png">'),
    CDN + "/s.css": b"p{background:url(bg.png)}",
    **{f"{CDN}/{name}.png": b"\x89PNG\r\n\x1a\n" + name.encode() for name in ("a", "b", "bg")},
}


@pytest.fixture
def out(tmp_path):
    return tmp_path / "copy"


_files = saved


@pytest.mark.parametrize("scope", ["single_page", "stay_in_path"])
def test_a_page_in_scope_gets_its_files_of_other_hosts(out, scope):
    crawl = Crawl(SITE, out, **{scope: True})
    pages = ["index.html"] + (["next.html"] if scope == "stay_in_path" else [])
    images = ["a", "bg"] if scope == "single_page" else ["a", "b", "bg"]
    assert _files(out) == sorted([f"cdn.example.net/{n}.png" for n in images] + ["cdn.example.net/s.css"] + pages)
    assert 'src="cdn.example.net/a.png"' in crawl["index.html"]


def test_an_excluded_host_is_not_asked_for_and_keeps_its_address(out):
    crawl = Crawl(SITE, out, exclude=[r"//cdn\.example\.net/"])
    assert not [u for u in crawl.originals if "cdn.example.net" in u]
    assert f'src="{CDN}/a.png"' in crawl["index.html"] and f'href="{CDN}/s.css"' in crawl["index.html"]


def test_changing_external_assets_stops_a_resume(out):
    Crawl(SITE, out, max_files=2)
    before = _files(out)
    crawl = Crawl(SITE, out, external_assets=False)
    assert crawl.err and "external-assets" in str(crawl.err) and not crawl.urls
    assert _files(out) == before


def test_a_fresh_run_ends_like_a_first_one(out, tmp_path):
    Crawl(SITE, out, max_files=2)
    fresh = Crawl(SITE, out, fresh=True)
    first = Crawl(SITE, tmp_path / "first")
    assert _files(out) == _files(tmp_path / "first")
    for name in ("index.html", "next.html", "cdn.example.net/s.css"):
        assert fresh[name] == first[name]
