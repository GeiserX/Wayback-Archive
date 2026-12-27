"""Shared fake Wayback for the contract probes: no network, writes only where told."""

import contextlib
import io
import json
import re
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

import wayback_archive
from wayback_archive import cli
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader

TS = "20200101000000"


def make(site, out, url="http://example.com/", ts=TS, **options):
    """Serve original URLs from a mapping. A (timestamp, URL) key overrides a single capture."""
    config = Config(wayback_url=f"https://web.archive.org/web/{ts}/{url}", output_dir=str(out), **options)
    downloader = WaybackDownloader(config)
    seen = []

    def get(url, **kwargs):
        seen.append((url, {key: value for key, value in kwargs.items() if key != "stream"}))
        match = re.match(r"https://web\.archive\.org/web/(\d+)(?:[a-z]+_)?/(.*)", url)
        original = match[2] if match else url
        entry = site.get(original, (404, b"nf", {}))
        if match:
            entry = site.get((match[1], original), entry)
        if isinstance(entry, BaseException):
            raise entry
        if isinstance(entry, (bytes, str)):
            entry = (200, entry, {})
        status, body, headers = entry
        response = requests.Response()
        response.status_code = status
        response.url = url
        response.raw = io.BytesIO(body.encode() if isinstance(body, str) else body)
        response.headers.update(headers)
        return response

    downloader.session.get = get
    return downloader, seen


ORIGIN = "http://example.com"
REPLAY = f"/web/{TS}"
URL = f"https://web.archive.org{REPLAY}/{ORIGIN}/"
ROOT = Path(wayback_archive.__file__).resolve().parent.parent


def page(body, head=""):
    return f"<!DOCTYPE html><html><head>{head}</head><body>{body}</body></html>".encode()


class Crawl:
    def __init__(self, site, directory, **options):
        self.downloader, self.raw = make(site, directory, **options)
        self.err = None
        with contextlib.redirect_stdout(io.StringIO()) as log:
            try:
                self.downloader.download()
            except (RuntimeError, KeyboardInterrupt, SystemExit) as exc:
                self.err = exc
        self.out = log.getvalue()
        self.directory = directory
        # A mark stands for a link until the file is written. None may reach the copy.
        mark = self.downloader._MARK.encode()
        assert not [file for file in Path(directory).rglob("*") if file.is_file() and mark in file.read_bytes()]
        self.urls = [u for u, _ in self.raw]
        self.originals = [re.sub(r"^https://web\.archive\.org/web/\d+([a-z]+_)?/", "", u) for u in self.urls]

    def __getitem__(self, n):
        return (self.directory / n).read_text(encoding="utf-8")


def saved_html(out, body, head="", site=None, **k):
    """The saved page. A test may call this again with another page: fresh, or the finished copy would stay."""
    k = {"fresh": True, **k}
    return Crawl({ORIGIN + "/": page(body, head), **(site or {})}, out, **k)["index.html"]


def invoke(argv, capsys=None):
    seen = {}

    class Recorder:
        def __init__(self, c):
            seen["c"] = c

        def download(self):
            pass

    with patch.object(cli, "WaybackDownloader", Recorder):
        try:
            cli.main(argv)
            code = 0
        except SystemExit as e:
            code = e.code
    return code, seen.get("c"), capsys.readouterr().err if capsys else ""


def local_path(out, path, kind=None):
    return make({}, out)[0]._get_local_path(path if "://" in path else ORIGIN + path, kind).relative_to(out).as_posix()


def cpu_seconds(work):
    """The time that the work itself takes: coverage counts lines, which can cost more, and other programs do not count."""
    tracer = sys.gettrace()
    sys.settrace(None)
    try:
        start = time.process_time()
        work()
        return time.process_time() - start
    finally:
        sys.settrace(tracer)


THROTTLED = (429, b"", {})


def symlink(link, target):
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this account may not create symlinks")


def is_complete(out):
    """True when the folder holds a finished copy and no progress to go on from."""
    return json.loads((out / STATE_FILE).read_text())["complete"]


def state(out, **over):
    out.mkdir(parents=True, exist_ok=True)
    s = {
        "version": 2,
        "complete": False,
        "wayback_url": URL,
        "start_url": ORIGIN + "/",
        "original_timestamp": TS,
        "base_url": ORIGIN + "/",
        "domain": "example.com",
        "visited": ["index.html"],
        "queue": [ORIGIN + "/b"],
        "files_downloaded": 1,
        "failed_urls": [],
        "corrupted_fonts": [],
        "path_kinds": {},
        "kind_by_path": {},
    }
    (out / STATE_FILE).write_text(json.dumps({**s, **over}))


STATE_FILE = ".wayback-archive-state.json"

FONT_CSS = "https://fonts.googleapis.com/css?family=R"
FONT_FILE = "https://fonts.gstatic.com/s/r.woff2"
CDN = "https://code.jquery.com/jquery-3.7.1.min.js"
EOT = '@font-face{src:url("/f.eot"),url("/f.woff") format("woff")}'


def progress_crawl(out):
    return Crawl(
        {
            ORIGIN + "/": page(
                '<script src="jquery.min.js"></script><script src="a.js"></script><img src="h.png"><a href="gone">g</a><a href="m.html">m</a><img src="big.bin">',
                f'<link rel="stylesheet" href="{FONT_CSS}"><link rel="stylesheet" href="s.css">',
            ),
            FONT_CSS: f"@font-face{{src:url({FONT_FILE})}}".encode(),
            FONT_FILE: b"wOF2",
            CDN: b"jq",
            ORIGIN + "/a.js": b'fetch("/x.json")',
            ORIGIN + "/x.json": b"{}",
            ORIGIN + "/h.png": b"<html>no",
            ORIGIN + "/m.html": b"<html>" + b"a" * 1100000,
            ORIGIN + "/s.css": b'@font-face{src:url("/f.woff")}',
            ORIGIN + "/f.woff": b"<html>bad",
            ORIGIN + "/big.bin": (200, b"x", {"Content-Length": str(513 * 1024 * 1024)}),
        },
        out,
        max_files=40,
    )


BANNER = "\n" + "=" * 70 + "\n"
INDENT = "         "
