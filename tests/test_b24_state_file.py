import pytest

from tests.fake_wayback import ORIGIN, Crawl, page, state


@pytest.mark.parametrize("ts", ["2", "2020", "202001", "20200101", "2020010112"])
def test_resume_with_partial_timestamp(tmp_path, ts):
    files = {ORIGIN + "/": page('<a href="b">link</a>'), ORIGIN + "/b": page("ok")}
    Crawl(files, tmp_path, ts=ts, max_files=1)
    assert Crawl(files, tmp_path, ts=ts).originals == [ORIGIN + "/b"]


@pytest.mark.parametrize(
    "change",
    [
        {"queue": [None]},
        {"queue": "/link"},
        {"corrupted_fonts": [{}]},
        {"failed_urls": [1]},
        {"path_kinds": {"file": []}},
        {"kind_by_path": {"file": {}}},
    ],
)
def test_invalid_state_is_ignored_as_a_whole(tmp_path, change):
    state(tmp_path, **change)
    run = Crawl({ORIGIN + "/": page("home")}, tmp_path)
    assert not run.err and "starting fresh" in run.out
    assert run.originals == [ORIGIN + "/"]
