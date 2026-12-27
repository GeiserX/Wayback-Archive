"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import ORIGIN, Crawl, page, state


def test_short_timestamp_resume(out):
    state(
        out, visited=[], queue=[], wayback_url=f"https://web.archive.org/web/2020/{ORIGIN}/", original_timestamp="2020"
    )
    assert "damaged (ValueError(" in Crawl({ORIGIN + "/": page("")}, out, ts="2020").out
