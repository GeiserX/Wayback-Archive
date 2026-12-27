import json

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, THROTTLED, Crawl, is_complete, page
from wayback_archive.downloader import WaybackDownloader


@pytest.mark.parametrize("count", [1, 4])
def test_retry_at_end_of_queue(tmp_path, count):
    names = [f"{ORIGIN}/{n}.png" for n in range(count)]
    site = {ORIGIN + "/": page("".join(f'<img src="{u}">' for u in names))}
    site.update(dict.fromkeys(names, THROTTLED))
    first = Crawl(site, tmp_path)
    assert not first.err and "Run the same command again" in first.out
    state = json.loads(first[STATE_FILE])
    assert state["failed_urls"] == [] and state["queue"] == names
    second = Crawl(dict.fromkeys(names, b"PNG"), tmp_path)
    assert second.originals == names
    assert is_complete(tmp_path)


@pytest.mark.parametrize("refused", [[0, 2, 4], [0, 2, 3, 4, 5, 6]])
def test_every_refused_file_is_asked_for_again(tmp_path, refused):
    """Not only those of the last streak: an answer in between hid the others for good."""
    names = [f"{ORIGIN}/{n}.png" for n in range(9 if len(refused) > 3 else 5)]
    site = {ORIGIN + "/": page("".join(f'<img src="{u}">' for u in names)), **dict.fromkeys(names, b"PNG")}
    first = Crawl({**site, **{names[n]: THROTTLED for n in refused}}, tmp_path)
    assert json.loads(first[STATE_FILE])["failed_urls"] == []
    second = Crawl(site, tmp_path)
    assert set(second.originals) >= {names[n] for n in refused} and "Files failed: 0" in second.out
    assert len(list(tmp_path.glob("*.png"))) == len(names)


def test_a_refused_file_survives_a_kill(tmp_path, monkeypatch):
    """The progress saved on the way names it as waiting, not as failed."""
    names = [f"{ORIGIN}/{n}.png" for n in range(30)]
    site = {ORIGIN + "/": page("".join(f'<img src="{u}">' for u in names)), **dict.fromkeys(names, b"PNG")}
    saves = []
    real = WaybackDownloader._write_file
    monkeypatch.setattr(
        WaybackDownloader,
        "_write_file",
        lambda self, path, data, *a: (path.name == STATE_FILE and saves.append(data), real(self, path, data, *a)),
    )
    Crawl({**site, names[0]: THROTTLED}, tmp_path)
    middle = [json.loads(s) for s in saves if len(json.loads(s)["visited"]) >= 20][0]
    assert middle["failed_urls"] == [] and middle["retry_last"] == [names[0]] and "0.png" not in middle["visited"]
    assert middle["queue"][-1] == names[0] and middle["queue"].count(names[0]) == 1


def test_one_refused_font_counts_once(tmp_path):
    site = {
        ORIGIN + "/": page("", "<style>@font-face{src:url(f.woff)}</style>"),
        ORIGIN + "/f.woff": THROTTLED,
    }
    assert "Refused or not answered by the Wayback Machine: 1\n" in Crawl(site, tmp_path).out
