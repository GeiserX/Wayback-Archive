"""A path parameter gives a page a name of its own."""

from tests.fake_wayback import local_path


def test_local_name(out):
    url, name = ("/page;j=1", "page__qc4395d73ec.html")
    assert local_path(out, url) == name
