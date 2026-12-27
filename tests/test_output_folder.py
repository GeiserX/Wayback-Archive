"""What a run does with the folder it is given: a finished copy, an unfinished one, or
somebody's own files. And what it leaves there when it fails or is killed."""

import errno
import json
import os
import subprocess
import sys

import pytest
import requests

import wayback_archive
from tests.fake_archive import saved
from tests.fake_wayback import ORIGIN, ROOT, STATE_FILE, THROTTLED, TS, Crawl, is_complete, make, page, symlink
from wayback_archive import cli
from wayback_archive.base import SettingsError
from wayback_archive.downloader import WaybackDownloader

SITE = {ORIGIN + "/": page('<a href="/b">b</a><img src="/gone.png">'), ORIGIN + "/b": page("b")}
OTHER = "http://other.org/"
unix = pytest.mark.skipif(sys.platform == "win32" or not hasattr(os, "geteuid"), reason="needs Unix file modes")
no_root = pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root may write anywhere")


def everything(folder):
    """Every name below the folder, with the bytes of the files."""
    return {p.relative_to(folder).as_posix(): p.is_file() and p.read_bytes() for p in folder.rglob("*")}


def killed_after(monkeypatch, name):
    """End the run at the moment after a file of this name was written, with no clean-up."""
    real, dead = WaybackDownloader._write_file, []

    def write(self, path, *args):
        if dead:
            raise OSError("this process is gone")
        real(self, path, *args)
        if path.name == name:
            dead.append(name)
            raise KeyboardInterrupt

    monkeypatch.setattr(WaybackDownloader, "_write_file", write)


class TestFinishedCopy:
    def test_the_same_command_changes_and_asks_nothing(self, out):
        Crawl(SITE, out)
        (out / "index.html").write_text("edited")
        before = everything(out)
        run = Crawl(SITE, out)
        assert not run.err and not run.urls and everything(out) == before
        assert "is finished, but 1 file failed. It was captured on 1 January 2020." in run.out and "--fresh" in run.out
        assert f"Open: {out / 'index.html'}" in run.out

    def test_the_command_line_ends_with_0(self, out, monkeypatch, capsys):
        Crawl(SITE, out)
        monkeypatch.setattr(WaybackDownloader, "download_file", lambda *a: pytest.fail("a request"))
        cli.main([f"https://web.archive.org/web/{TS}/{ORIGIN}/", "-o", str(out)])
        assert "is finished" in capsys.readouterr().out

    def test_fresh_downloads_it_again(self, out):
        Crawl(SITE, out)
        (out / "index.html").write_text("edited")
        run = Crawl(SITE, out, fresh=True)
        assert run.originals[0] == ORIGIN + "/" and "edited" not in run["index.html"] and is_complete(out)

    def test_the_record_says_what_the_copy_is(self, out):
        Crawl(SITE, out, minify_js=True)
        record = json.loads((out / STATE_FILE).read_text())
        assert record["complete"] and record["start_url"] == ORIGIN + "/" and record["original_timestamp"] == TS
        assert record["options"]["minify_js"] is True and record["files_downloaded"] == 2
        assert record["start_page"] == "index.html" and list(record["failed"]) == [ORIGIN + "/gone.png"]
        assert len((out / STATE_FILE).read_text()) < 2000

    def test_other_options_are_named(self, out):
        Crawl(SITE, out)
        before = everything(out)
        run = Crawl(SITE, out, remove_ads=False)
        assert "--remove-ads" in str(run.err) and not run.urls and everything(out) == before

    def test_without_its_start_page_it_is_not_complete(self, out):
        Crawl(SITE, out)
        (out / "index.html").unlink()
        run = Crawl(SITE, out)
        assert "start page is gone" in str(run.err) and not run.urls

    def test_after_rm_star_the_site_is_downloaded_again(self, out):
        """rm -rf copy/* leaves the hidden record."""
        Crawl(SITE, out)
        for name in ("index.html", "b.html"):
            (out / name).unlink()
        run = Crawl(SITE, out)
        assert not run.err and run.originals[0] == ORIGIN + "/" and saved(out) == ["b.html", "index.html"]

    @pytest.mark.parametrize("field, value", [("start_page", "../../secret.html"), ("start_page", "/etc/hosts")])
    def test_a_record_cannot_name_a_file_outside(self, out, field, value):
        Crawl(SITE, out)
        (out.parent / "secret.html").write_text("x")
        record = json.loads((out / STATE_FILE).read_text())
        (out / STATE_FILE).write_text(json.dumps({**record, field: value}))
        run = Crawl(SITE, out)
        assert run.err and "secret" not in run.out and "/etc" not in run.out

    @pytest.mark.parametrize(
        "field, value",
        [
            ("options", 1),
            ("start_page", None),
            ("files_downloaded", "2"),
            ("files_downloaded", True),
            ("failed", ["x"]),
            ("failed", {"a": 1}),
        ]
        + [("original_timestamp", "\x1b[31m"), ("complete", "yes"), ("version", [])],
    )
    def test_a_damaged_record_stops_the_run(self, out, field, value):
        Crawl(SITE, out)
        record = json.loads((out / STATE_FILE).read_text())
        (out / STATE_FILE).write_text(json.dumps({**record, field: value}))
        run = Crawl(SITE, out)
        assert isinstance(run.err, SettingsError) and "is of no use" in str(run.err) and not run.urls


