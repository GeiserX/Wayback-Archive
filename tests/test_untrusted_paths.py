"""Where a hostile page can make the tool ask and write: nowhere but the
archived site's captures and the files of OUTPUT_DIR."""

import itertools

import pytest
import requests

from tests.fake_archive import CAPTURE, SITE, TS, html, run_cli, saved
from wayback_archive import downloader
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

PNG = b"\x89PNG\r\n\x1a\n"


def _downloader(out="./output"):
    return WaybackDownloader(Config(wayback_url=f"https://web.archive.org/web/{TS}/{SITE}", output_dir=str(out)))


class TestDotSegments:
    @pytest.mark.parametrize(
        "url, resolved",
        [
            ("http://h/a/b/../c.png", "http://h/a/c.png"),
            ("http://h/../../x", "http://h/x"),
            ("http://h/%2e%2E/.%2e/x", "http://h/x"),
            ("http://h/a/./b/.", "http://h/a/b/"),
            ("http://h/a/b/..", "http://h/a/"),
            ("http://h/..", "http://h/"),
            ("http://h//../x", "http://h/x"),
            ("http://h/a/../b?q=/../c", "http://h/b?q=/../c"),
        ],
    )
    def test_resolved_as_a_browser_does(self, url, resolved):
        assert downloader._remove_dot_segments(url) == resolved

    @pytest.mark.parametrize(
        "url",
        [
            "http://h",
            "http://h/a//b/",
            "http://h/a...b/.hidden/...",
            "http://h/a/..;x",
            "http://h/a?u=/../b",
            "http://h/a%2f..%2fb",
        ],
    )
    def test_anything_else_is_left_as_written(self, url):
        assert downloader._remove_dot_segments(url) == url

    def test_no_link_leaves_the_site_it_names(self):
        """Every mix of four hostile segments, as requests sends it."""
        dl = _downloader()
        parts = ["..", ".", "%2e%2E", ".%2e", "%252e%252e", "..;x", "", "a", "..\\..", "a%2f..%2f..", "save"]
        for mix in itertools.product(parts, repeat=4):
            url = SITE + "/".join(mix)
            for asked in (dl._crawl_url(url, SITE), dl._normalize_url(url, SITE)):
                wire = requests.Request("GET", dl._convert_to_wayback_url_with_timestamp(asked)).prepare().url
                match = CAPTURE.match(wire)
                assert match and match.group(1).startswith(SITE), (url, wire)

    def test_a_page_cannot_choose_another_archive_page(self, monkeypatch, tmp_path):
        out = tmp_path / "out"
        pages = {
            SITE: html(
                f'<a href="{SITE}../../../../../save/http://target.example/">a</a>'
                f'<img src="{SITE}../attacker.example/logo.png">'
                f'<div style="background:url({SITE}%2e%2e/attacker.example/bg.png)"></div>'
            ),
            "http://attacker.example/logo.png": PNG,
            "http://attacker.example/bg.png": PNG,
        }
        code, archive = run_cli(monkeypatch, pages, out)
        assert code == 0
        assert archive.asked
        for url in archive.asked:
            assert CAPTURE.match(url) and CAPTURE.match(url).group(1).startswith(SITE), url
        assert saved(out) == ["index.html"]
