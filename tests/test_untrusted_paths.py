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
            ("http://h/a/%2E%2E/x", "http://h/x"),
            ("http://h/a/%2e%2e/x", "http://h/x"),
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
        parts = ["..", ".", "%2e%2E", "%2E%2E", ".%2e", "%252e%252e", "..;x", "", "a", "..\\..", "a%2f..%2f..", "save"]
        for mix in itertools.product(parts, repeat=3):
            url = SITE + "/".join(mix)
            for asked in (dl._crawl_url(url, SITE), dl._normalize_url(url, SITE)):
                wire = requests.Request("GET", dl._convert_to_wayback_url_with_timestamp(asked)).prepare().url
                match = CAPTURE.match(wire)
                assert match and match.group(1).startswith(SITE), (url, wire)
                assert not {".", ".."} & set(wire.split("/")), (url, wire)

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
            ("https://static1.squarespace.com/static/", "image", "static1.squarespace.com/static/index.html"),
            ("https://static1.squarespace.com/a%2f", None, "static1.squarespace.com/a/index.html"),
            ("https://fonts.gstatic.com/s/a%20b/v1/c.woff2", None, "fonts.gstatic.com/s/a b/v1/c.woff2"),
        ],
    )
    def test_ordinary_names_do_not_change(self, tmp_path, url, kind, stored):
        assert _downloader(tmp_path)._get_local_path(url, kind) == tmp_path / stored

    def test_a_cdn_folder_and_a_file_in_it_are_both_stored(self, monkeypatch, tmp_path):
        folder = "https://static1.squarespace.com/static/a/"
        pages = {SITE: html(f'<img src="{folder}"><img src="{folder}b.png">'), folder: PNG, folder + "b.png": PNG}
        run_cli(monkeypatch, pages, tmp_path)
        assert saved(tmp_path) == [
            "index.html",
            "static1.squarespace.com/static/a/b.png",
            "static1.squarespace.com/static/a/index.html",
        ]
        index = (tmp_path / "index.html").read_text()
        assert 'src="static1.squarespace.com/static/a/index.html"' in index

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

    @pytest.mark.parametrize("late", [False, True])
    def test_a_linked_folder_leads_no_file_out(self, monkeypatch, tmp_path, late):
        """A folder that is a link before the run, or becomes one during it."""
        out, outside = tmp_path / "out", tmp_path / "outside"
        out.mkdir()
        outside.mkdir()
        try:
            (tmp_path / "probe").symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("this account may not create symlinks")
        link = out / "d"
        fetch = WaybackDownloader.download_file

        def fetch_and_link(self, url):
            if url.endswith("/first.png"):
                link.symlink_to(outside, target_is_directory=True)
            return fetch(self, url)

        if late:
            monkeypatch.setattr(WaybackDownloader, "download_file", fetch_and_link)
        else:
            link.symlink_to(outside, target_is_directory=True)
        pages = {
            SITE: html('<img src="/first.png"><img src="/d/a.png"><img src="/d/e/b.png"><img src="/z.png">'),
            **{SITE + name: PNG for name in ("first.png", "d/a.png", "d/e/b.png", "z.png")},
        }
        run_cli(monkeypatch, pages, out)
        assert link.is_symlink()
        assert not list(outside.iterdir())
        assert (out / "z.png").read_bytes() == PNG

    def test_links_do_not_walk_the_disk(self, monkeypatch, tmp_path):
        """realpath once per link of a page a thousand folders deep took minutes on Linux."""
        dl = _downloader(tmp_path)
        monkeypatch.setattr(os.path, "realpath", lambda *a, **k: pytest.fail("asked the disk"))
        assert dl._get_local_path(SITE + "a/b.png") == tmp_path / "a" / "b.png"

    @pytest.mark.parametrize(
        "css, rewritten",
        [
            ("a{b:url(.t/c.png)}", "a{b:url(_.t/c.png)}"),
            ("a{b:URL(.t/c.png)}", "a{b:url(_.t/c.png)}"),
            # A backslash is an escape in CSS, not a folder.
            (r"a{b:url(img/a\ b.png)}", r"a{b:url(img/a\ b.png)}"),
        ],
    )
    def test_a_relative_url_follows_its_file(self, monkeypatch, tmp_path, css, rewritten):
        style = css[2:-1]
        run_cli(monkeypatch, {SITE: html(f"<style>{css}</style><p style='{style}'>x</p>")}, tmp_path, "--no-minify-css")
        page = (tmp_path / "index.html").read_text()
        assert rewritten in page
        assert f'<p style="{rewritten[2:-1]}">' in page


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
            (SITE + ".git/config", "_.git/config.html"),
            (SITE + ".GIT/config.txt", "_.GIT/config.txt"),
            (SITE + "a/.git/hooks/x.sh", "a/_.git/hooks/x.sh"),
            (SITE + ".g\u200cit/x.txt", "_.g\u200cit/x.txt"),
            (SITE + "\u200c.git/x.txt", "_\u200c.git/x.txt"),
            (SITE + "git~1/x.txt", "_git~1/x.txt"),
            (SITE + "GIT~2/x.txt", "_GIT~2/x.txt"),
            (SITE + ".hg/hgrc.txt", "_.hg/hgrc.txt"),
            (SITE + ".htaccess", "_.htaccess.html"),
            (SITE + ".vscode/tasks.json", "_.vscode/tasks.json"),
            (SITE + ".well-known.d/x.json", "_.well-known.d/x.json"),
            (SITE + "..x/y.png", "_..x/y.png"),
            (SQUARESPACE + ".hg/hgrc", "static1.squarespace.com/_.hg/hgrc"),
            (SQUARESPACE + ".npmrc", "static1.squarespace.com/_.npmrc"),
            (SITE + ".git./x.txt", "_.git/x.txt"),
            (SITE + ".env", "_.env.html"),
            (SITE + ".ENV", "_.ENV.html"),
            (SITE + ".env%20", "_.env.html"),
            (SQUARESPACE + ".env", "static1.squarespace.com/_.env"),
            (SQUARESPACE + "HEAD", "static1.squarespace.com/HEAD_"),
            (SQUARESPACE + "a/head.", "static1.squarespace.com/a/head_"),
            (SQUARESPACE + "HE\u200cAD", "static1.squarespace.com/HE\u200cAD_"),
            (SQUARESPACE + "HE%EF%B8%8FAD", "static1.squarespace.com/HE\ufe0fAD_"),  # ext4 folders with case folding
            (SQUARESPACE + "HEAD%EF%80%80", "static1.squarespace.com/HEAD_"),  # U+F000, dropped on exFAT
            (SQUARESPACE + "HEAD%EF%83%BF", "static1.squarespace.com/HEAD_"),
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
            (SITE + "git~x/x.png", "git~x/x.png"),
            (SITE + "a.b/c.d.png", "a.b/c.d.png"),
            (SITE + "\u65e5\u672c/x.png", "\u65e5\u672c/x.png"),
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
        assert 'href="HEAD.html"' in index and 'href="_.git/notes.html"' in index and 'src="_.env.png"' in index
        assert saved(tmp_path) == ["HEAD.html", "_.env.png", "_.git/notes.html", "index.html"]


