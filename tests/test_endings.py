"""How a run ends when something is missing, and what it tells the user to type next."""

import json
import os

import pytest
import requests

from tests.fake_wayback import CDN, ORIGIN, STATE_FILE, THROTTLED, TS, URL, Crawl, is_complete, make, page
from wayback_archive import cli
from wayback_archive.downloader import WaybackDownloader

CDX = WaybackDownloader.CDX_URL
A, B = ORIGIN + "/a.png", ORIGIN + "/b.png"
SITE = {ORIGIN + "/": page('<img src="a.png"><img src="b.png">'), A: b"a", B: b"b"}
ARCHIVED_403 = (403, b"", {"memento-datetime": "x"})


def moved(path, stamp=TS, host="other.org"):
    return (302, b"", {"Location": f"https://web.archive.org/web/{stamp}/http://{host}{path}"})


MOVED = {
    ORIGIN + "/": moved("/new/", "20220101000000"),
    "http://other.org/new/": page('<img src="a.png"><a href="b">b</a>'),
    "http://other.org/new/a.png": b"a",
    "http://other.org/new/b": page('<a href="/">home</a>'),
    "http://other.org/": page("home"),
}


class TestLostStartPage:
    def lose(self, out, site, max_files=2):
        Crawl(site, out, max_files=max_files)
        (out / "index.html").unlink()

    def test_it_is_asked_for_first(self, out):
        self.lose(out, SITE)
        run = Crawl(SITE, out)
        assert run.originals == [ORIGIN + "/", B] and not run.err and is_complete(out)

    def test_first_also_after_a_refusal(self, out):
        self.lose(out, SITE, max_files=1)
        assert str(Crawl({**SITE, ORIGIN + "/": THROTTLED}, out, max_files=1).err).startswith("Nothing was saved")
        assert Crawl(SITE, out).originals[0] == ORIGIN + "/"

    def test_without_it_the_copy_is_not_complete(self, out, monkeypatch):
        self.lose(out, SITE)
        rest = {B: b"b"}
        run = Crawl(rest, out)
        assert "The copy has no start page" in str(run.err) and "HTTP 404" in str(run.err)
        assert "Complete" not in run.out and "Refused" not in run.out and (out / "b.png").is_file()
        assert not is_complete(out) and json.loads(run[STATE_FILE])["queue"] == [ORIGIN + "/"]
        monkeypatch.setattr(cli, "WaybackDownloader", lambda config: make(rest, out)[0])
        with pytest.raises(SystemExit) as end:
            cli.main([URL, "-o", str(out)])
        assert end.value.code == 1
        run = Crawl(SITE, out)
        assert run.originals == [ORIGIN + "/"] and not run.err and is_complete(out)

    @pytest.mark.parametrize("trouble", [None, (404, b"", {}), KeyboardInterrupt()])
    def test_on_a_site_that_moved(self, out, trouble):
        self.lose(out, MOVED)
        if trouble:
            assert Crawl({**MOVED, ORIGIN + "/": trouble}, out).err
            assert not (out / "index.html").exists() and not is_complete(out)
        last = Crawl(MOVED, out)
        assert last.originals[0] == ORIGIN + "/" and not last.err and is_complete(out)
        assert 'src="new/a.png"' in last["index.html"]
        assert sorted(file.name.partition("~")[0] for file in out.rglob("*.html")) == ["b.html", "index", "index.html"]

    @pytest.mark.parametrize("now", [moved("/", host="new.org"), page('<img src="a.png"><img src="b.png">')])
    def test_a_page_of_another_host_does_not_get_the_old_files(self, out, now):
        both = {f"http://{host}/{name}.png": host.encode() for host in ("other.org", "new.org") for name in "ab"}
        body = page('<img src="a.png"><img src="b.png">')
        site = {**SITE, **both, "http://other.org/": body, "http://new.org/": body}
        self.lose(out, {**site, ORIGIN + "/": moved("/")})
        run = Crawl({**site, ORIGIN + "/": now}, out)
        assert "Make a new copy in a new folder" in str(run.err) and not (out / "index.html").exists()
        assert not is_complete(out) and (out / "a.png").read_bytes() == b"other.org"
        assert not Crawl({**site, ORIGIN + "/": moved("/")}, out).err and is_complete(out)

    def test_the_waiting_files_have_a_host_too(self, out):
        """The start page was the only saved file, and what waits is of its host."""
        body = page('<img src="a.png"><img src="b.png">')
        old = {ORIGIN + "/": moved("/"), "http://other.org/": body, "http://other.org/a.png": b"a"}
        self.lose(out, old, max_files=1)
        run = Crawl({**old, ORIGIN + "/": moved("/", host="new.org"), "http://new.org/": body}, out)
        assert "Make a new copy in a new folder" in str(run.err) and not list(out.rglob("*.png"))

    def test_a_capture_that_was_not_taken_leaves_the_date(self, out):
        body, late = page('<img src="a.png"><img src="b.png">'), "20221111000000"
        pictures = {f"http://{host}/{name}.png": b"x" for host in ("other.org", "new.org") for name in "ab"}
        site = {**pictures, "http://other.org/": body, "http://new.org/": body, (TS, ORIGIN + "/"): moved("/")}
        self.lose(out, site)
        gone = {(TS, ORIGIN + "/"): (404, b"", {"memento-datetime": "x"}), CDX: f'[["timestamp"],["{late}"]]'.encode()}
        assert Crawl({**site, **gone, (late, ORIGIN + "/"): moved("/", late, "new.org")}, out).err
        assert json.loads((out / STATE_FILE).read_text())["original_timestamp"] == TS
        assert not Crawl(site, out).err and is_complete(out)

    def test_an_interrupted_page_takes_its_date_back(self, out, monkeypatch):
        self.lose(out, SITE)
        late = "20221111000000"
        gone = {(TS, ORIGIN + "/"): (404, b"", {"memento-datetime": "x"}), CDX: f'[["timestamp"],["{late}"]]'.encode()}
        noted = WaybackDownloader._note_saved_date

        def interrupt(self, *args):
            noted(self, *args)
            raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            patch.setattr(WaybackDownloader, "_note_saved_date", interrupt)
            assert isinstance(Crawl({**SITE, **gone}, out).err, KeyboardInterrupt)
        assert late not in (out / STATE_FILE).read_text()
        assert "2022" not in Crawl(SITE, out).out and is_complete(out)

    @pytest.mark.parametrize("port", ["", ":80"])
    def test_a_default_port_is_no_other_host(self, out, port):
        site = {ORIGIN + "/": moved("/", host="other.org" + port), "http://other.org/a.png": b"a"}
        site |= {f"http://other.org{port}/": page('<img src="a.png"><img src="b.png">'), "http://other.org/b.png": b"b"}
        self.lose(out, site)
        assert not Crawl(site, out).err and is_complete(out)

    def test_one_that_comes_back_is_no_failure(self, out):
        self.lose(out, SITE, max_files=1)
        assert Crawl({}, out, max_files=1).err and Crawl({}, out, max_files=1).err
        run = Crawl(SITE, out)
        assert "Files failed: 0" in run.out and not run.err and is_complete(out)


