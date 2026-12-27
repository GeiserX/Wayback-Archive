import pytest
import requests

import wayback_archive
from tests.fake_wayback import URL, page
from wayback_archive.downloader import WaybackDownloader


@pytest.mark.parametrize("body", [page("ok"), None])
def test_api_closes_its_session(tmp_path, monkeypatch, body):
    closed = []
    close = requests.Session.close

    def record(session):
        closed.append(session)
        close(session)

    monkeypatch.setattr(requests.Session, "close", record)
    monkeypatch.setattr(WaybackDownloader, "download_file", lambda self, url: body)
    if body:
        wayback_archive.download(URL, str(tmp_path))
    else:
        with pytest.raises(RuntimeError):
            wayback_archive.download(URL, str(tmp_path))
    assert len(closed) == 1
