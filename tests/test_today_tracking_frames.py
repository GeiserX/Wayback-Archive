"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import saved_html


def test_tracking_frame(out):
    assert "googletagmanager" in saved_html(out, '<iframe src="https://www.googletagmanager.com/ns.html"></iframe>')
