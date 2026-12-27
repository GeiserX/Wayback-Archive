"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import ORIGIN, Crawl, page


def test_empty_asset(out):
    r = Crawl({ORIGIN + "/": page('<img src="e.png">'), ORIGIN + "/e.png": b""}, out)
    assert "Files failed: 1\n" in r.out and (not (out / "e.png").exists())