class TestAdviceAfterFresh:
    """--fresh again would download again what this run has saved."""

    @pytest.mark.parametrize(
        "source, words",
        [("flag", "without --fresh"), ("variable", "with --no-fresh"), ("both", "with --no-fresh in place of --fresh")],
    )
    @pytest.mark.parametrize(
        "site, options",
        [
            ({**SITE, B: KeyboardInterrupt()}, {}),
            (SITE, {"max_files": 1}),
            ({**SITE, B: THROTTLED}, {}),
            ({ORIGIN + "/": page("".join(f'<img src="{n}.png">' for n in range(6)))}, {}),
            ({**SITE, B: ARCHIVED_403, CDX: (503, b"", {})}, {}),
        ],
        ids=["interrupted", "limit", "one refused", "stopped", "index"],
    )
    def test_every_ending(self, out, monkeypatch, source, words, site, options):
        site = {**{f"{ORIGIN}/{n}.png": THROTTLED for n in range(6)}, **site}
        Crawl(SITE, out)
        if source != "flag":
            monkeypatch.setenv("FRESH", "1")
        if source != "variable":
            options = {**options, "fresh": True}
        run = Crawl(site, out, **options)
        text = run.out + str(run.err or "")
        assert words in text and "the same command again" not in text
        monkeypatch.delenv("FRESH", raising=False)
        assert ORIGIN + "/" not in Crawl(SITE, out).originals

    def test_fresh_stays_when_nothing_was_saved(self, out):
        """The folder still has the old copy: without --fresh the next run would find that."""
        Crawl(SITE, out)
        run = Crawl({ORIGIN + "/": KeyboardInterrupt()}, out, fresh=True)
        assert "Run the same command again to continue" in run.out


