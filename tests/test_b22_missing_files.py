import pytest

from tests.fake_wayback import ORIGIN, Crawl, make, page


@pytest.mark.parametrize("headers, count", [({}, 1), ({"memento-datetime": "date"}, 2)])
def test_missing_page_does_not_repeat_the_same_timestamp(tmp_path, headers, count):
    url = ORIGIN + "/missing"
    dl, seen = make({url: (404, b"The Wayback Machine has not archived that URL.", headers)}, tmp_path)
    assert dl.download_file(url) is None
    assert len(seen) == count
    assert "if_/" in seen[0][0] and all("/cdx/" in request for request, _ in seen[1:])


def test_lookup_limit_does_not_promise_a_search(tmp_path, monkeypatch):
    from wayback_archive.downloader import WaybackDownloader

    monkeypatch.setattr(WaybackDownloader, "CDX_MAX_LOOKUPS", 1)
    bad = (403, b"", {"memento-datetime": "date"})
    result = Crawl(
        {
            ORIGIN + "/": page('<img src="a.png"><img src="b.png">'),
            ORIGIN + "/a.png": bad,
            ORIGIN + "/b.png": bad,
            WaybackDownloader.CDX_URL: b"[]",
        },
        tmp_path,
    )
    assert result.out.count("looking for the nearest good one") == 1
    assert "Already looked for 1 other captures" in result.out
