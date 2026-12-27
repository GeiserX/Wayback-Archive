import json
import os
import re
from pathlib import Path

from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, page, state
from wayback_archive.downloader import WaybackDownloader


def test_unknown_version(out):
    state(out, version=3)
    r = Crawl({ORIGIN + "/": page("")}, out)
    assert "not a resumable state; starting fresh" in r.out and r.originals == [ORIGIN + "/"]


def test_state_schema(out):
    Crawl({ORIGIN + "/": page('<a href="/b">x</a>'), ORIGIN + "/b": page("")}, out, max_files=1)
    s = json.loads((out / STATE_FILE).read_text())
    assert (
        list(s)
        == "version complete wayback_url options start_url original_timestamp base_url domain visited queue files_downloaded failed_urls corrupted_fonts names path_kinds kind_by_path summary".split()
        and s["visited"] == ["index.html"]
    )


def test_malformed_json(out):
    out.mkdir()
    (out / STATE_FILE).write_text("{")
    r = Crawl({ORIGIN + "/": page("")}, out)
    assert r.err is None and re.search("^Ignoring .*json: .*; starting fresh$", r.out, re.M)


def test_completed_state(out):
    state(out, complete=True)
    assert "starting fresh" in Crawl({ORIGIN + "/": page("")}, out).out


def test_empty_restart_removes_state(out):
    state(out, visited=[], queue=[ORIGIN + "/"], files_downloaded=0)
    r = Crawl({}, out)
    assert isinstance(r.err, RuntimeError) and (not (out / STATE_FILE).exists())


def test_resumed_font_count(out):
    state(out, corrupted_fonts=[ORIGIN + "/f.woff"])
    assert "Corrupted fonts detected and removed: 1\n" in Crawl({ORIGIN + "/b": page("")}, out).out


def test_resumed_failure_count(out):
    state(out, failed_urls=[ORIGIN + "/gone"])
    assert "Files failed: 1\n" in Crawl({ORIGIN + "/b": page("")}, out).out


def test_resumed_stylesheet_kind(out):
    state(
        out,
        queue=[ORIGIN + "/res", ORIGIN + "/next"],
        path_kinds={"res": "stylesheet"},
        kind_by_path={"res.css": "stylesheet", "previous.js": "script"},
    )
    r = Crawl({ORIGIN + "/res": b"a{b:c}"}, out, max_files=2)
    assert json.loads(r[STATE_FILE])["kind_by_path"]["previous.js"] == "script"
    assert r["res.css"] == "a{b:c}" and "cs_/" in r.urls[0]


def test_resumed_timestamp(out):
    state(out, original_timestamp="20100101000000")
    assert Crawl({ORIGIN + "/b": page("")}, out).urls == [f"https://web.archive.org/web/20100101000000if_/{ORIGIN}/b"]


def test_interrupted_url_requeued(out):
    r = Crawl({ORIGIN + "/": page('<a href="/b">x</a>'), ORIGIN + "/b": SystemExit(9)}, out)
    assert isinstance(r.err, SystemExit) and json.loads(r[STATE_FILE])["queue"] == [ORIGIN + "/b"]


def test_interrupt_survives_save_error(out, monkeypatch):

    def no(*a):
        raise OSError("disk full")

    monkeypatch.setattr(WaybackDownloader, "_save_state", no)
    r = Crawl({ORIGIN + "/": KeyboardInterrupt()}, out)
    assert isinstance(r.err, KeyboardInterrupt) and "Could not save the resume state: disk full\n" in r.out


def test_atomic_replace(out, monkeypatch):
    real, names = (os.replace, [])
    monkeypatch.setattr(os, "replace", lambda a, b: (names.append(Path(a).name), real(a, b)))
    Crawl({ORIGIN + "/": page("")}, out)
    assert set(names) == {f".wayback-archive-{os.getpid()}.part"}


def test_already_at_limit(out):
    s = {ORIGIN + "/": page('<a href="/b">x</a>')}
    Crawl(s, out, max_files=1)
    r = Crawl(s, out, max_files=1)
    assert r.urls == [] and r.err is None