class TestIncompleteFiles:
    @pytest.fixture(autouse=True)
    def cut(self, monkeypatch):
        """a.png ends early, however often it is asked for."""
        real = WaybackDownloader._read_body

        def read_body(self, response):
            response._incomplete_gzip = response.url.endswith("/a.png")
            return real(self, response)

        monkeypatch.setattr(WaybackDownloader, "_read_body", read_body)

    def test_the_title_and_the_repeat_say_so(self, out):
        run = Crawl(SITE, out)
        assert "\nFinished, but 1 file is incomplete\n" in run.out and "Complete:" not in run.out
        again = Crawl(SITE, out)
        assert "is finished, but 1 file is incomplete. " in again.out and "Use --fresh" in again.out
        assert f"\n  {A}\n" in again.out and not again.urls

    def test_failed_ones_too(self, out):
        run = Crawl({**SITE, B: (404, b"", {})}, out)
        assert "\nFinished, but 1 file failed and 1 file is incomplete\n" in run.out

    def test_they_do_not_count_after_the_files_are_gone(self, out):
        assert "incomplete" in Crawl(SITE, out).out
        for file in ("index.html", "a.png", "b.png"):
            (out / file).unlink()
        assert "incomplete" not in Crawl({ORIGIN + "/": page("text")}, out).out

    def test_a_damaged_record_is_not_believed(self, out):
        Crawl(SITE, out)
        state = json.loads((out / STATE_FILE).read_text())
        (out / STATE_FILE).write_text(json.dumps({**state, "incomplete_files": [1]}))
        assert "of no use" in str(Crawl(SITE, out).err)


class TestLiveReplacements:
    PICTURE = "https://images.squarespace-cdn.com/a.jpg"
    JQUERY = {ORIGIN + "/": page('<script src="jquery-1.2.3.js"></script>'), CDN: b"jq"}

    def test_none_while_the_index_is_silent(self, out):
        site = {ORIGIN + "/": page(f'<img src="{self.PICTURE}">'), CDX: (503, b"", {})}
        first = Crawl({**site, (TS, self.PICTURE): ARCHIVED_403, self.PICTURE: b"live"}, out)
        assert self.PICTURE not in first.urls and "Waiting: 1 file. " in first.out
        assert "index of the Wayback Machine did not answer: 1" in first.out and not is_complete(out)
        Crawl({(TS, self.PICTURE): ARCHIVED_403, self.PICTURE: b"live", CDX: b"[]"}, out)
        assert (out / "images.squarespace-cdn.com/a.jpg").read_bytes() == b"live"

    def test_no_jquery_without_external_files(self, out):
        run = Crawl(self.JQUERY, out, external_assets=False)
        assert not [url for url in run.urls if "code.jquery.com" in url] and "1 file failed" in run.out

    def test_another_version_is_always_named(self, out):
        assert "jQuery 1.2.3 is not on code.jquery.com; saved version 3.7.1" in Crawl(self.JQUERY, out, quiet=True).out
        found = {**self.JQUERY, "https://code.jquery.com/jquery-1.2.3.min.js": b"old"}
        assert "3.7.1" not in Crawl(found, out, fresh=True, quiet=True).out


class TestSummaryIsTrue:
    def test_two_names_of_one_file_count_once(self, out):
        """As /pic.png and /PIC.png on a disk that ignores case."""
        run = Crawl({**SITE, A: b"x" * 2048, B: b"x" * 2048}, out)
        (out / "b.png").unlink()
        os.link(out / "a.png", out / "b.png")
        size = (out / "index.html").stat().st_size + 2048
        assert run.downloader._saved_line(3, 0) == f"Saved: 1 page and 1 other file, {size / 1024:.1f} KB"

    def test_an_unknown_date_is_not_claimed(self, out):
        """The progress of an older version has no dates."""
        Crawl(SITE, out, max_files=1)
        state = json.loads((out / STATE_FILE).read_text())
        del state["summary"]
        (out / STATE_FILE).write_text(json.dumps(state))
        later = {(TS, A): moved("/a.png", "20220102000000", "example.com")}
        assert "Captured" not in Crawl({**SITE, **later}, out).out
        run = Crawl(SITE, out)
        assert "is complete. Nothing was downloaded" in run.out and run.downloader.download().timestamp == ""

    def test_the_result_has_the_date_of_the_start_page(self, out):
        assert make(MOVED, out)[0].download().timestamp == "20220101000000"
        assert make({}, out)[0].download().timestamp == "20220101000000"

    def test_no_connection_is_no_refusal(self, out):
        run = Crawl({**SITE, B: requests.ConnectionError("down")}, out)
        assert "Run the same command again to get it\n" in run.out
        assert "\n  No connection to the Wayback Machine: 1\n" in run.out and "Refused" not in run.out

    def test_the_limit_is_named_where_it_was_set(self, out, monkeypatch):
        monkeypatch.setenv("MAX_FILES", "1")
        run = Crawl(SITE, out)
        assert "raise or remove MAX_FILES in the environment or .env" in run.out and "--max-files" not in run.out
        assert "--max-files" in Crawl(SITE, out, max_files=2).out

    def test_a_quiet_repeat_has_the_time(self, out):
        Crawl(SITE, out)
        assert "\nEnded: 20" in Crawl(SITE, out, quiet=True).out and "Ended" not in Crawl(SITE, out).out


