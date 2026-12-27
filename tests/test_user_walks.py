"""What people met when they saved real sites: pictures behind a script, empty captures, unclear reasons."""

import os
import re

import pytest
import requests
from bs4 import BeautifulSoup

from tests.fake_wayback import CDN, ORIGIN, ROOT, STATE_FILE, THROTTLED, TS, URL, Crawl, invoke, make, page, state
from wayback_archive import cli
from wayback_archive.downloader import WaybackDownloader

CDX = WaybackDownloader.CDX_URL
A, B = ORIGIN + "/a.png", ORIGIN + "/b.png"
CDN_PICTURE = "https://images.squarespace-cdn.com/a.png"
OTHER = "https://cdn.example.net/a.png"
GONE = (404, b"gone", {"memento-datetime": "x"})
EXCLUDED = b'<div class="error-text">This URL has been excluded from the Wayback Machine.</div>'


def tag(run):
    return re.search(r"<img[^>]*>", run["index.html"])[0]


class TestPicturesThatAScriptShows:
    @pytest.mark.parametrize("name", ["data-src", "data-lazy-src", "data-original"])
    @pytest.mark.parametrize("url, link", [(A, "a.png"), (CDN_PICTURE, None), (OTHER, None)])
    @pytest.mark.parametrize("src", ["", ' src=""', ' src="data:image/gif;base64,R0lGOD"'])
    def test_a_saved_one_gets_a_src(self, out, name, url, link, src):
        run = Crawl({ORIGIN + "/": page(f'<img{src} {name}="{url}" crossorigin="anonymous">'), url: b"\x89PNG"}, out)
        link = link or url.removeprefix("https://")
        assert (out / link).is_file()
        assert f' src="{link}"' in tag(run) and f'{name}="{link}"' in tag(run) and "crossorigin" not in tag(run)

    @pytest.mark.parametrize("url", [A, CDN_PICTURE, OTHER])
    def test_one_that_is_not_saved_stays_as_it_is(self, out, url):
        run = Crawl({ORIGIN + "/": page(f'<img src="data:x" data-src="{url}"><img data-src="{url}">')}, out)
        first, second = re.findall(r"<img[^>]*>", run["index.html"])
        assert ' src="data:x"' in first and " src=" not in second

    def test_one_that_a_later_run_saves(self, out):
        site = {ORIGIN + "/": page('<img data-src="a.png">'), A: b"a"}
        assert " src=" not in tag(Crawl(site, out, max_files=1))
        assert ' src="a.png"' in tag(Crawl(site, out))

    def test_a_picture_without_a_type_gets_its_final_name(self, out):
        run = Crawl({ORIGIN + "/": page('<img data-src="/logo">'), ORIGIN + "/logo": b"\x89PNG\r\n\x1a\n"}, out)
        assert ' src="logo.png"' in tag(run) and 'data-src="logo.png"' in tag(run)

    @pytest.mark.parametrize("own", ['src="b.png"', 'srcset="b.png 2x"'])
    def test_a_picture_of_its_own_stays(self, out, own):
        run = Crawl({ORIGIN + "/": page(f'<img {own} data-src="a.png">'), A: b"a", B: b"b"}, out)
        assert ' src="a.png"' not in tag(run)


class TestEmptyStartPage:
    EMPTY = b'<!DOCTYPE html><html><head><meta charset="utf-8"><title>t</title></head><body> <p></p></body></html>'

    @pytest.mark.parametrize("body", [EMPTY, b"<html></html>", b"\n"])
    def test_it_is_not_called_complete(self, out, body):
        for run in Crawl({ORIGIN + "/": body}, out), Crawl({}, out):
            assert (
                "but the start page is empty" in run.out and "Complete" not in run.out and "is complete" not in run.out
            )
            assert "another --timestamp in a new folder" in run.out and not run.err
            assert f"https://web.archive.org/web/*/{ORIGIN}/" in run.out

    @pytest.mark.parametrize(
        "body, head",
        [
            ("word", ""),
            ('<img src="a.png">', ""),
            ('<iframe src="b.html"></iframe>', ""),
            ("<script>go()</script>", ""),
            ("<video></video>", ""),
            ('<p style="background:url(a.png)"></p>', ""),
            ("<p></p>", '<link rel="stylesheet" href="s.css">'),
            ("", '<meta http-equiv="Refresh" content="0; url=/b">'),
            ("<noscript>Turn scripts on</noscript>", ""),
        ],
    )
    def test_a_page_with_anything_is_not_empty(self, out, body, head):
        assert "is empty" not in Crawl({ORIGIN + "/": page(body, head)}, out).out

    def test_a_frameset_is_not_empty(self, out):
        assert (
            "is empty" not in Crawl({ORIGIN + "/": b'<html><frameset><frame src="a.html"></frameset></html>'}, out).out
        )

    def test_another_empty_page_does_not_count(self, out):
        site = {ORIGIN + "/": page('<a href="b">b</a>'), ORIGIN + "/b": self.EMPTY}
        assert "\nComplete: " in Crawl(site, out).out

    def test_a_resumed_run_still_says_so(self, out):
        icon = '<link rel="icon" href="a.png">'
        site = {ORIGIN + "/": page("", icon), A: b"a"}
        Crawl(site, out, max_files=1)
        assert "Finished, but the start page is empty" in Crawl(site, out).out


