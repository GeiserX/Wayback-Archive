import pytest

from tests.fake_wayback import ORIGIN, Crawl, page


@pytest.mark.parametrize("edited", [False, True])
def test_finish_font_cleanup_after_the_limit(tmp_path, edited):
    site = {
        ORIGIN + "/": page("", '<link rel="stylesheet" href="styles/main.css">'),
        ORIGIN + "/styles/main.css": b"@font-face{font-family:A;src:url(/bad.woff2),url(/good.woff)}",
        ORIGIN + "/bad.woff2": page("error"),
        ORIGIN + "/good.woff": b"wOFF",
    }
    first = Crawl(site, tmp_path, max_files=2)
    assert first.originals == [ORIGIN + "/", ORIGIN + "/styles/main.css"]
    path = tmp_path / "styles/main.css"
    assert "bad.woff2" in path.read_text()
    if edited:
        path.write_text(path.read_text() + "/* manual */")
    resumed = Crawl(site, tmp_path)
    assert resumed.originals == [ORIGIN + "/bad.woff2", ORIGIN + "/good.woff"]
    assert ("bad.woff2" in path.read_text()) == edited
    assert "good.woff" in path.read_text()
