"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import local_path


def test_local_name(out):
    url, name = ("/release/2.0", "release/2.0")
    assert local_path(out, url) == name


def test_stylesheet_directory(out):
    assert local_path(out, "/theme/", "stylesheet") == "theme/index.html"
