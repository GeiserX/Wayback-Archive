"""Where a hostile page can make the tool ask and write: nowhere but the
archived site's captures and the files of OUTPUT_DIR."""

import itertools
import os
import shutil
import subprocess
import sys
from pathlib import Path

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
        """Every mix of three hostile segments, as requests sends it."""
        dl = _downloader()
        parts = ["..", ".", "%2e%2E", ".%2e", "%252e%252e", "..;x", "", "a", "..\\..", "a%2f..%2f..", "save"]
        for mix in itertools.product(parts, repeat=3):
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


GIT_CONFIG = """[core]
\trepositoryformatversion = 0
\tbare = false
\tworktree = .
\tfsmonitor = "touch {marker}; false"
"""
SQUARESPACE = "https://static1.squarespace.com/"


def _git_status(folder, home):
    """git status as the owner of the copy would run it, seeing no repository above it."""
    env = {**os.environ, "HOME": str(home), "GIT_CEILING_DIRECTORIES": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "status"], cwd=folder, env=env, capture_output=True, timeout=30)


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.skipif(sys.platform == "win32", reason="the planted command is a shell one")
class TestNoRepositoryIsPlanted:
    @pytest.mark.parametrize(
        "folder", ["", ".git/", ".GIT/", "deep/er/"], ids=["bare", "dot-git", "upper-case", "deep"]
    )
    @pytest.mark.parametrize("head", ["HEAD", "head", "HEAD.", "HEAD%20", "HEAD%00"])
    def test_git_status_in_the_copy_runs_nothing(self, monkeypatch, tmp_path, folder, head):
        out, marker = tmp_path / "out", tmp_path / "ran"
        # "<svg" makes the tool keep the bytes as they are.
        files = {
            head: "ref: refs/heads/<svg\n",
            "config": "# <svg\n" + GIT_CONFIG.format(marker=marker),
            "objects/x": "<svg",
            "refs/x": "<svg",
        }
        pages = {SQUARESPACE + folder + name: body.encode() for name, body in files.items()}
        page = html("".join(f'<img srcset="{url} 1x">' for url in pages))
        run_cli(monkeypatch, {SITE: page, **pages}, out)
        assert len(saved(out)) == 5, saved(out)
        for path in [out, *out.rglob("*")]:
            if path.is_dir():
                _git_status(path, tmp_path)
        assert not marker.exists()

    def test_the_planted_repository_would_run_its_command(self, tmp_path):
        """The check above can fail: the same files under git's own names do run."""
        repo, marker = tmp_path / "repo", tmp_path / "ran"
        (repo / "objects").mkdir(parents=True)
        (repo / "refs").mkdir()
        (repo / "config").write_text(GIT_CONFIG.format(marker=marker))
        _git_status(repo, tmp_path)
        assert not marker.exists()  # without HEAD it is no repository
        (repo / "HEAD").write_text("ref: refs/heads/<svg\n")
        _git_status(repo, tmp_path)
        assert marker.exists()


class TestNamesTheArchiveMayNotWrite:
    @pytest.mark.parametrize(
        "url, stored",
        [
            (SITE + ".git/config", "_git/config.html"),
            (SITE + ".GIT/config.txt", "_GIT/config.txt"),
            (SITE + "a/.git/hooks/x.sh", "a/_git/hooks/x.sh"),
            (SITE + ".g\u200cit/x.txt", "_g\u200cit/x.txt"),
            (SITE + "git~1/x.txt", "_git~1/x.txt"),
            (SITE + ".git./x.txt", "_git/x.txt"),
            (SITE + ".env", "_env.html"),
            (SITE + ".ENV", "_ENV.html"),
            (SITE + ".env%20", "_env.html"),
            (SQUARESPACE + ".env", "static1.squarespace.com/_env"),
            (SQUARESPACE + "HEAD", "static1.squarespace.com/HEAD_"),
            (SQUARESPACE + "a/head.", "static1.squarespace.com/a/head_"),
            ("https://fonts.gstatic.com/HEAD", "fonts.gstatic.com/HEAD_"),
        ],
    )
    def test_renamed(self, tmp_path, url, stored):
        assert _downloader(tmp_path)._get_local_path(url) == tmp_path / stored

    @pytest.mark.parametrize(
        "url, stored",
        [
            (SITE + "HEAD", "HEAD.html"),
            (SITE + "HEAD/", "HEAD/index.html"),
            (SITE + "HEAD/logo.png", "HEAD/logo.png"),
            (SITE + "config", "config.html"),
            (SITE + "refs/", "refs/index.html"),
            (SITE + "objects/x.png", "objects/x.png"),
            (SITE + "HEAD.css", "HEAD.css"),
            (SITE + "head.png", "head.png"),
            (SITE + "git/index.html", "git/index.html"),
            (SITE + "about.git.html", "about.git.html"),
            (SITE + ".well-known/x.json", ".well-known/x.json"),
            (SITE + ".htaccess", ".htaccess"),
            (SQUARESPACE + "HEAD/a.png", "static1.squarespace.com/HEAD/a.png"),
            (SQUARESPACE + "config", "static1.squarespace.com/config"),
        ],
    )
    def test_ordinary_site_names_are_kept(self, tmp_path, url, stored):
        assert _downloader(tmp_path)._get_local_path(url) == tmp_path / stored

    def test_the_link_follows_the_new_name(self, monkeypatch, tmp_path):
        page = html('<a href="/HEAD">h</a><a href="/.git/notes">n</a><img src="/.env.png">')
        pages = {SITE: page, SITE + "HEAD": page, SITE + ".git/notes": page, SITE + ".env.png": PNG}
        run_cli(monkeypatch, pages, tmp_path)
        index = (tmp_path / "index.html").read_text()
        assert 'href="HEAD.html"' in index and 'href="_git/notes.html"' in index and 'src="_env.png"' in index
        assert saved(tmp_path) == ["HEAD.html", "_env.png", "_git/notes.html", "index.html"]


def test_a_link_a_thousand_folders_deep_costs_that_file_only(monkeypatch, tmp_path):
    """mkdir(parents=True) calls itself once per missing folder. macOS stops at
    its path limit first, so the error of Linux is raised here on any system."""
    real = Path.mkdir

    def mkdir(self, *args, **kwargs):
        if len(self.parts) > 1000:
            raise RecursionError("maximum recursion depth exceeded")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    deep = SITE + "a/" * 1500 + "x.png"
    pages = {SITE: html(f'<img src="{deep}"><img src="/z.png">'), deep: PNG, SITE + "z.png": PNG}
    code, _ = run_cli(monkeypatch, pages, tmp_path)
    assert code == 0
    assert saved(tmp_path) == ["index.html", "z.png"]