class TestSomethingElseInTheFolder:
    def test_a_link_to_the_record_of_another_copy(self, out, tmp_path):
        Crawl(SITE, tmp_path / "finished")
        out.mkdir(exist_ok=True)
        (out / "index.html").write_text("mine")
        try:
            (out / STATE_FILE).symlink_to(tmp_path / "finished" / STATE_FILE)
        except OSError:
            pytest.skip("no links here")
        run = Crawl(SITE, out)
        assert isinstance(run.err, SettingsError) and "a link" in str(run.err) and not run.urls
        assert (out / "index.html").read_text() == "mine"

    @pytest.mark.parametrize("limit, kind", [(None, "a complete copy"), (1, "an unfinished copy")])
    def test_a_copy_of_another_address(self, out, limit, kind):
        Crawl(SITE, out, max_files=limit)
        before = everything(out)
        run = Crawl({OTHER: page("other")}, out, url=OTHER)
        assert isinstance(run.err, SettingsError) and not run.urls and everything(out) == before
        assert all(word in str(run.err) for word in (str(out), kind, "-o", "--fresh"))

    def test_another_date_is_another_copy(self, out):
        Crawl(SITE, out)
        run = Crawl(SITE, out, ts="20210101000000")
        assert "a complete copy" in str(run.err) and not run.urls

    @pytest.mark.parametrize("name", ["index.html", "deep/er/notes.txt"])
    def test_files_of_the_user(self, out, name):
        (out / name).parent.mkdir(parents=True)
        (out / name).write_text("mine")
        run = Crawl(SITE, out)
        assert isinstance(run.err, SettingsError) and not run.urls and everything(out)[name] == b"mine"
        assert STATE_FILE not in everything(out)
        assert not Crawl(SITE, out, fresh=True).err

    def test_hidden_files_and_empty_folders_do_not_count(self, out):
        """A mounted Docker folder often has them, and a new disk has lost+found."""
        (out / "lost+found").mkdir(parents=True)
        (out / ".git").mkdir()
        (out / ".git/config").write_text("mine")
        (out / ".DS_Store").write_text("x")
        run = Crawl(SITE, out)
        assert not run.err and (out / ".git/config").read_text() == "mine" and is_complete(out)

    def test_the_exit_status_is_2(self, out, capsys):
        out.mkdir()
        (out / "index.html").write_text("mine")
        with pytest.raises(SystemExit) as stop:
            cli.main([f"https://web.archive.org/web/{TS}/{ORIGIN}/", "-o", str(out)])
        error = capsys.readouterr().err
        assert stop.value.code == 2 and error.startswith("Error: The folder") and error.count("\n") == 1


class TestTheSameStartTypedAnotherWay:
    @pytest.mark.parametrize("first, second", [("", "/"), ("/", ""), ("/", "/#top"), ("/", ":80/")])
    @pytest.mark.parametrize("limit", [1, None])
    def test_it_is_the_same_copy(self, out, first, second, limit):
        Crawl({**SITE, ORIGIN: SITE[ORIGIN + "/"]}, out, url=ORIGIN + first, max_files=limit)
        run = Crawl(SITE, out, url=ORIGIN + second)
        assert not run.err and ORIGIN + "/" not in run.originals
        assert set(run.originals) == ({ORIGIN + "/b", ORIGIN + "/gone.png"} if limit else set())

    def test_a_query_is_another_page(self, out):
        Crawl(SITE, out)
        assert Crawl(SITE, out, url=ORIGIN + "/?p=2").err


