import pytest

from tests.fake_wayback import CDN, ORIGIN, Crawl, page


def test_empty_stylesheet_is_saved(tmp_path):
    run = Crawl(
        {ORIGIN + "/": page("", '<link rel="stylesheet" href="empty.css">'), ORIGIN + "/empty.css": b""}, tmp_path
    )
    assert "Files failed: 0" in run.out and run["empty.css"] == ""


@pytest.mark.parametrize(
    "name", ["jquery.js", "jquery-3.7.1.js", "jquery-3.7.1.min.js", "cdn/jquery.min.js", "jquery.min.js?cdn=1"]
)
def test_jquery_core(tmp_path, name):
    run = Crawl({ORIGIN + "/": page(f'<script src="{name}"></script>'), CDN: b"jquery"}, tmp_path)
    assert CDN in run.urls and "Files failed: 0" in run.out


@pytest.mark.parametrize("name", ["chosen.jquery.min.js", "plugin.js?name=jquery.min.js", "jquery.min.js.old"])
def test_plugins_do_not_load_a_second_jquery(tmp_path, name):
    run = Crawl({ORIGIN + "/": page(f'<script src="{name}"></script>'), CDN: b"jquery"}, tmp_path)
    assert CDN not in run.urls and "Files failed: 1" in run.out
