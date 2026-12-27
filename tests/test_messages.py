"""What a run tells a person who has never seen this tool."""

import io
import json
import os
import subprocess
import sys

import pytest

from tests.fake_wayback import ORIGIN, ROOT, STATE_FILE, THROTTLED, TS, URL, Crawl, invoke, page
from wayback_archive import terminal
from wayback_archive.downloader import WaybackDownloader

OTHER = "https://other.example/"


def summary(run):
    return run.out.split("=" * 70)[-3:-1]


class TestSummary:
    def test_a_complete_copy(self, out):
        run = Crawl({ORIGIN + "/": page('<img src="a.png">'), ORIGIN + "/a.png": b"x" * 2048}, out)
        title, body = summary(run)
        size = (out / "index.html").stat().st_size + 2048
        assert title == "\nComplete: all linked pages and files were saved\n"
        assert body.splitlines()[1:] == [
            f"Site: {ORIGIN}/",
            "Captured: 1 January 2020",
            f"Saved: 1 page and 1 other file, {size / 1024:.1f} KB",
            "Files failed: 0",
            f"Open: {out / 'index.html'}",
        ]

    @pytest.mark.parametrize(
        "options, title",
        [
            ({"single_page": True}, "the page and its files were"),
            ({"exclude": ["zzz"]}, "files that your options allow"),
        ],
    )
    def test_complete_within_the_options(self, out, options, title):
        assert title in Crawl({ORIGIN + "/": page("text")}, out, **options).out

    def test_a_limited_copy_says_how_to_go_on_and_counts_over_a_resume(self, out):
        """Counted once each: the pages, the links and the scripts of both runs."""
        extra = f'<a href="{OTHER}">o</a><script src="https://cdn.example.net/x.js"></script>'
        site = {
            ORIGIN + "/": page(f'{extra}<img src="a.png"><img src="b.png"><a href="/p">p</a><a href="/q">q</a>'),
            ORIGIN + "/a.png": b"a",
            ORIGIN + "/b.png": b"b",
            ORIGIN + "/p": page(extra),
            ORIGIN + "/q": page(extra),
        }
        first = Crawl(site, out, max_files=2).out
        assert "Stopped at the file limit (2)" in first and "with a higher --max-files, or without it" in first
        assert "\nWaiting: 3 files. " in first and "\n  Files that saved pages need: 1. " in first
        Crawl(site, out, max_files=4)
        (out / "p.html").unlink()
        last = Crawl(site, out).out
        assert "\nSaved: 3 pages and 2 other files, " in last and "(2 new in this run)" in last
        assert "\nLinks to other sites: 3 turned into text. " in last
        assert "\nOnline only: scripts of cdn.example.net. " in last and "Waiting" not in last

    def test_failed_files_are_in_the_title(self, out):
        assert "\nFinished, but 1 file failed\n" in Crawl({ORIGIN + "/": page('<img src="a.png">')}, out).out

    def test_removed_links_name_no_option_to_who_asked_for_it(self, out):
        site = {ORIGIN + "/": page(f'<a href="{OTHER}">o</a>')}
        run = Crawl(site, out, remove_external_links_remove_anchors=True)
        assert "\nLinks to other sites: 1 removed\n" in run.out
        kept = Crawl(site, out, fresh=True, remove_external_links_keep_anchors=False)
        assert "Links to other sites" not in kept.out

    def test_an_interrupted_page_is_not_counted(self, out, monkeypatch):
        real = WaybackDownloader._store_page

        def stop(self, url, *args):
            real(self, url, *args)
            if url.endswith("/b"):
                raise KeyboardInterrupt

        site = {ORIGIN + "/": page('<a href="/b">b</a>'), ORIGIN + "/b": page("b")}
        monkeypatch.setattr(WaybackDownloader, "_store_page", lambda *a: stop(*a) or True)
        run = Crawl(site, out)
        assert "\nInterrupted\n" in run.out and "\nSaved: 1 page, " in run.out
        assert "Run the same command again to continue" in run.out
        assert list(json.loads(run[STATE_FILE])["summary"]["pages"]) == ["index.html"]

    def test_a_quiet_log_says_when(self, out):
        assert "\nEnded: 20" in Crawl({ORIGIN + "/": page("")}, out, quiet=True).out

    def test_in_the_container_the_path_is_explained(self, out, monkeypatch):
        monkeypatch.setenv("WAYBACK_ARCHIVE_CONTAINER", "1")
        run = Crawl({ORIGIN + "/": page("")}, out)
        assert "\nOpen: index.html in the folder that you mounted with -v (in the container: " in run.out
        assert "WAYBACK_ARCHIVE_CONTAINER=1" in (ROOT / "Dockerfile").read_text()

    def test_a_relative_folder_gives_a_full_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        run = Crawl({ORIGIN + "/": page("")}, "my copy")
        assert f"\nOpen: {os.path.join(os.getcwd(), 'my copy', 'index.html')}\n" in run.out