class TestUnfinishedCopy:
    def test_a_file_that_is_gone_is_asked_for_again(self, out):
        site = {**SITE, ORIGIN + "/": page('<a href="/b">b</a><a href="/c">c</a>'), ORIGIN + "/c": page("c")}
        Crawl(site, out, max_files=2)
        (out / "b.html").unlink()
        run = Crawl(site, out)
        assert run.originals == [ORIGIN + "/b", ORIGIN + "/c"] and "Files gone from the folder: 1" in run.out
        assert "Saved: 3 pages, " in run.out and saved(out) == ["b.html", "c.html", "index.html"]

    def test_the_start_page_too(self, out):
        Crawl(SITE, out, max_files=1)
        (out / "index.html").unlink()
        run = Crawl(SITE, out)
        assert ORIGIN + "/" in run.originals and saved(out) == ["b.html", "index.html"]

    def test_a_run_killed_at_its_first_file_goes_on(self, out, monkeypatch):
        with monkeypatch.context() as patch:
            killed_after(patch, "index.html")
            assert isinstance(Crawl(SITE, out).err, KeyboardInterrupt)
        run = Crawl(SITE, out)
        assert not run.err and saved(out) == ["b.html", "index.html"] and is_complete(out)

    def test_a_fresh_run_that_is_killed_does_not_leave_the_old_progress(self, out, monkeypatch):
        """Or the next run goes on from the old list over the new pages."""
        Crawl(SITE, out, max_files=1)
        with monkeypatch.context() as patch:
            killed_after(patch, "index.html")
            Crawl({OTHER: page("other")}, out, url=OTHER, fresh=True)
        progress = json.loads((out / STATE_FILE).read_text())
        assert progress["start_url"] == OTHER and progress["queue"] == [OTHER] and progress["visited"] == []

    @pytest.mark.parametrize("answer", [(404, b"", {}), THROTTLED, KeyboardInterrupt()], ids=["404", "429", "Ctrl-C"])
    def test_a_fresh_run_without_a_page_leaves_all_as_it_was(self, out, answer):
        Crawl(SITE, out, max_files=1)
        before = everything(out)
        assert Crawl({OTHER: answer}, out, url=OTHER, fresh=True).err
        assert everything(out) == before


class TestNothingSaved:
    def test_no_folder_is_left(self, tmp_path):
        run = Crawl({}, tmp_path / "a/b")
        assert "Nothing was saved" in str(run.err) and list(tmp_path.iterdir()) == []

    def test_a_folder_that_was_there_stays(self, out):
        out.mkdir()
        assert Crawl({}, out).err and out.is_dir() and everything(out) == {}

    def test_after_a_refusal_the_same_command_goes_on(self, out):
        run = Crawl({ORIGIN + "/": THROTTLED}, out)
        assert "Run the same command again" in str(run.err) and "HTTP 429" in str(run.err)
        assert list(everything(out)) == [STATE_FILE]
        assert not Crawl(SITE, out).err and saved(out) == ["b.html", "index.html"]

    def test_a_failed_connection_is_a_phrase(self, out):
        run = Crawl({ORIGIN + "/": requests.exceptions.ConnectionError("x")}, out)
        assert "the Wayback Machine could not be reached. Check your network connection" in str(run.err)


