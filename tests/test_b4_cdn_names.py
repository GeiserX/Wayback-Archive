"""CDN files: one name per URL, and the link uses it."""

import re

import pytest

from tests.fake_wayback import ORIGIN, Crawl, local_path, page

ICONS = "https://fonts.googleapis.com/icon?family=Material+Icons"
OUTLINED = "https://fonts.googleapis.com/icon?family=Material+Icons+Outlined"
FONT = "https://fonts.gstatic.com/s/materialicons/v1/a.woff2"
PHOTO = "https://images.squarespace-cdn.com/content/v1/a/photo.jpg"


def test_icon_families_are_stylesheets_with_a_file_each(out):
    r = Crawl(
        {
            ORIGIN + "/": page("", f'<link rel="stylesheet" href="{ICONS}"><link rel="stylesheet" href="{OUTLINED}">'),
            ICONS: f"@font-face{{font-family:A;src:url({FONT})}}",
            OUTLINED: "@font-face{font-family:B;src:url(https://fonts.gstatic.com/s/b.woff2)}",
            FONT: b"wOF2a",
            "https://fonts.gstatic.com/s/b.woff2": b"wOF2b",
        },
        out,
    )
    links = re.findall(r'href="([^"]+)"', r["index.html"])
    assert len(set(links)) == 2 and all(re.fullmatch(r"fonts\.googleapis\.com/icon-[0-9a-f]{8}\.css", n) for n in links)
    assert r[links[0]] == "@font-face{font-family:A;src:url(../fonts.gstatic.com/s/materialicons/v1/a.woff2)}"
    assert (out / "fonts.gstatic.com/s/b.woff2").read_bytes() == b"wOF2b"


def test_icon_and_css_with_one_query_are_two_files(out):
    css, icon = (local_path(out, f"https://fonts.googleapis.com/{p}?family=Roboto") for p in ("css", "icon"))
    assert css == "fonts.googleapis.com/css-7b4f6597.css" and icon == "fonts.googleapis.com/icon-7b4f6597.css"


@pytest.mark.parametrize("name", ["photo.jpg", "Shot+at+10%3A30%7C1.jpg", "k" * 230 + ".jpg"])
def test_every_size_of_a_photo_is_kept_and_linked(out, name):
    url = PHOTO.replace("photo.jpg", name)
    r = Crawl(
        {
            ORIGIN + "/": page(
                f'<img src="{url}?format=100w" srcset="{url}?format=100w 100w, {url}?format=2500w 2500w">'
            ),
            url + "?format=100w": b"small",
            url + "?format=2500w": b"large",
        },
        out,
    )
    from urllib.parse import unquote

    html = r["index.html"]
    src = re.search(r' src="([^"?]+)', html)[1]
    small, large = re.findall(r"([^\s\",?]+)\?format=\d+w \d+w", html)
    assert src == small
    assert (out / unquote(small)).read_bytes() == b"small" and (out / unquote(large)).read_bytes() == b"large"


@pytest.mark.parametrize(
    "url,name",
    [
        (PHOTO, "images.squarespace-cdn.com/content/v1/a/photo.jpg"),
        ("https://static1.squarespace.com/a/?x=1", r"static1.squarespace.com/a/index__q[0-9a-f]{10}.html"),
        ("https://static1.squarespace.com/?x=1", r"static1.squarespace.com/index__q[0-9a-f]{10}.html"),
        ("https://static1.squarespace.com/a/", "static1.squarespace.com/a/index.html"),
        ("https://fonts.gstatic.com/l/font?kit=abc", r"fonts.gstatic.com/l/font__q[0-9a-f]{10}"),
    ],
)
def test_names(out, url, name):
    assert re.fullmatch(name, local_path(out, url))
