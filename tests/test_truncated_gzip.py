import gzip
import io
import os

import pytest
import requests
from urllib3.response import HTTPResponse

from tests.fake_wayback import ORIGIN, STATE_FILE, make, page


def run(tmp_path, bodies, **options):
    dl, _ = make(
        {ORIGIN + "/": page('<img src="a.png"><a href="/more">more</a>'), ORIGIN + "/more": page("ok")},
        tmp_path,
        **options,
    )
    original = dl.session.get
    seen = []

    def get(url, **kwargs):
        if not url.endswith("/a.png"):
            return original(url, **kwargs)
        body = bodies[min(len(seen), len(bodies) - 1)]
        seen.append(url)
        response = requests.Response()
        response.status_code, response.url = 200, url
        response.headers["Content-Encoding"] = "gzip"
        response.raw = HTTPResponse(
            body=io.BytesIO(body), headers=response.headers, preload_content=False, decode_content=False
        )
        return response

    dl.session.get = get
    dl.download()
    return seen


def test_gzip_cut_in_second_member_recovers(tmp_path):
    full = gzip.compress(b"first") + gzip.compress(b"a" * 150000)
    assert len(run(tmp_path, [full[:-10], full])) == 2
    assert (tmp_path / "a.png").read_bytes() == b"first" + b"a" * 150000


def test_persistently_cut_gzip_is_identified_in_summary(tmp_path, capsys):
    raw = gzip.compress(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ")[:20]
    assert len(run(tmp_path, [raw], max_files=2)) == 3
    assert (tmp_path / "a.png").read_bytes() == b"ABCDEFGHI"
    assert (tmp_path / STATE_FILE).is_file()
    for _ in range(2):
        summary = capsys.readouterr().out.split("\nComplete: ")[-1]
        assert "Incomplete files: 1" in summary and ORIGIN + "/a.png" in summary
        if (tmp_path / STATE_FILE).is_file():
            assert not run(tmp_path, [raw])


@pytest.mark.parametrize("tail", [b"\r\n", b"<!-- served by cache -->", b"\0\0\r\n", b"\0\0", b"\x1f", b"\x1fx"])
def test_bytes_after_a_complete_file_are_ignored(tmp_path, tail, capsys):
    assert len(run(tmp_path, [gzip.compress(b"PNG") + tail])) == 1
    assert (tmp_path / "a.png").read_bytes() == b"PNG"
    assert "Incomplete" not in capsys.readouterr().out


def test_a_member_that_starts_between_two_chunks(tmp_path):
    first = gzip.compress(os.urandom(65000), compresslevel=0)
    first += b"\0" * (65535 - len(first))
    run(tmp_path, [first + gzip.compress(b"END")])
    assert (tmp_path / "a.png").read_bytes().endswith(b"END")
