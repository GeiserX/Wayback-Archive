"""The crawl loop: resuming an interrupted run, safe writes, and the summary."""

import contextlib
import io
import json
import os
from unittest.mock import patch
from urllib.parse import unquote

import pytest

from tests.fake_archive import saved
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

WAYBACK_URL = "https://web.archive.org/web/20200101000000/http://example.com/"
SITE = "http://example.com"


def _make_downloader(output_dir, wayback_url=WAYBACK_URL, max_files=None):
    os.environ["WAYBACK_URL"] = wayback_url
    config = Config()
    config.output_dir = str(output_dir)
    config.max_files = max_files
    return WaybackDownloader(config)


def _page(*paths):
    links = "".join(f'<a href="{SITE}{p}">x</a>' for p in paths)
    return f"<html><body>{links}</body></html>".encode()


def _site(n_pages):
    """A home page linking to n pages, each a plain page."""
    paths = [f"/p{i}.html" for i in range(n_pages)]
    pages = {SITE + "/": _page(*paths)}
    pages.update({SITE + p: _page() for p in paths})
    return pages


def _serve(dl, pages, interrupt_at=None, refuse=()):
    """Answer download_file from a dict of pages; return the list of calls."""
    calls = []

    def fake_download_file(url):
        calls.append(url)
        if url == interrupt_at:
            raise KeyboardInterrupt
        if url in refuse:
            dl._last_failure = "throttled"
            return None
        dl._last_failure = None
        return pages.get(url)

    dl.download_file = fake_download_file
    return calls


def _run(dl, pages, refuse=()):
    """Run download() against a dict of pages; return (calls, output)."""
    calls = _serve(dl, pages, refuse=refuse)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        dl.download()
    return calls, out.getvalue()


def _run_interrupted(dl, pages, interrupt_at):
    _serve(dl, pages, interrupt_at=interrupt_at)
    out = io.StringIO()
    with pytest.raises(KeyboardInterrupt), contextlib.redirect_stdout(out):
        dl.download()
    return out.getvalue()


def _state(output_dir):
    return json.loads((output_dir / WaybackDownloader.STATE_FILE).read_text())


class TestResume:
    def test_interrupted_run_resumes_without_refetching(self, tmp_path):
        out_dir = tmp_path / "out"
        pages = _site(4)
        out = _run_interrupted(_make_downloader(out_dir), pages, interrupt_at=SITE + "/p2.html")

        assert "\nInterrupted\n" in out
        assert "Saved: 3 pages, " in out
        state = _state(out_dir)
        assert state["complete"] is False
        assert state["queue"][0] == SITE + "/p2.html"  # the interrupted file goes back first
        assert not (out_dir / "p2.html").exists()

        calls, out = _run(_make_downloader(out_dir), pages)
        assert "Resuming: 3 files done, 2 queued" in out
        assert calls == [SITE + "/p2.html", SITE + "/p3.html"]
        assert "Saved: 5 pages, " in out and "(2 new in this run)" in out
        assert "\nComplete: all linked pages and files were saved\n" in out
        assert _state(out_dir)["complete"] is True
        assert saved(out_dir) == ["index.html"] + [f"p{i}.html" for i in range(4)]

    def test_same_folder_named_another_way_resumes(self, tmp_path, monkeypatch):
        pages = _site(3)
        _run_interrupted(_make_downloader(tmp_path / "out"), pages, interrupt_at=SITE + "/p1.html")
        monkeypatch.chdir(tmp_path)
        calls, _ = _run(_make_downloader("out"), pages)
        assert calls == [SITE + "/p1.html", SITE + "/p2.html"]

    def test_other_wayback_url_leaves_the_folder_alone(self, tmp_path):
        out_dir = tmp_path / "out"
        _run_interrupted(_make_downloader(out_dir), _site(2), interrupt_at=SITE + "/p1.html")

        other = "https://web.archive.org/web/20210101000000/http://example.com/"
        before = {p.name: p.read_bytes() for p in out_dir.iterdir()}
        dl = _make_downloader(out_dir, wayback_url=other)
        calls = _serve(dl, _site(2))
        with pytest.raises(RuntimeError, match="holds an unfinished copy of .*--fresh"):
            dl.download()
        assert calls == [] and {p.name: p.read_bytes() for p in out_dir.iterdir()} == before

    def test_state_is_saved_every_25_files(self, tmp_path):
        out_dir = tmp_path / "out"
        dl = _make_downloader(out_dir)
        pages = _site(30)
        seen = []
        real_save = dl._save_state

        def spy(*args):
            seen.append(len(dl.config.visited_urls))
            real_save(*args)

        dl._save_state = spy
        _run(dl, pages)
        assert seen == [0, 25]  # the first one just before the start page is written

    def test_resume_keeps_extensionless_kinds(self, tmp_path):
        # The extension an extensionless stylesheet got must survive the
        # restart, or the resumed run saves it as a page.
        out_dir = tmp_path / "out"
        css = b"body{color:red}"
        pages = {
            SITE + "/": b'<html><head><link rel="stylesheet" href="http://example.com/theme"></head>'
            b'<body><a href="http://example.com/a.html">a</a></body></html>',
            SITE + "/a.html": _page(),
            SITE + "/theme": css,
        }
        _run_interrupted(_make_downloader(out_dir), pages, interrupt_at=SITE + "/theme")
        _run(_make_downloader(out_dir), pages)
        assert (out_dir / "theme.css").read_bytes() == css


