from tests.fake_wayback import local_path


def test_local_name(out):
    url, name = ("/page;j=1", "page.html")
    assert local_path(out, url) == name
