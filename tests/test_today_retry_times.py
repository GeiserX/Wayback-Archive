"""A start page without a capture is asked for once."""

import re

from tests.fake_wayback import TS, Crawl


def test_timestamps_and_timeouts(out):
    r = Crawl({}, out)
    assert [(re.search("/web/(\\d+)", u)[1], k["timeout"]) for u, k in r.raw] == [(TS, 15)]
