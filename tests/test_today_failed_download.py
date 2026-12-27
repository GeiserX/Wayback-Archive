"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import INDENT, progress_crawl


def test_progress_line(out):
    text = f"\n{INDENT}⚠️  Failed to download\n"
    assert text in progress_crawl(out).out
