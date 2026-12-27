from tests.fake_wayback import ORIGIN, Crawl, page, state


def test_resumed_duplicate_count(out):
    state(out, files_skipped=7)
    assert "Files skipped (duplicates): 7\n" in Crawl({ORIGIN + "/b": page("")}, out).out
