import json

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, THROTTLED, Crawl, make, page


def test_interrupt_before_progress(tmp_path, monkeypatch):
    site = {ORIGIN + "/": page('<img src="a.png">'), ORIGIN + "/a.png": b"png"}
    dl, _ = make(site, tmp_path)
    original = dl._get_file_type_from_url

    def stop(url):
        if url.endswith(".png"):
            raise KeyboardInterrupt
        return original(url)

    monkeypatch.setattr(dl, "_get_file_type_from_url", stop)
    with pytest.raises(KeyboardInterrupt):
        dl.download()
    assert Crawl(site, tmp_path).originals == [ORIGIN + "/a.png"]


def test_interrupt_while_adding_links(tmp_path, monkeypatch):
    site = {ORIGIN + "/": page('<a href="/">home</a><a href="/a">a</a><a href="/b">b</a>')}
    dl, _ = make(site, tmp_path)
    original = dl._tracking_key

    def stop(url):
        if url.endswith("/b"):
            raise KeyboardInterrupt
        return original(url)

    monkeypatch.setattr(dl, "_tracking_key", stop)
    with pytest.raises(KeyboardInterrupt):
        dl.download()
    state = json.loads((tmp_path / STATE_FILE).read_text())
    assert state["queue"] == [ORIGIN + "/"]


@pytest.mark.parametrize("cap", [None, 3])
def test_stopping_during_refusals(tmp_path, cap):
    site = {
        ORIGIN + "/": page('<img src="a.png"><img src="b.png"><a href="/next">next</a>'),
        ORIGIN + "/a.png": THROTTLED,
        ORIGIN + "/b.png": THROTTLED,
        ORIGIN + "/next": KeyboardInterrupt(),
    }
    first = Crawl(site, tmp_path, max_files=cap)
    assert isinstance(first.err, KeyboardInterrupt) if not cap else not first.err
    state = json.loads(first[STATE_FILE])
    assert state["failed_urls"] == []
    if cap:
        assert "Waiting: 3 files." in first.out
    site.update({ORIGIN + "/a.png": b"a", ORIGIN + "/b.png": b"b", ORIGIN + "/next": page("ok")})
    assert Crawl(site, tmp_path).originals == [ORIGIN + path for path in ("/next", "/a.png", "/b.png")]
