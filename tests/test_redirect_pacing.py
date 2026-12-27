from tests.fake_wayback import ORIGIN, make


def test_redirect_target_waits_its_turn(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr("wayback_archive.base._sleep", waits.append)
    url = ORIGIN + "/logo.png"
    dl, requests = make(
        {
            url: (302, b"", {"Location": "https://web.archive.org/web/20200101000000im_/http://example.com/other.png"}),
            ORIGIN + "/other.png": b"png",
        },
        tmp_path,
        request_delay=1,
    )
    assert dl.download_file(url) == b"png"
    assert len(waits) == len(requests) == 2
