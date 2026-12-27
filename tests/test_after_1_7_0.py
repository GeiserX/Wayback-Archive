"""Short dates, a kill between the links and the progress, and a failed list that could not be written."""

import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, TS, Crawl, make, page, symlink
from tests.test_external_assets import OTHERS, OWN, B, check, snapshot
from tests.test_output_folder import no_root, unix
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader
from wayback_archive.summary import _day

FAILURES = ".wayback-archive-failed.txt"
SITE = {**OWN, **OTHERS}


class TestShortDates:
    @pytest.mark.parametrize(
        "stamp, end",
        [
            ("2015", "20151231235959"),
            ("201506", "20150630235959"),
            ("201502", "20150228235959"),
            ("201602", "20160229235959"),
            ("20150810", "20150810235959"),
            ("2015081012", "20150810125959"),
            ("201508101234", "20150810123459"),
            ("20150810123456", "20150810123456"),
            ("1996", "19961231235959"),
        ],
    )
    def test_the_archive_reads_one_as_the_end_of_its_period(self, out, stamp, end):
        dl = make({}, out, ts=stamp)[0]
        assert dl.original_datetime == datetime.strptime(end, "%Y%m%d%H%M%S")

    @pytest.mark.parametrize("stamp", ["2", "20151", "2015089", "201513", "20150230", "99999999999999"])
    def test_what_is_no_date_means_now(self, out, stamp):
        dl = make({}, out, ts=stamp)[0]
        assert abs((dl.original_datetime - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()) < 60

    def test_a_date_that_is_too_long_can_be_repeated(self, out):
        site = {ORIGIN + "/": page("x")}
        Crawl(site, out, ts=TS + "9")
        run = Crawl(site, out, ts=TS + "9")
        assert not run.err and not run.urls and "is complete" in run.out

    def test_only_the_known_part_is_shown(self):
        days = [_day(stamp) for stamp in ("2015", "201508", "20150810", "2015081012", "20150810123456", "201513", "")]
        assert days == ["2015", "August 2015", *["10 August 2015"] * 3, "", ""]

    @pytest.mark.parametrize(
        "address, options, line",
        [
            ("2015", {}, "31 December 2015"),
            ("2016", {}, "31 December 2015, the nearest to 2016"),
            ("201601", {}, "31 December 2015, the nearest to January 2016"),
            (None, {"timestamp": "2015"}, "31 December 2015"),
            (None, {"timestamp": "2016"}, "31 December 2015, the nearest to 1 January 2016"),
            (None, {"timestamp": "201602"}, "31 December 2015, the nearest to 1 February 2016"),
        ],
    )
    def test_the_summary_names_what_was_asked_for(self, out, address, options, line):
        url = f"https://web.archive.org/web/{address}/{ORIGIN}/" if address else ORIGIN + "/"
        dl = WaybackDownloader(Config(wayback_url=url, output_dir=str(out), **options))
        dl._note_saved_date("20151231231500", True)
        assert dl._captured() == line


def killed_before_the_progress(out, **options):
    """A run that dies after it linked its pages, with its progress as it was before that."""
    with patch.object(WaybackDownloader, "_link_external_files"):
        Crawl(SITE, out, **options)
    before = (out / STATE_FILE).read_bytes()
    dl = make(SITE, out)[0]
    dl._resume(json.loads(before))
    pages = {path: path.read_bytes() for path in out.rglob("*") if path.suffix in (".html", ".css")}
    dl._link_external_files()
    assert (out / STATE_FILE).read_bytes() == before
    return [path for path, data in pages.items() if path.read_bytes() != data]


class TestKilledAfterLinking:
    @pytest.mark.parametrize("limit", range(4, 22))
    def test_the_next_run_links_the_rest(self, out, limit):
        killed_before_the_progress(out / "a", max_files=limit)
        Crawl(SITE, out / "a")
        Crawl(SITE, out / "one")
        check(out / "a", complete=True)
        assert snapshot(out / "a") == snapshot(out / "one")

    def test_a_page_that_was_edited_since_stays(self, out):
        page_file = out / "index.html"
        assert page_file in killed_before_the_progress(out, max_files=15)
        edited = page_file.read_bytes().replace(b"</body>", b"mine</body>")
        assert b"mine" in edited and B.encode() in edited
        page_file.write_bytes(edited)
        Crawl(SITE, out)
        assert page_file.read_bytes() == edited

    def test_an_edited_address_stays(self, out):
        page_file = out / "index.html"
        killed_before_the_progress(out, max_files=15)
        edited = page_file.read_bytes().replace(b"/bg2.png", b"/xy2.png")
        assert edited != page_file.read_bytes()
        page_file.write_bytes(edited)
        Crawl(SITE, out)
        assert page_file.read_bytes() == edited

    def test_the_progress_of_1_7_0_is_read(self, out):
        """It has no address as written."""
        with patch.object(WaybackDownloader, "_link_external_files"):
            Crawl(SITE, out / "a", max_files=15)
        state = json.loads((out / "a" / STATE_FILE).read_text())
        assert any(len(ref) == 3 for ref in state["external_refs"])
        old = {tuple(ref[:2]): None for ref in state["external_refs"]}
        numbers = [list(old).index(tuple(ref[:2])) for ref in state["external_refs"]]
        state["external_refs"] = list(old)
        for _, places in state["external_links"].values():
            places[2::3] = [numbers[n] for n in places[2::3]]
        (out / "a" / STATE_FILE).write_text(json.dumps(state))
        assert not Crawl(SITE, out / "a").err
        Crawl(SITE, out / "one")
        assert snapshot(out / "a") == snapshot(out / "one")


class TestFailedList:
    URLS = [f"{ORIGIN}/{n}.png" for n in range(51)]
    MANY = {ORIGIN + "/": page("".join(f'<img src="{url}">' for url in URLS))}

    def test_a_repeat_writes_the_one_that_could_not_be_written(self, out):
        real = WaybackDownloader._write_file

        def full(self, path, *args):
            if path.name == FAILURES:
                raise OSError("no room")
            real(self, path, *args)

        with patch.object(WaybackDownloader, "_write_file", full):
            assert "Could not write the failed URL list: no room" in Crawl(self.MANY, out).out
        run = Crawl(self.MANY, out)
        assert not run.err and not run.urls and f"All failed URLs: {out / FAILURES}" in run.out
        assert run[FAILURES].splitlines() == self.URLS

    def test_an_old_list_is_replaced_and_a_good_one_stays(self, out):
        Crawl(self.MANY, out)
        assert "All failed URLs" not in Crawl(self.MANY, out).out
        (out / FAILURES).write_text("old\n")
        assert Crawl(self.MANY, out)[FAILURES].splitlines() == self.URLS

    def test_a_repeat_removes_an_old_list(self, out):
        site = {ORIGIN + "/": page('<img src="/gone.png">')}
        Crawl(site, out)
        (out / FAILURES).write_text("old\n")
        Crawl(site, out)
        assert not (out / FAILURES).exists()

    @no_root
    @unix
    def test_a_list_that_cannot_be_read_is_replaced(self, out):
        Crawl(self.MANY, out)
        (out / FAILURES).write_text("old\n")
        (out / FAILURES).chmod(0)
        assert Crawl(self.MANY, out)[FAILURES].splitlines() == self.URLS

    def test_few_failures_need_none(self, out):
        site = {ORIGIN + "/": page('<img src="/gone.png">')}
        Crawl(site, out)
        assert "failed URL" not in Crawl(site, out).out and not (out / FAILURES).exists()

    def test_the_repeat_does_not_follow_a_link_out_of_the_folder(self, out):
        Crawl(self.MANY, out)
        (out / FAILURES).unlink()
        other = out.parent / "other"
        other.write_text("keep")
        symlink(out / FAILURES, other)
        run = Crawl(self.MANY, out)
        assert not run.err and "Could not write" in run.out and other.read_text() == "keep"


def index(*stamps):
    return json.dumps([["timestamp"], *([stamp] for stamp in stamps)])


ERROR = (404, b"error", {"Memento-Datetime": "Wed, 01 Jan 2020 00:00:00 GMT"})


class TestReplacedCaptures:
    @pytest.mark.parametrize("asked, near", [("20200101", "20200101000000"), (None, "20191231000000")])
    def test_the_search_starts_at_the_date_that_was_given(self, out, asked, near):
        """Without a date, at the newest capture."""
        start = ORIGIN + "/"
        site = {("20191231000000", start): ERROR, ("20200103000000", start): page("good")}
        dl = WaybackDownloader(Config(wayback_url=start, output_dir=str(out), timestamp=asked))
        fake, asked_index = make(site, out)[0].session.get, []

        def get(url, **kwargs):
            if url == dl.CDX_URL:
                asked_index.append(kwargs["params"].get("closest"))
                site[url] = (
                    index("20191231000000", "20200103000000") if len(asked_index) > 1 else index("20191231000000")
                )
            return fake(url, **kwargs)

        dl.session.get = get
        dl.download()
        assert asked_index[1:] == [near] and "good" in (out / "index.html").read_text()

    def test_a_replacement_that_redirects_gives_the_date(self, out):
        """The files of the start page come from there."""
        start, old = ORIGIN + "/", "20180101000000"
        site = {
            start: ERROR,
            WaybackDownloader.CDX_URL: index("20190101000000"),
            ("20190101000000", start): (302, b"", {"Location": f"https://web.archive.org/web/{old}if_/{start}"}),
            (old, start): page('<img src="/a.png">'),
            (old, ORIGIN + "/a.png"): b"right",
            ORIGIN + "/a.png": b"wrong",
        }
        run = Crawl(site, out)
        assert run["a.png"] == "right" and "using the capture of 1 January 2018" in run.out

    @pytest.mark.parametrize(
        "status, header, value, part",
        [
            (206, "Content-Range", "bytes 0-9/1000", True),
            (206, "x-archive-orig-content-range", "bytes 990-999/1000", True),
            (206, "Content-Range", "bytes 0-9/10", False),
            (206, "Content-Range", "bytes 0-9/*", False),
            (206, "Content-Type", "video/mp4", False),
            (200, "Content-Range", "bytes 0-9/1000", False),
        ],
    )
    def test_a_piece_of_a_file_is_incomplete(self, out, status, header, value, part):
        site = {
            ORIGIN + "/": page('<video src="/a.mp4"></video>'),
            ORIGIN + "/a.mp4": (status, b"x" * 10, {header: value}),
        }
        for run in (Crawl(site, out), Crawl(site, out)):
            assert not run.err and ("1 file is incomplete" in run.out) == part
        assert run["a.mp4"] == "x" * 10


def test_a_run_shows_the_year_of_a_short_date(out):
    site = {ORIGIN + "/": page("x")}
    assert "\nCapture date: 2020\n" in Crawl(site, out, ts=TS[:4]).out
