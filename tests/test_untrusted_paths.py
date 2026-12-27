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


CDN_HOSTS = ("static1.squarespace.com", "images.squarespace-cdn.com", "fonts.gstatic.com", "fonts.googleapis.com")
CLIMBING = ("..", "%2e%2e", "x%2F..%2F..%2F..", "..%5C..", "a%2f..%2f..%2fb", "%2f..%2f%2e%2e/", "...", "%00..")


class TestCdnFilesStayInTheirFolder:
    @pytest.mark.parametrize("host", CDN_HOSTS)
    @pytest.mark.parametrize("path", CLIMBING)
    def test_a_crafted_path_stays_under_its_host(self, tmp_path, host, path):
        relative = _downloader(tmp_path)._get_local_path(f"https://{host}/{path}").relative_to(tmp_path)
        assert relative.parts[0] == host and len(relative.parts) > 1
        assert ".." not in relative.parts

    @pytest.mark.parametrize(
        "url, kind, stored",
        [
            ("https://static1.squarespace.com/", None, "static1.squarespace.com/index.html"),
            ("https://static1.squarespace.com/a//b/c.png", None, "static1.squarespace.com/a/b/c.png"),
            ("https://static1.squarespace.com/static/x", None, "static1.squarespace.com/static/x"),
            ("https://static1.squarespace.com/static/x", "stylesheet", "static1.squarespace.com/static/x.css"),
            ("https://static1.squarespace.com/static/", "stylesheet", "static1.squarespace.com/static/index.css"),
            ("https://fonts.gstatic.com/s/a%20b/v1/c.woff2", None, "fonts.gstatic.com/s/a b/v1/c.woff2"),
        ],
    )
    def test_ordinary_names_do_not_change(self, tmp_path, url, kind, stored):
        assert _downloader(tmp_path)._get_local_path(url, kind) == tmp_path / stored

    def test_a_long_name_does_not_change(self, tmp_path):
        name = _downloader(tmp_path)._get_local_path("https://static1.squarespace.com/" + "a" * 300, "stylesheet").name
        assert name == "a" * 187 + "~a1d10f36.css"

    def test_the_output_folder_itself_is_never_a_target(self, tmp_path):
        for path in ("", ".", "..", "a/.."):
            with pytest.raises(downloader.UnsafeOutputPathError):
                _downloader(tmp_path)._resolve_output_path(path)

    @pytest.mark.parametrize(
        "path", ("/../../../http://victim.example/x%2F..%2F..%2F..", "/%2e%2e", "/x%2F..%2F..%2F..")
    )
    def test_a_symlinked_output_folder_survives(self, monkeypatch, tmp_path, path):
        disk, out = tmp_path / "disk", tmp_path / "out"
        disk.mkdir()
        try:
            out.symlink_to(disk, target_is_directory=True)
        except OSError:
            pytest.skip("this account may not create symlinks")
        link = "http://static1.squarespace.com" + path
        chosen = html("chosen by the page")
        pages = {
            SITE: html(f'<img src="{link}"><img data-src="{link}"><img src="/z.png">'),
            SITE + "z.png": PNG,
            SITE + "x%2F..%2F..%2F..": chosen,
            "http://static1.squarespace.com/": chosen,
            link: chosen,
        }
        code, _ = run_cli(monkeypatch, pages, out)
        assert code == 0
        assert out.is_symlink()
        assert {p.name for p in tmp_path.iterdir()} == {"disk", "out"}
        # The page's other links are still followed.
        assert (disk / "z.png").read_bytes() == PNG
