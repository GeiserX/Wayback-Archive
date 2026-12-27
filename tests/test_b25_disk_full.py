import errno
import json
import os
from pathlib import Path

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, make, page


@pytest.mark.parametrize("number", [errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC), errno.EROFS])
@pytest.mark.parametrize("target", ["img", "a.png", "index.html", "style.css"])
def test_stop_on_disk_error(tmp_path, monkeypatch, number, target):
    site = {
        ORIGIN + "/": page(
            '<img src="img/a.png"><a href="/next">next</a>', '<link rel="stylesheet" href="/style.css">'
        ),
        ORIGIN + "/style.css": b"body{}",
        ORIGIN + "/img/a.png": b"PNG",
        ORIGIN + "/next": page("done"),
    }
    dl, seen = make(site, tmp_path)
    mkdir, replace = Path.mkdir, os.replace

    def check(path):
        if path.name == target:
            raise OSError(number, "cannot write")

    def directory(path, *args, **kwargs):
        check(path)
        mkdir(path, *args, **kwargs)

    def move(src, dst):
        check(dst)
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", directory)
        patch.setattr(os, "replace", move)
        with pytest.raises(OSError, match="cannot write"):
            dl.download()
    assert not any(url.endswith("/next") for url, _ in seen)
    state = json.loads((tmp_path / STATE_FILE).read_text())
    assert seen[-1][0].endswith(state["queue"][0])
    resumed = Crawl(site, tmp_path)
    assert not resumed.err and "Files failed: 0" in resumed.out
    assert (tmp_path / "img/a.png").read_bytes() == b"PNG"
