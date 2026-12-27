import pytest

from tests.fake_wayback import FONT_FILE, TS, make, page


@pytest.mark.parametrize(
    "url", ["https://fonts.googleapis.com/icon?family=Material", "https://static1.squarespace.com/images/x/"]
)
def test_extensionless_cdn_asset(tmp_path, url):
    dl, _ = make({url: b"ok", (TS, url): (403, b"", {})}, tmp_path)
    assert dl.download_file(url) == b"ok"


@pytest.mark.parametrize("failure", [(403, b"", {"memento-datetime": "date"}), page("missing")])
def test_recover_font_before_marking_it_broken(tmp_path, failure):
    dl, _ = make({FONT_FILE: b"wOF2", (TS, FONT_FILE): failure}, tmp_path)
    assert dl.download_file(FONT_FILE) == b"wOF2"
    assert not dl.corrupted_fonts


def test_do_not_fetch_the_archived_site_live(tmp_path):
    dl, seen = make({}, tmp_path, url="https://code.jquery.com/")
    assert dl.download_file("https://code.jquery.com/x.js") is None
    assert all(url.startswith("https://web.archive.org/") for url, _ in seen)


def test_extensionless_asset_uses_live_cdn_after_html_error(tmp_path):
    url = "https://static1.squarespace.com/images/x/"
    dl, _ = make({url: b"PNG", (TS, url): page("error")}, tmp_path)
    assert dl.download_file(url) == b"PNG"
