"""Relative links start where the page really came from: its redirect target or its <base href>."""

import re

import pytest

from tests.fake_wayback import ORIGIN, make, page


def crawl(out, site, moved, url=ORIGIN + "/", **options):
    """Crawl a site of which some addresses answer from another one, as a followed redirect does."""
    downloader, seen = make({**site, **{old: site[new] for old, new in moved.items()}}, out, url=url, **options)
    get = downloader.session.get

    def redirected(asked, **kwargs):
        response = get(asked, **kwargs)
        for old, new in moved.items():
            if asked.endswith("/" + old):
                response.url = asked[: -len(old)] + new
        return response

    downloader.session.get = redirected
    downloader.download()
    return [re.sub(r"^.*?/web/\d+[a-z_]*/", "", asked) for asked, _ in seen]


def read(out, name):
    return (out / name).read_text(encoding="utf-8")


BODY = '<a href="intro.html">i</a><img src="a.png"><img src="/top.png"><video poster="p.jpg"></video>'


class TestRedirects:
    def test_a_page_moved_to_its_folder(self, tmp_path):
        site = {ORIGIN + "/": page('<a href="/docs">d</a>'), ORIGIN + "/docs/": page(BODY)}
        asked = crawl(tmp_path, site, {ORIGIN + "/docs": ORIGIN + "/docs/"})
        assert ORIGIN + "/docs/intro.html" in asked and ORIGIN + "/intro.html" not in asked
        html = read(tmp_path, "docs.html")
        assert 'href="docs/intro.html"' in html and 'src="docs/a.png"' in html and 'src="top.png"' in html

    def test_a_start_page_moved_on_its_host(self, tmp_path):
        site = {ORIGIN + "/en/": page(BODY)}
        assert ORIGIN + "/en/intro.html" in crawl(tmp_path, site, {ORIGIN + "/": ORIGIN + "/en/"})
        assert 'href="en/intro.html"' in read(tmp_path, "index.html")

    def test_a_start_page_moved_to_a_deeper_page_of_another_host(self, tmp_path):
        new = "http://new.com/blog/home.html"
        site = {new: page(BODY), "http://new.com/blog/intro.html": page("i")}
        assert "http://new.com/blog/intro.html" in crawl(tmp_path, site, {ORIGIN + "/": new})
        assert 'href="blog/intro.html"' in read(tmp_path, "index.html")
        assert (tmp_path / "blog/intro.html").is_file()

    def test_an_inner_page_moved_to_another_site(self, tmp_path, capsys):
        site = {ORIGIN + "/": page('<a href="/go/shop">s</a>'), "https://shop.com/x/": page(BODY)}
        asked = crawl(tmp_path, site, {ORIGIN + "/go/shop": "https://shop.com/x/"})
        assert asked[:2] == [ORIGIN + "/", ORIGIN + "/go/shop"]
        assert all(re.search(r"^https://shop\.com/.*\.(?:png|jpg)$", url) for url in asked[2:])
        html = read(tmp_path, "go/shop.html")
        assert 'src="https://shop.com/x/a.png"' in html and 'src="https://shop.com/top.png"' in html
        assert "redirects to another site: https://shop.com/x/" in capsys.readouterr().out

    def test_a_base_starts_at_the_end_of_the_redirect(self, tmp_path):
        site = {ORIGIN + "/a/b/": page('<img src="i.png">', '<base href="../">')}
        assert ORIGIN + "/a/i.png" in crawl(tmp_path, site, {ORIGIN + "/": ORIGIN + "/a/b/"})

    @pytest.mark.parametrize("final", ["http://example.com:80/", "https://www.example.com/", "http://example.com"])
    def test_another_spelling_of_the_same_address_is_no_redirect(self, tmp_path, final):
        downloader, _ = make({}, tmp_path)
        downloader._last_final_url = f"https://web.archive.org/web/20200101000000if_/{final}"
        assert downloader._answering_url(ORIGIN + "/") == ORIGIN + "/"

    def test_a_stylesheet(self, tmp_path):
        site = {
            ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'),
            ORIGIN + "/v2/s.css": "a{background:url(i.png)}",
        }
        assert ORIGIN + "/v2/i.png" in crawl(tmp_path, site, {ORIGIN + "/s.css": ORIGIN + "/v2/s.css"})
        assert read(tmp_path, "s.css") == "a{background:url(v2/i.png)}"


class TestBase:
    def test_the_first_counts_and_none_stays(self, tmp_path):
        head = '<base href="/docs/"><base href="/ignored/" target="_top">'
        asked = crawl(tmp_path, {ORIGIN + "/": page('<a href="next">n</a>', head)}, {})
        assert ORIGIN + "/docs/next" in asked
        assert '<base target="_top"/>' in read(tmp_path, "index.html")

    def test_a_fragment_is_one_of_the_base(self, tmp_path):
        body = '<a href="#top">t</a><a href="#">menu</a>'
        crawl(tmp_path, {ORIGIN + "/": page(body, '<base href="/docs/">')}, {})
        assert '<a href="docs/index.html#top">t</a><a href="#">menu</a>' in read(tmp_path, "index.html")

    def test_a_base_that_names_the_page_leaves_its_fragments(self, tmp_path):
        crawl(tmp_path, {ORIGIN + "/": page('<a href="#top">t</a>', f'<base href="{ORIGIN}/">')}, {})
        assert '<a href="#top">' in read(tmp_path, "index.html")

    def test_a_root_relative_address_is_on_the_host_of_the_base(self, tmp_path):
        crawl(tmp_path, {ORIGIN + "/": page('<img src="/i.png">', '<base href="https://other.com/docs/">')}, {})
        assert 'src="https://other.com/i.png"' in read(tmp_path, "index.html")
