import re

import pytest

from tests.fake_wayback import ORIGIN, Crawl, local_path, page


@pytest.mark.parametrize(
    "url,name",
    [
        ("/page?id=1", "page__q931a65dcd1.html"),
        ("/style.css?abc123", "style__q968a96e759.css"),
        ("/p?r=1", "p.html"),
        ("https://fonts.googleapis.com/css?family=Roboto", "fonts.googleapis.com/css-7b4f6597.css"),
        ("/file.PHP", "file.PHP.html"),
        ("/a%01b", "a_b.html"),
        ("/.htaccess", "_htaccess.html"),
        ("https://fonts.googleapis.com/css2?family=Roboto", "fonts.googleapis.com/css-7b4f6597.css"),
    ],
)
def test_local_name(out, url, name):
    assert local_path(out, url) == name


def test_overlong_extension(out):
    assert re.fullmatch("a+~[0-9a-f]{8}\\.html", local_path(out, "/" + "a" * 300 + "." + "b" * 20))


def test_long_name_hash(out):
    assert re.fullmatch("a+~9233e5fe\\.png", local_path(out, "/" + "a" * 300 + ".png"))


def test_file_directory_collision(out):
    r = Crawl(
        {
            ORIGIN + "/": page('<a href="/a.b">x</a><a href="/a.b/c">x</a>'),
            ORIGIN + "/a.b": b"1",
            ORIGIN + "/a.b/c": page(""),
        },
        out,
    )
    assert f"         ⛔ Cannot store {ORIGIN}/a.b/c: " in r.out
