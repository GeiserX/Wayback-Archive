"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

import re

from tests.fake_wayback import TS, Crawl


def test_timestamps_and_timeouts(out):
    r = Crawl({}, out)
    assert [(re.search("/web/(\\d+)", u)[1], k["timeout"]) for u, k in r.raw] == [
        (TS, 15),
        (TS, 15),
        ("20191231000000", 10),
        ("20200102000000", 10),
        ("20191225000000", 10),
    ]