class TestDates:
    def served(self, out, stamps, monkeypatch, **options):
        """Each file as captured at its own date, which is where the archive redirects to."""
        real = WaybackDownloader._body_of

        def body_of(self, response):
            body = real(self, response)
            path = response.url.partition(ORIGIN)[2]
            self._last_final_url = response.url.replace(f"/web/{TS}", f"/web/{stamps[path]}")
            return body

        monkeypatch.setattr(WaybackDownloader, "_body_of", body_of)
        site = {ORIGIN + "/": page('<img src="/a.png"><img src="/b.png">'), ORIGIN + "/a.png": b"a"}
        return Crawl({**site, ORIGIN + "/b.png": b"b"}, out, **options)

    def test_the_dates_of_the_files_stay_known_over_a_resume(self, out, monkeypatch):
        stamps = {"/": "20200101000500", "/a.png": "20180203000000", "/b.png": "20210405000000"}
        assert "\nCaptured: 1 January 2020\n" in self.served(out, stamps, monkeypatch, max_files=1).out
        last = self.served(out, stamps, monkeypatch).out
        assert "\nCaptured: 1 January 2020. The files are from 3 February 2018 to 5 April 2021\n" in last

    def test_a_page_of_another_day_says_what_was_asked_for(self, out, monkeypatch):
        stamps = dict.fromkeys(("/", "/a.png", "/b.png"), "20200814101010")
        run = self.served(out, stamps, monkeypatch)
        assert "\nCaptured: 14 August 2020, the nearest to 1 January 2020\n" in run.out

    @pytest.mark.parametrize(
        "damage",
        [1, {"pages": {"a": "x"}}, {"pages": {"a": -1}}, {"script_hosts": [1]}, {"dates": ["20200101000000"]}]
        + [{"dates": ["20209901000000"] * 3}, {"dates": ["\x1b[2J"] * 3}],
    )
    def test_a_damaged_record_is_not_believed(self, out, damage):
        site = {ORIGIN + "/": page('<a href="/b">b</a>'), ORIGIN + "/b": page("b")}
        Crawl(site, out, max_files=1)
        state = json.loads((out / STATE_FILE).read_text())
        (out / STATE_FILE).write_text(json.dumps({**state, "summary": damage}))
        run = Crawl(site, out)
        assert "damaged" in str(run.err) and not run.urls


