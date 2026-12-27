"""Work done once instead of once per link, font or key. These count calls: no test here looks at a clock."""

import io
import os
import tracemalloc
from pathlib import Path

import pytest
import requests

from tests.fake_wayback import ORIGIN, make, symlink
from wayback_archive.downloader import UnsafeOutputPathError

PAGE = ORIGIN + "/a/b/"


@pytest.fixture
def dl(tmp_path):
    return make({}, tmp_path / "copy")[0]


def _links(count: int) -> str:
    return "<html><body>" + "".join(f'<a href="/p{n}.html">x</a>' for n in range(count)) + "</body></html>"


def test_the_folder_of_a_page_is_looked_up_once(dl, monkeypatch):
    dl._process_html(_links(1), ORIGIN + "/")
    looked_up = []
    real = dl._get_local_path
    monkeypatch.setattr(dl, "_get_local_path", lambda *args: (looked_up.append(args[0]), real(*args))[1])
    dl._process_html(_links(50), PAGE)
    assert looked_up.count(PAGE) == 1


def test_the_check_of_the_target_is_not_cached(dl, tmp_path):
    output = Path(dl.config.output_dir)
    output.mkdir()
    path = dl._get_local_path(ORIGIN + "/in/a.png")
    dl._require_inside_output(path)
    (tmp_path / "elsewhere").mkdir()
    symlink(output / "in", tmp_path / "elsewhere")
    with pytest.raises(UnsafeOutputPathError):
        dl._require_inside_output(path)


def test_an_output_folder_that_moves_is_followed(dl, tmp_path):
    output = Path(dl.config.output_dir)
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        output.unlink(missing_ok=True)
        symlink(output, tmp_path / name)
        assert dl._get_local_path(ORIGIN + "/a.png") == output / "a.png"


def test_a_page_after_another_gets_its_own_links(dl):
    html = '<html><body><a href="/x.html">x</a></body></html>'
    assert 'href="../../x.html"' in dl._process_html(html, PAGE)[0]
    assert 'href="x.html"' in dl._process_html(html, ORIGIN + "/")[0]
    assert 'href="../../x.html"' in dl._process_html(html, PAGE)[0]


def test_a_body_is_not_copied_in_memory(dl):
    size = 16 << 20
    response = requests.Response()
    response.status_code = 200
    response.raw = io.BytesIO(bytes(size))
    tracemalloc.start()
    try:
        body = dl._read_body(response)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(body) == size and response.content is body
    assert peak < 1.5 * size


def test_each_corrupted_font_is_looked_up_once_per_stylesheet(dl, monkeypatch):
    dl.corrupted_fonts = {f"{ORIGIN}/f/{n}.woff" for n in range(20)}
    css = "".join(f"@font-face{{src:url(f/{n}.woff),url(f/{n}.ttf)}}" for n in range(20))
    looked_up = []
    real = dl._get_local_path
    monkeypatch.setattr(dl, "_get_local_path", lambda *args: (looked_up.append(args[0]), real(*args))[1])
    cleaned = dl._remove_corrupted_fonts_from_css(css, ORIGIN + "/s.css")
    assert ".woff" not in cleaned and cleaned.count(".ttf") == 20
    assert len(looked_up) == 21  # each font, and the stylesheet


@pytest.mark.parametrize("output_dir", ["copy", "./copy/", ".", "a/../copy", "/tmp/copy", "../copy"])
def test_the_keys_of_the_state_file_stay_the_same(dl, output_dir):
    dl.config.output_dir = output_dir
    for key in ("index.html", "a/b.html", "a..b/c.png", "../outside", "a/../b", "/etc/x", "~x", "..x/y"):
        stored = str(Path(output_dir) / key)
        assert dl._state_key_out(stored) == Path(os.path.relpath(stored, output_dir)).as_posix()
    assert dl._state_key_out(ORIGIN + "/x") == ORIGIN + "/x"
