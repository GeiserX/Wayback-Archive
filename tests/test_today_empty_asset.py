"""An empty file is a file, not a failure."""

from tests.fake_wayback import ORIGIN, Crawl, page


def test_empty_asset(out):
    r = Crawl({ORIGIN + "/": page('<img src="e.png">'), ORIGIN + "/e.png": b""}, out)
    assert "Files failed: 0\n" in r.out and (out / "e.png").read_bytes() == b""