@unix
@no_root
class TestFoldersThatCannotBeWritten:
    def test_it_is_said_before_the_first_request(self, out):
        out.mkdir()
        out.chmod(0o555)
        try:
            with pytest.raises(OSError, match="Cannot write to the output folder") as error:
                wayback_archive.download(f"https://web.archive.org/web/{TS}/{ORIGIN}/", str(out))
        finally:
            out.chmod(0o755)
        assert error.value.filename == str(out) and error.value.errno == errno.EACCES

    def test_a_repaired_subfolder_gets_its_files(self, out):
        site = {ORIGIN + "/": page('<img src="/i/a.png"><img src="/i/n/b.png">')}
        site.update({ORIGIN + "/i/a.png": b"A", ORIGIN + "/i/n/b.png": b"B"})
        (out / "i").mkdir(parents=True)
        (out / "i").chmod(0o555)
        try:
            run = Crawl(site, out)
        finally:
            (out / "i").chmod(0o755)
        assert "Not written: 2" in run.out and "Repair the folder" in run.out and "Refused" not in run.out
        again = Crawl(site, out)
        assert again.originals == [ORIGIN + "/i/a.png", ORIGIN + "/i/n/b.png"]
        assert saved(out) == ["i/a.png", "i/n/b.png", "index.html"] and is_complete(out)


class TestTwoRunsAtOnce:
    # It holds the folder as a run does, and says when.
    HOLDER = (
        "import sys; sys.path.insert(0, sys.argv[2])\n"
        "from tests.fake_wayback import make\n"
        "with make({}, sys.argv[1])[0]._folder_lock():\n"
        "    print('held', flush=True); sys.stdin.read()\n"
    )

    @unix
    def test_the_second_one_stops_and_a_killed_one_leaves_no_lock(self, out):
        out.mkdir()
        command = [sys.executable, "-c", self.HOLDER, str(out), str(ROOT)]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as holder:
            try:
                assert holder.stdout and holder.stdout.readline() == b"held\n"
                run = Crawl(SITE, out)
                assert "Another run is using the folder" in str(run.err) and not run.urls and everything(out) == {}
            finally:
                holder.kill()
        assert not Crawl(SITE, out).err

    @pytest.mark.parametrize("module", [None, "broken"])
    def test_without_locks_the_run_goes_on(self, out, monkeypatch, module):
        """Windows has no fcntl, and a network disk can refuse a lock."""
        if module:

            class module:  # noqa: N801
                LOCK_EX = LOCK_NB = 0

                @staticmethod
                def flock(*args):
                    raise OSError(errno.ENOLCK, "No locks available")

        monkeypatch.setitem(sys.modules, "fcntl", module)
        assert not Crawl(SITE, out).err


class TestResult:
    def get(self, site, out, **options):
        return make(site, out, **options)[0].download()

    def test_a_finished_run(self, out):
        result = self.get(SITE, out)
        assert (result.downloaded, result.waiting, result.timestamp) == (2, 0, TS)
        assert list(result.failed) == [ORIGIN + "/gone.png"] and result.failed[ORIGIN + "/gone.png"]
        assert result.start_page == out / "index.html"
        assert self.get(SITE, out) == result  # the finished copy says the same
        with pytest.raises(AttributeError):
            result.downloaded = 0

    def test_a_limited_run(self, out):
        assert self.get(SITE, out, max_files=1).waiting == 2

    def test_the_function_returns_it(self, out, monkeypatch):
        monkeypatch.setattr(WaybackDownloader, "download_file", lambda self, url: SITE.get(url))
        result = wayback_archive.download(f"https://web.archive.org/web/{TS}/{ORIGIN}/", str(out))
        assert result.downloaded == 2 and result.start_page == out / "index.html"


def test_a_terminated_run_prints_its_summary(out):
    run = Crawl({**SITE, ORIGIN + "/b": SystemExit(143)}, out)
    assert "\nInterrupted\n" in run.out and "Saved: 1 page, " in run.out


def test_a_page_of_a_million_tags_is_saved_as_it_came(out, monkeypatch):
    monkeypatch.setattr(WaybackDownloader, "MAX_TAGS", 50)
    big = page("<b>" * 60)
    run = Crawl({**SITE, ORIGIN + "/b": big}, out)
    assert (out / "b.html").read_bytes() == big and "too many tags" in run.out and is_complete(out)


def test_a_link_to_a_hidden_folder_is_not_followed(tmp_path):
    (tmp_path / ".git").mkdir()
    symlink(tmp_path / "x", ".git")
    run = Crawl({ORIGIN + "/": page('<a href="/x/hook">h</a>'), ORIGIN + "/x/hook": page("h")}, tmp_path, fresh=True)
    assert not list((tmp_path / ".git").iterdir()) and "hidden folder" in run.out