class TestOnlineOnly:
    def line(self, out, body):
        found = re.search("Online only: .*", Crawl({ORIGIN + "/": page(body)}, out).out)
        return found and found[0].partition(". Parts")[0]

    def test_it_names_three_hosts(self, out):
        body = "".join(f'<script src="https://{host}.test/x.js"></script>' for host in "dbcae")
        assert self.line(out, body) == "Online only: scripts of a.test, b.test, c.test and 2 other sites"

    def test_frames_count(self, out):
        frame = '<iframe src="https://www.youtube.com/embed/1"></iframe>'
        assert self.line(out, frame) == "Online only: frames of www.youtube.com"

    def test_both_kinds_stay_known_over_a_resume(self, out):
        body = '<iframe src="https://f.test/"></iframe><script src="https://s.test/x.js"></script><img src="a.png">'
        site = {ORIGIN + "/": page(body), A: b"a"}
        Crawl(site, out, max_files=1)
        assert "\nOnline only: scripts and frames of f.test, s.test. " in Crawl(site, out).out

    def test_nothing_to_say(self, out):
        assert self.line(out, "text") is None


class TestReasons:
    ROWS = b'[["timestamp"],["20200511000000"]]'

    def test_a_replacement_is_a_plain_note(self, out):
        site = {ORIGIN + "/": page('<img src="a.png">'), (TS, A): GONE, A: b"a", CDX: self.ROWS}
        log = Crawl(site, out).out
        assert "Not usable at this date (archived HTTP 404); using the capture of 11 May 2020" in log and "⚠" not in log
        quiet = Crawl(site, out, fresh=True, quiet=True).out.partition("=====")[0]
        assert quiet.splitlines() == [f"The files that are in {out} already stay until this run replaces them", ""]

    def test_no_other_date_is_advised_when_all_were_looked_at(self, out):
        error = str(Crawl({ORIGIN + "/": GONE, CDX: b"[]"}, out).err)
        assert "no good capture of it from any date. Try another page of the site" in error
        assert "another date" not in error
        error = str(Crawl({ORIGIN + "/": GONE, CDX: self.ROWS}, out).err)
        assert "nearest other capture is not usable either. Try another page, or another date" in error

    def test_a_site_address_with_errors_only_gets_fitting_advice(self, out, monkeypatch, capsys):
        dl = make({CDX: b"[]"}, out)[0]
        dl._lookup_start, dl.config.quiet = True, True
        with pytest.raises(RuntimeError, match="they are error pages or redirects: try another page of the site"):
            dl.download()
        assert "No good capture found" not in capsys.readouterr().out

    def test_an_answer_that_was_cut_off(self, out, monkeypatch):
        def cut(self, response):
            raise requests.exceptions.ChunkedEncodingError("IncompleteRead")

        monkeypatch.setattr(WaybackDownloader, "_read_body", cut)
        error = str(Crawl({ORIGIN + "/": page("x")}, out).err)
        assert "was cut off. Run the same command again" in error and "network" not in error

    def test_cut_off_files_are_no_lost_connection(self, out, monkeypatch):
        real = WaybackDownloader._read_body

        def cut(self, response):
            if response.url.endswith(".png"):
                raise requests.exceptions.ChunkedEncodingError("IncompleteRead")
            return real(self, response)

        monkeypatch.setattr(WaybackDownloader, "_read_body", cut)
        run = Crawl({ORIGIN + "/": page('<img src="a.png">'), A: b"a"}, out)
        assert "\n  Answers that were cut off: 1\n" in run.out and "No connection" not in run.out
        images = "".join(f'<img src="{n}.png">' for n in range(6))
        site = {ORIGIN + "/": page(images), **{f"{ORIGIN}/{n}.png": b"a" for n in range(6)}}
        assert "cut its answers off 5 times in a row. Run" in str(Crawl(site, out, fresh=True).err)

    def test_an_excluded_site(self, out):
        words = "gives no access to this site. Trying again does not help"
        assert words in str(Crawl({ORIGIN + "/": (403, EXCLUDED, {})}, out).err)
        header = {"x-archive-wayback-runtime-error": "AdministrativeAccessControlException: Blocked Site Error"}
        assert words in str(Crawl({ORIGIN + "/": GONE, CDX: (403, b"", header)}, out).err)

    def test_a_page_about_the_exclusion_is_a_page(self, out):
        assert not Crawl({ORIGIN + "/": EXCLUDED + b"<p>news</p>"}, out).err


