"""The root of a CDN host is asked of the archive, then of the host itself."""

from tests.fake_wayback import make


def test_cdn_root(out):
    d, seen = make({}, out)
    d.download_file("https://static1.squarespace.com/")
    assert len(seen) == 2 and seen[-1][0] == "https://static1.squarespace.com/"
