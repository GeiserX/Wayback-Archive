"""A Wayback Machine behind the real requests session, for tests of hostile pages.

It answers prepared requests, so a URL is seen exactly as it would go on the
wire: quoted, and with "%2E" turned into ".". Dot segments are left in: a real
server, or a proxy before it, would resolve them.
"""

import io
import json
import re

import requests
from requests.adapters import BaseAdapter

from wayback_archive import cli
from wayback_archive.downloader import WaybackDownloader

TS = "20200101000000"
SITE = "http://victim.example/"
START = f"https://web.archive.org/web/{TS}/{SITE}"
CAPTURE = re.compile(r"https://web\.archive\.org/web/\d+(?:[a-z]+_)?/(.+)")


class FakeArchive(BaseAdapter):
    """Answers captures from {original URL: body}, 404 for the rest."""

    def __init__(self, pages):
        super().__init__()
        self.pages = pages
        self.asked: list[str] = []

    def send(self, request, **kwargs):
        self.asked.append(request.url)
        match = CAPTURE.match(request.url)
        body = self.pages.get(match.group(1)) if match else None
        response = requests.Response()
        response.request, response.url = request, request.url
        response.status_code = 404 if body is None else 200
        response.raw = io.BytesIO(body or b"")
        return response

    def close(self):
        pass


def html(body: str) -> bytes:
    return f"<!DOCTYPE html><html><body>{body}</body></html>".encode()


def run_cli(monkeypatch, pages, out, *flags) -> tuple[int, FakeArchive]:
    """cli.main() against the fake archive: its exit code and what it asked for."""
    archive = FakeArchive(pages)
    monkeypatch.setattr(requests.Session, "get_adapter", lambda self, url: archive)
    try:
        cli.main([START, "-o", str(out), *flags])
        code = 0
    except SystemExit as e:
        code = e.code
    return code, archive


def saved(out) -> list[str]:
    """The files of the copy, without the record the tool itself keeps of a finished run."""
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    record = WaybackDownloader.STATE_FILE
    if record in files:
        assert json.loads((out / record).read_text())["options"]  # written by the tool, not by a page
        files.remove(record)
    return sorted(files)