class TestAddresses:
    def test_no_prefix_stays_before_any_scheme(self, out):
        prefix = f"https://web.archive.org/web/{TS}"
        body = f'<a href="{prefix}/te:+34984390616">t</a><a href="/web/{TS}/ftp://f.test/a?b&amp;c">f</a>'
        run = Crawl(
            {ORIGIN + "/": page(body)},
            out,
            remove_external_links_keep_anchors=False,
            remove_clickable_contacts=False,
        )
        assert 'href="te:+34984390616"' in run["index.html"] and 'href="ftp://f.test/a?b&amp;c"' in run["index.html"]
        assert "web.archive.org" not in run["index.html"] and len(run.urls) == 1

    def test_a_host_with_a_port_is_no_scheme(self, out):
        extract = make({}, out)[0]._extract_original_url_from_path
        assert extract(f"/web/{TS}/example.com:80/a") is None and extract(f"/web/{TS}/http:/example.com/") is None
        assert extract(f"/web/{TS}/mailto:a@b.test?subject=x") == "mailto:a@b.test"

    def test_statcounter_is_a_tracker(self, out):
        body = (
            '<script src="http://www.statcounter.com/counter/counter.js"></script>'
            '<img src="http://c8.statcounter.com/counter.php?sc_project=9">'
            '<script>document.write("<scr"+"ipt src=\'" + h + "statcounter.com/counter/counter.js\'></"+"script>")</script>'
        )
        run = Crawl({ORIGIN + "/": page(body)}, out)
        assert "statcounter" not in run["index.html"] and len(run.urls) == 1

    def test_found_links_are_those_of_the_queue(self, out):
        body = '<a href="/">self</a><a href="b">b</a><a href="b#x">b</a><img src="a.png"><img src="a.png?v=2">'
        run = Crawl({ORIGIN + "/": page(body), A: b"a", ORIGIN + "/b": page('<a href="/">home</a>')}, out)
        assert re.findall("Found .*", run.out) == ["Found 2 new links to download"]


class TestFolders:
    def test_an_unfinished_copy_of_an_older_version_is_left_alone(self, out):
        state(out, version=1)
        (out / "index.html").write_text("old")
        before = (out / STATE_FILE).read_bytes()
        run = Crawl({ORIGIN + "/": page("new")}, out)
        assert type(run.err).__name__ == "SettingsError" and not run.urls
        assert "made by an older version; this one stores files under other names" in str(run.err)
        assert "Choose a new folder with -o. The old copy stays as it is" in str(run.err)
        assert (out / "index.html").read_text() == "old" and (out / STATE_FILE).read_bytes() == before

    def test_progress_without_a_file_does_not_block_another_address(self, out):
        assert Crawl({ORIGIN + "/": THROTTLED}, out).err and (out / STATE_FILE).is_file()
        dl = make({"http://right.test/": page("x")}, out, url="http://right.test/")[0]
        assert dl.download().downloaded == 1
        with pytest.raises(RuntimeError, match="holds a complete copy of .*right.test"):
            make({}, out)[0].download()

    def test_the_path_below_the_mounted_folder(self, out, monkeypatch):
        monkeypatch.setenv("WAYBACK_ARCHIVE_CONTAINER", "1")
        assert WaybackDownloader.CONTAINER_FOLDER == "/output" and "VOLUME /output" in (ROOT / "Dockerfile").read_text()
        monkeypatch.setattr(WaybackDownloader, "CONTAINER_FOLDER", str(out))
        run = Crawl({ORIGIN + "/": page("x")}, out / "python")
        assert f"\nOpen: {os.path.join('python', 'index.html')} in the folder that you mounted" in run.out


