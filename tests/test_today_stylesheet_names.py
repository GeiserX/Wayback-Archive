"""A page with a dot in its name ends in .html, a stylesheet at a folder in .css."""

from tests.fake_wayback import local_path


def test_local_name(out):
    url, name = ("/release/2.0", "release/2.0.html")
    assert local_path(out, url) == name


def test_stylesheet_directory(out):
    assert local_path(out, "/theme/", "stylesheet") == "theme/index.css"