class TestLinksFollowTheStoredName:
    """A browser must find every file that is stored under another name."""

    def _check(self, out, sheet, names):
        text = (out / sheet).read_text(encoding="utf-8")
        for name in names:
            assert name in text, (name, text)
            assert (out / sheet).parent.joinpath(name).read_bytes() == PNG

    def test_from_every_attribute_to_a_cdn_file(self, monkeypatch, tmp_path):
        cdn = SQUARESPACE + ".img/"
        page = html(
            f'<link rel="icon" href="{cdn}a.png"><img src="{cdn}b.png"><img srcset="{cdn}c.png 1x">'
            f'<img data-src="{cdn}d.png"><video poster="{cdn}e.png"></video><p style="background:url({cdn}f.png)">x</p>'
        )
        pages = {SITE: page, **{f"{cdn}{n}.png": PNG for n in "abcdef"}}
        run_cli(monkeypatch, pages, tmp_path)
        self._check(tmp_path, "index.html", [f"static1.squarespace.com/_.img/{n}.png" for n in "abcdef"])

    def test_from_a_stylesheet(self, monkeypatch, tmp_path):
        css = (
            "a{b:url(.t/a.png)} a{b:url( '.t/b.png' )} a{b:url(\"../.u/c.png\")} a{b:url(./.t/d.png#x)}"
            " a{b:url(ok/e.png)} a{b:url('ok/f.png')} a{b:url({{x}}.png)} a{b:url(data:x)} a{b:url(#i)}"
            " @import url(.t/g.css); @import '.t/h.css';"
        )
        pages = {SITE: b'<!DOCTYPE html><html><link rel="stylesheet" href="/css/s.css"></html>'}
        pages[SITE + "css/s.css"] = css.encode()
        files = ("css/.t/a.png", "css/.t/b.png", ".u/c.png", "css/.t/d.png", "css/ok/e.png", "css/ok/f.png")
        pages.update({SITE + name: PNG for name in files})
        pages.update({SITE + "css/.t/g.css": b"a{}", SITE + "css/.t/h.css": b"a{}"})
        run_cli(monkeypatch, pages, tmp_path, "--no-minify-css")
        self._check(
            tmp_path, "css/s.css", ["_.t/a.png", "_.t/b.png", "../_.u/c.png", "_.t/d.png", "ok/e.png", "ok/f.png"]
        )
        text = (tmp_path / "css/s.css").read_text()
        # What needs no new name stays as it was written.
        for kept in ("_.t/d.png#x)", "url(ok/e.png)", "url('ok/f.png')", "url({{x}}.png)", "url(data:x)", "url(#i)"):
            assert kept in text, text
        assert "@import url(_.t/g.css)" in text and '@import "_.t/h.css"' in text
        assert (tmp_path / "css/_.t/g.css").exists() and (tmp_path / "css/_.t/h.css").exists()

    def test_from_a_style_on_a_page(self, monkeypatch, tmp_path):
        pages = {SITE: html('<style>a{b:url(.t/a.png)}</style><p style="background:url(.t/b.png)">x</p>')}
        pages.update({SITE + ".t/a.png": PNG, SITE + ".t/b.png": PNG})
        run_cli(monkeypatch, pages, tmp_path)
        self._check(tmp_path, "index.html", ["_.t/a.png", "_.t/b.png"])

    def test_not_with_relative_links_off(self, monkeypatch, tmp_path):
        pages = {SITE: html("<style>a{b:url(.t/a.png)}</style>")}
        run_cli(monkeypatch, pages, tmp_path, "--no-make-internal-links-relative")
        assert "url(.t/a.png)" in (tmp_path / "index.html").read_text()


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