class TestCommand:
    @pytest.fixture(autouse=True)
    def folder(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

    @pytest.mark.parametrize(
        "text, line",
        [("MAX_FILES: 2\n", 1), ("# note\nQUIET=1\n\n\n  s3cret word\nMAX_FILES=2\n", 5), ('EXCLUDE="a\nb\n', 1)],
    )
    def test_a_line_that_cannot_be_read(self, tmp_path, capsys, text, line):
        (tmp_path / ".env").write_text(text)
        code, config, err = invoke([URL], capsys)
        assert code == 2 and config is None and "MAX_FILES" not in os.environ
        assert f"line {line} of ./.env cannot be read. Write each setting as NAME=value" in err
        assert "s3cret" not in err and "could not parse" not in err

    def test_a_file_without_permission(self, tmp_path, capsys, monkeypatch):
        (tmp_path / ".env").write_text("QUIET=1\n")

        def refuse(*args, **kwargs):
            raise PermissionError(13, "Permission denied", ".env")

        monkeypatch.setattr(cli, "open", refuse, raising=False)
        err = invoke([URL], capsys)[2]
        assert "allow reading of the file" in err and "UTF-8" not in err

    def test_swapped_letters(self, tmp_path, capsys):
        (tmp_path / ".env").write_text("QUITE=true\nDATABASE_URL=x\n")
        err = invoke([URL], capsys)[2]
        assert "Did you mean QUIET?" in err and "DATABASE_URL" not in err

    @pytest.mark.parametrize("flags, times", [(["--quiet"], 1), ([], 0)])
    def test_the_log_of_a_failed_run_has_one_time(self, tmp_path, capsys, monkeypatch, flags, times):
        images = "".join(f'<img src="{n}.png">' for n in range(6))
        stopped = {ORIGIN + "/": page(images), **{f"{ORIGIN}/{n}.png": THROTTLED for n in range(6)}}
        for number, site in enumerate(({}, stopped)):
            folder = tmp_path / str(number)
            monkeypatch.setattr(cli, "WaybackDownloader", lambda c, s=site, f=folder: make(s, f, quiet=c.quiet)[0])
            with pytest.raises(SystemExit) as end:
                cli.main([URL, "-o", str(folder), *flags])
            text = "".join(capsys.readouterr())
            assert end.value.code == 1 and len(re.findall("^Ended: 20", text, re.M)) == times

    def test_the_python_example_of_the_help_can_be_pasted(self):
        text = cli.build_parser().format_help()
        lines = text[text.index("import wayback_archive") - 1 :].splitlines()[1:3]
        compile("\n".join(lines), "help", "exec")

    def test_every_exclude_example_works_in_the_windows_prompt(self):
        for file in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
            assert "--exclude '" not in file.read_text(encoding="utf-8"), file.name


def test_the_cdn_list_needs_no_lookup(out):
    """A file on a host that is asked live costs no question to the index."""
    dl, seen = make({(TS, CDN): GONE, CDN: b"jq"}, out)
    assert dl.download_file(CDN) == b"jq" and CDX not in [url for url, _ in seen]


def test_a_background_in_capitals_is_content(tmp_path):
    site = {ORIGIN + "/": page('<div style="background:URL(red.png)"></div>'), ORIGIN + "/red.png": b"x"}
    assert "Empty:" not in Crawl(site, tmp_path).out


def test_a_minified_lazy_picture_that_is_missing_keeps_its_attributes(tmp_path):
    site = {ORIGIN + "/": page('<img data-src="absent.png" src="" title="cat">')}
    image = BeautifulSoup(Crawl(site, tmp_path, optimize_html=True)["index.html"], "html.parser").img
    assert image["title"] == "cat" and image["src"] == ""


def test_a_minified_lazy_picture_that_comes_later_is_linked(tmp_path):
    site = {ORIGIN + "/": page('<img data-src="late.png" src="" title="cat">'), ORIGIN + "/late.png": b"x"}
    Crawl(site, tmp_path, optimize_html=True, max_files=1)
    image = BeautifulSoup(Crawl(site, tmp_path, optimize_html=True)["index.html"], "html.parser").img
    assert image["title"] == "cat" and image["src"] == "late.png"


def test_only_real_hosts_are_named_as_needed_online(tmp_path):
    frames = '<iframe src="https://me:secret@video.example.net/a"></iframe><iframe src="https:///b"></iframe>'
    out = Crawl({ORIGIN + "/": page(frames)}, tmp_path).out
    assert "Online only: frames of video.example.net. " in out
