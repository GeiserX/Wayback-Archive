"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import ORIGIN, Crawl, page


def test_root_video(out):
    r = Crawl({ORIGIN + "/": page('<video src="/root.mp4"></video>')}, out)
    assert 'src="/root.mp4"' in r["index.html"] and r.originals == [ORIGIN + "/"]