class TestStops:
    def test_max_files_names_what_was_left_and_can_resume(self, tmp_path):
        out_dir = tmp_path / "out"
        pages = _site(4)
        _, out = _run(_make_downloader(out_dir, max_files=2), pages)
        assert "\nWaiting: 3 files. Links to them do not open yet. To continue, " in out
        assert _state(out_dir)["complete"] is False

        calls, out = _run(_make_downloader(out_dir), pages)
        assert "Resuming: 2 files done, 3 queued" in out
        assert len(calls) == 3

    def test_refused_urls_are_retried_by_the_next_run(self, tmp_path):
        out_dir = tmp_path / "out"
        pages = _site(6)
        refused = {SITE + f"/p{i}.html" for i in range(1, 6)}
        with pytest.raises(RuntimeError, match="refused 5 requests in a row"):
            _run(_make_downloader(out_dir), pages, refuse=refused)

        calls, out = _run(_make_downloader(out_dir), pages)
        assert sorted(calls) == sorted(refused)
        assert "Files failed: 0" in out

    def test_a_refused_jquery_is_not_replaced_by_the_cdn(self, tmp_path):
        """The archive may have the site's own version, so the next run asks for it."""
        out_dir = tmp_path / "out"
        pages = {SITE + "/": _page("/jquery.js")}
        dl = _make_downloader(out_dir)
        with patch.object(dl, "_fetch_from_live_cdn", return_value=b"/*3.7.1*/") as live:
            _run(dl, pages, refuse={SITE + "/jquery.js"})
        assert not live.called and _state(out_dir)["queue"] == [SITE + "/jquery.js"]
        _run(_make_downloader(out_dir), {**pages, SITE + "/jquery.js": b"/*1.4.2*/"})
        assert (out_dir / "jquery.js").read_bytes() == b"/*1.4.2*/"

    def test_jquery_rescued_by_the_cdn_ends_a_refusal_streak(self, tmp_path):
        out_dir = tmp_path / "out"
        paths = [f"/p{i}.js" for i in range(4)] + ["/jquery.min.js"] + [f"/q{i}.js" for i in range(4)]
        pages = {SITE + "/": _page(*paths)}
        refused = {SITE + p for p in paths} - {SITE + "/jquery.min.js"}
        dl = _make_downloader(out_dir)
        with patch.object(dl, "_fetch_from_live_cdn", return_value=b"/*jq*/"):
            calls, out = _run(dl, pages, refuse=refused)
        assert len(calls) == 10 and "Refused or not answered by the Wayback Machine: " in out


