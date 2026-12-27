"""The progress line of a failed file gives its reason."""

from tests.fake_wayback import INDENT, progress_crawl


def test_progress_line(out):
    text = f"\n{INDENT}⚠️  Failed to download: no usable capture (HTTP 404)\n"
    assert text in progress_crawl(out).out