class TestWarnings:
    def test_a_quiet_run_names_the_file_once(self, out):
        gone = (403, b"", {"memento-datetime": "x"})
        site = {ORIGIN + "/": page('<img src="a.png"><img src="b.png">'), ORIGIN + "/a.png": gone}
        site |= {ORIGIN + "/b.png": b"b", WaybackDownloader.CDX_URL: b"[]"}
        log = Crawl(site, out, quiet=True).out.split("=" * 70)[0]
        assert log.count(ORIGIN) == 1 and log.startswith(f"{ORIGIN}/a.png\n         ⚠️  No good capture found\n")
        assert f"\n{ORIGIN}/a.png\n" not in Crawl(site, out, fresh=True).out

    def test_the_marks_need_no_utf8(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        terminal.print("⚠️  bad ✓ good café 日", file=stream, flush=True)
        assert raw.getvalue().decode("cp1252") == "[!]  bad [ok] good café \\u65e5\n"


class TestErrors:
    @pytest.mark.parametrize(
        "answer, words",
        [
            (THROTTLED, "asks for fewer requests (HTTP 429). Run the same command again in some minutes"),
            ((503, b"", {}), "unavailable at the moment. Run the same command again later (HTTP 503)"),
            ((404, b"", {}), "no usable copy of it. Check the spelling"),
            ((404, b"", {"memento-datetime": "x"}), "itself an error page (archived HTTP 404)"),
        ],
    )
    def test_the_start_page_error_says_who_and_what_next(self, out, answer, words):
        run = Crawl({ORIGIN + "/": answer, WaybackDownloader.CDX_URL: b"[]"}, out)
        assert str(run.err).startswith(f"Nothing was saved from {ORIGIN}/: the ") and words in str(run.err)

    def test_an_address_in_the_query_is_no_scheme(self, tmp_path):
        config = invoke(["example.com/go?to=http://other.org/a", "-o", str(tmp_path)])[1]
        assert WaybackDownloader(config).config.base_url == "https://example.com/go?to=http://other.org/a"

    def test_a_folder_of_unknown_files_is_explained(self, out):
        out.mkdir()
        (out / "index.html").write_text("mine")
        error = str(Crawl({}, out).err)
        assert "version 1.6.1 or older finished" in error and "They were left as they are" in error

    def test_fresh_says_that_the_old_files_stay(self, out):
        site = {ORIGIN + "/": page("")}
        assert "already stay" not in Crawl(site, out, fresh=True).out
        assert "already stay until this run replaces them" in Crawl(site, out, fresh=True).out

    def test_a_mistyped_option_gets_a_suggestion(self, capsys):
        code, _, error = invoke([URL, "--maxfiles=5"], capsys)
        assert code == 2 and "Did you mean --max-files?" in error and "wayback-archive --help" in error
        assert "Did you mean" not in invoke([URL, "--zebra"], capsys)[2]

    def test_a_mistyped_setting_in_the_env_file(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".env").write_text("MINIFY_CS=1\nMAX_FILE=2\nmax_files=3\nDATABASE_URL=x\nMAX_RETRIES=1\n")
        error = invoke([URL, "--quiet"], capsys)[2]
        assert error.count("Did you mean") == 3 - (os.name == "nt")
        assert "MINIFY_CS in ./.env is no setting of this tool. Did you mean MINIFY_CSS?" in error
        assert "DATABASE_URL" not in error and "MAX_RETRIES" not in error

    def test_settings_of_the_environment_are_shown(self, out, monkeypatch):
        monkeypatch.setenv("SINGLE_PAGE", "true")
        site = {ORIGIN + "/": page("")}
        assert "\nSet in the environment or .env: SINGLE_PAGE\n" in Crawl(site, out).out
        monkeypatch.delenv("SINGLE_PAGE")
        assert "Set in the environment" not in Crawl(site, out, fresh=True).out

    @pytest.mark.skipif(os.name == "nt", reason="POSIX pipes")
    @pytest.mark.parametrize("args, status", [(["--bogus"], 2), (["exampel"], 2), (["--help"], 0)])
    def test_the_status_survives_a_closed_pipe(self, tmp_path, args, status):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as pipe:
            run = subprocess.run(
                [sys.executable, "-m", "wayback_archive", *args],
                cwd=tmp_path,
                env=dict(os.environ, PYTHONPATH=str(ROOT)),
                stdout=pipe,
                stderr=pipe,
                timeout=20,
            )
        assert run.returncode == status