class TestSummary:
    def test_failed_urls_are_listed_and_capped(self, tmp_path):
        paths = [f"/missing{i:02}.png" for i in range(53)]
        pages = {SITE + "/": b"<html><body>" + "".join(f'<img src="{SITE}{p}">' for p in paths).encode() + b"</body>"}
        _, out = _run(_make_downloader(tmp_path / "out"), pages)
        out = out[out.index("Finished, but 53 files failed") :]
        assert "Files failed: 53" in out
        assert "Saved: 1 page, " in out
        assert f"\n  {SITE}/missing00.png (no usable capture)\n" in out
        assert f"{SITE}/missing49.png" in out
        assert f"{SITE}/missing50.png" not in out
        assert "  ... and 3 more" in out

    def test_a_page_whose_processing_fails_counts_as_failed(self, tmp_path):
        out_dir = tmp_path / "out"
        pages = _site(1)
        dl = _make_downloader(out_dir)
        real = dl._process_html

        def flaky(html, base_url):
            if base_url.endswith("p0.html"):
                raise ValueError("broken")
            return real(html, base_url)

        dl._process_html = flaky
        _, out = _run(dl, pages)
        assert "Saved: 1 page, " in out
        assert "Files failed: 1" in out
        assert (out_dir / "p0.html").read_bytes() == pages[SITE + "/p0.html"]

    def test_an_archived_file_cannot_overwrite_the_state(self, tmp_path):
        out_dir = tmp_path / "out"
        pages = {SITE + "/": _page("/.wayback-archive-state.json"), SITE + "/.wayback-archive-state.json": b"{}"}
        _run(_make_downloader(out_dir, max_files=2), pages)
        assert (out_dir / "_.wayback-archive-state.json").read_bytes() == b"{}"
        assert _state(out_dir)["complete"] is True  # the tool's own

    @pytest.mark.parametrize(
        "name",
        [
            "/.WAYBACK-ARCHIVE-STATE.JSON",
            "/.Wayback-Archive-State.json%20",
            "/x/../.wayback-archive-%C5%BFtate.json",  # U+017F folds to "s"
            "/.waybac%E2%84%AA-archive-state.json",  # U+212A folds to "k"
            "/.way%E2%80%8Cback-archive-state.json",  # HFS+ skips U+200C
            "/.WAYBACK-ARCHIVE-STATE.JSON/x.png",  # a folder would stop every save
            "/.wayback-archive-1.part",
            "/a/.wayback-archive-1.PART",
            "/.wayback-archive-1.part/x.png",
        ],
    )
    def test_no_spelling_of_the_tools_own_files_is_written(self, tmp_path, name):
        out_dir = tmp_path / "out"
        pages = {SITE + "/": _page(name, "/p.html"), SITE + name: b"{}", SITE + "/p.html": _page()}
        _run(_make_downloader(out_dir), pages)
        assert _state(out_dir)["complete"] is True  # the tool's own
        (out_dir / WaybackDownloader.STATE_FILE).unlink()
        names = {p.name for p in out_dir.rglob("*")}
        assert "p.html" in names and not any(name.startswith(".") for name in names)
        # Behind the rename stands a check that knows these names as they are.
        dl = _make_downloader(out_dir)
        assert dl._is_own_file(out_dir / unquote(name).split("../")[-1].strip("/ "))

    @pytest.mark.parametrize("name", ["/wayback-archive-state.json", "/a/wayback-archive-1.part", "/x.part"])
    def test_other_names_are_still_stored(self, tmp_path, name):
        out_dir = tmp_path / "out"
        calls, out = _run(_make_downloader(out_dir), {SITE + "/": _page(name), SITE + name: b"{}"})
        assert "Files failed: 0" in out
        assert (out_dir / name[1:]).read_bytes() == b"{}"

    def test_a_resumed_queue_obeys_the_rules_of_a_link(self, tmp_path):
        out_dir = tmp_path / "out"
        _run(_make_downloader(out_dir, max_files=1), _site(1))
        path = out_dir / WaybackDownloader.STATE_FILE
        state = json.loads(path.read_text())
        state["queue"] = [SITE + "/../../save/http://other.example/", "file:///etc/passwd", SITE + "/p0.html"]
        path.write_text(json.dumps(state))
        calls, _ = _run(_make_downloader(out_dir), _site(1))
        assert calls == [SITE + "/save/http://other.example/", SITE + "/p0.html"]