class TestErrors:
    def test_no_access_is_not_answered_with_another_date(self, out):
        run = Crawl({ORIGIN + "/": ARCHIVED_403, CDX: (403, b"Blocked Site", {})}, out)
        assert "gives no access to this site. Trying again does not help" in str(run.err)
        assert "another date" not in str(run.err) and "no better one" not in str(run.err)

    def test_a_circle_of_redirects_is_named(self, out):
        assert "its captures redirect in a circle" in str(Crawl({ORIGIN + "/": moved("/", TS, "example.com")}, out).err)

    @pytest.mark.parametrize(
        "first, later, words",
        [
            ({}, {"exclude": ["/x/"]}, "as before: no --exclude. "),
            ({"exclude": ["/x y/", "b"]}, {}, "as before: --exclude='/x y/' --exclude=b. "),
        ],
    )
    def test_options_are_given_back_as_typed(self, out, first, later, words):
        Crawl(SITE, out, max_files=1, **first)
        assert words in str(Crawl(SITE, out, **later).err)

    def test_an_exclusion_of_the_environment_is_named_there(self, out, monkeypatch):
        Crawl(SITE, out, max_files=1)
        monkeypatch.setenv("EXCLUDE", "/x/")
        assert "as before: no EXCLUDE in the environment or .env. " in str(Crawl(SITE, out).err)

    @pytest.mark.parametrize("stop", [KeyboardInterrupt(), SystemExit(143)])
    def test_a_stop_during_the_first_lookup_says_so(self, out, monkeypatch, capsys, stop):
        def lookup(*args, **kwargs):
            raise stop

        monkeypatch.setattr(WaybackDownloader, "_nearest_good_timestamp", lookup)
        with pytest.raises(SystemExit) as end:
            cli.main(["example.com", "--quiet", "-o", str(out)])
        assert end.value.code in (130, 143) and "Stopped before anything was saved\n" in capsys.readouterr().out


def test_one_of_a_thing_is_singular(out):
    run = Crawl({ORIGIN + "/": page('<a href="b">b</a>'), ORIGIN + "/b": page("b")}, out, max_files=1)
    assert "Found 1 new link to download" in run.out
    assert "Resuming: 1 file done" in Crawl({ORIGIN + "/b": page("b")}, out).out


def test_a_row_of_different_failures_has_no_single_cause(out):
    down = [requests.ConnectionError("x"), requests.ConnectionError("x"), THROTTLED, THROTTLED, (503, b"", {})]
    site = {ORIGIN + "/": page("".join(f'<img src="{n}.png">' for n in range(5)))}
    run = Crawl({**site, **{f"{ORIGIN}/{n}.png": answer for n, answer in enumerate(down)}}, out)
    assert "5 requests to the Wayback Machine failed in a row, for different reasons" in str(run.err)


@pytest.mark.parametrize("later, words", [("cut", "cut its answers off 5 times"), ("down", "for different reasons")])
def test_a_font_that_was_cut_off_counts_as_that(out, monkeypatch, later, words):
    real = requests.Response.iter_content

    def read(self, *args, **kwargs):
        if "X-Cut" in self.headers:
            raise requests.exceptions.ChunkedEncodingError("IncompleteRead")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(requests.Response, "iter_content", read)
    cut = (200, b"x", {"X-Cut": "1"})
    pictures = {f"{ORIGIN}/{n}.png": cut if later == "cut" else requests.ConnectionError("x") for n in range(5)}
    html = page("".join(f'<img src="{n}.png">' for n in range(5)), "<style>@font-face{src:url(f.woff)}</style>")
    run = Crawl({ORIGIN + "/": html, ORIGIN + "/f.woff": cut, **pictures}, out)
    assert words in str(run.err)
