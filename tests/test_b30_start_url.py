from datetime import datetime, timezone

import pytest

from tests.fake_wayback import Crawl, make, page


@pytest.mark.parametrize("ts", ["00010101", "99991231235959"])
def test_impossible_dates_become_possible_ones(tmp_path, ts):
    dl, _ = make({}, tmp_path, ts=ts)
    assert datetime(1996, 1, 1) <= dl.original_datetime <= datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.mark.parametrize("reverse", [False, True])
def test_unicode_site_keeps_links_in_either_spelling(tmp_path, reverse):
    start, target = "http://münchen.de:8080", "http://xn--mnchen-3ya.de:8080"
    if reverse:
        start, target = target, start
    html = page(f'<a href="{target}/a.html">same</a><img src="{target}/l.png"><span data-src="{target}/p.png"></span>')
    site = {
        host + path: content
        for host in (start, target)
        for path, content in [("/", html), ("/a.html", page("ok")), ("/l.png", b"png"), ("/p.png", b"png")]
    }
    result = Crawl(site, tmp_path, url=start + "/")
    assert not result.err
    assert all((tmp_path / name).is_file() for name in ("l.png", "p.png", "a.html"))
    assert 'data-src="p.png"' in result["index.html"]