class TestWriteFile:
    def test_a_failed_write_leaves_the_old_file_and_no_temp(self, tmp_path):
        dl = _make_downloader(tmp_path)
        target = tmp_path / "a.html"
        target.write_bytes(b"old")
        with patch("wayback_archive.downloader.os.replace", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                dl._write_file(target, "new")
        assert target.read_bytes() == b"old"
        assert [p.name for p in tmp_path.iterdir()] == ["a.html"]

    def test_text_is_encoded(self, tmp_path):
        dl = _make_downloader(tmp_path)
        dl._write_file(tmp_path / "a.css", "é", "utf-8")
        assert (tmp_path / "a.css").read_bytes() == "é".encode()

    def test_a_killed_run_leaves_no_partial_file_behind_the_next_run(self, tmp_path):
        out_dir = tmp_path / "out"
        (out_dir / "sub").mkdir(parents=True)
        (out_dir / ".wayback-archive-99999.part").write_bytes(b"half")
        (out_dir / "sub" / ".wayback-archive-99999.part").write_bytes(b"half")
        _run(_make_downloader(out_dir), _site(1))
        assert not list(out_dir.rglob("*.part"))

    def test_a_folder_named_like_a_partial_file_is_left_alone(self, tmp_path):
        """1.6.0 could store one, and every later run then ended at its first line."""
        folder = tmp_path / ".wayback-archive-1.part"
        folder.mkdir()
        (folder / "x.png").write_bytes(b"x")
        _run(_make_downloader(tmp_path), _site(1))
        assert (tmp_path / "p0.html").exists() and (folder / "x.png").exists()


class TestRedirectedStart:
    OLD = "http://old.com"
    OLD_WAYBACK = "https://web.archive.org/web/20200101000000/http://old.com/"
    PAGE = b'<html><body><a href="/a.html">a</a></body></html>'

    def _serve(self, dl, calls, interrupt_in_process=False, start=OLD + "/"):
        def fake_download_file(url):
            calls.append(url)
            dl._last_failure = None
            redirected = url == start
            dl._last_final_url = "https://web.archive.org/web/20200101000000/http://new.com/" if redirected else None
            return self.PAGE

        dl.download_file = fake_download_file
        if interrupt_in_process:

            def interrupt(html, base_url):
                raise KeyboardInterrupt

            dl._process_html = interrupt

    @pytest.mark.parametrize("start", ["", "#top", "x/../index.html"])
    def test_interrupt_on_a_redirected_start_page_resumes_on_the_new_host(self, tmp_path, start):
        out_dir = tmp_path / "out"
        # The address of the start page goes through the rules of a link.
        wayback_url, start = self.OLD_WAYBACK + start, self.OLD + "/" + start.removeprefix("x/../")
        dl = _make_downloader(out_dir, wayback_url=wayback_url)
        self._serve(dl, [], interrupt_in_process=True, start=start)
        with pytest.raises(KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()):
            dl.download()
        assert _state(out_dir)["domain"] == "old.com"

        calls = []
        dl = _make_downloader(out_dir, wayback_url=wayback_url)
        self._serve(dl, calls, start=start)
        with contextlib.redirect_stdout(io.StringIO()):
            dl.download()
        assert calls == [start, "http://new.com/a.html"]


class TestDamagedState:
    def test_a_state_missing_a_field_is_ignored(self, tmp_path):
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        (out_dir / WaybackDownloader.STATE_FILE).write_text(
            json.dumps({"version": 2, "complete": False, "start_url": SITE + "/", "wayback_url": WAYBACK_URL})
        )
        calls, out = _run(_make_downloader(out_dir), _site(1))
        assert "starting fresh" in out
        assert calls == [SITE + "/", SITE + "/p0.html"]


class TestStartPageNotProcessed:
    def test_a_raw_saved_start_page_is_not_called_unsaved(self, tmp_path):
        out_dir = tmp_path / "out"
        dl = _make_downloader(out_dir)

        def broken(html, base_url):
            raise ValueError("broken")

        dl._process_html = broken
        with pytest.raises(RuntimeError, match="saved raw but could not be processed") as error:
            _run(dl, _site(1))
        assert "Nothing was saved" not in str(error.value)
        assert (out_dir / "index.html").exists()
