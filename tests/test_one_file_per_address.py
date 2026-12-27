"""Two addresses never share a file: the first keeps the name, the other gets a hash."""

import json
import re
from urllib.parse import unquote

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, make, page

GOOGLE = "https://fonts.googleapis.com"
CDN = "https://static1.squarespace.com"


@pytest.mark.parametrize(
    "first,second,name",
    [
        ("/story", "/story.html", "story.html"),
        ("/story.html", "/story", "story.html"),
        ("/a%3Fb.png", "/a_b.png", "a_b.png"),
        ("/a:b.png", "/a_b.png", "a_b.png"),
        ("/git~1", "/_git~1", "_git~1.html"),
        ("/con.html", "/con_.html", "con_.html"),
        ("/x.css?ver=1&id=2", "/x__q6e8a4a2b0c.css", None),
        (CDN + "/a/HEAD", CDN + "/a/HEAD_", "static1.squarespace.com/a/HEAD_"),
        (CDN + "/a.png", "/static1.squarespace.com/a.png", "static1.squarespace.com/a.png"),
        (GOOGLE + "/css?family=A", GOOGLE + "/css2?family=A", None),
    ],
)
def test_each_address_has_its_file(out, first, second, name):
    d, _ = make({}, out)
    urls = [u if "://" in u else ORIGIN + u for u in (first, second)]
    a, b = (d._get_local_path(u) for u in urls)
    assert name is None or a.relative_to(out).as_posix() == name
    assert a != b and a.parent == b.parent and a.suffix == b.suffix
    assert [d._get_local_path(u) for u in reversed(urls)] == [b, a]


@pytest.mark.parametrize(
    "urls",
    [
        ["/", "/index.html", "http://www.example.com/", "https://example.com:443/index.html"],
        ["/a/", "/a/index.html", "//a//", "/b/../a/"],
        ["/s.css", "/s.css?ver=5", "/s.css?v=6#x"],
        ["/p;jsessionid=A1", "/p", "/%70"],
        ["/caf%c3%a9", "/caf%C3%A9", "/café"],
        [CDN + "/a.png", CDN.replace("https", "http") + "/a.png?v=2"],
        ["/?a=1&b=2", "/index.html?b=2&a=1"],
    ],
)
def test_one_address_written_in_two_ways_is_one_file(out, urls):
    d, _ = make({}, out)
    assert len({d._get_local_path(u if "://" in u else ORIGIN + u) for u in urls}) == 1


@pytest.mark.parametrize(
    "path, name",
    [
        ("/C:/a.png", "C_/a.png"),
        ("/x/C:/a.png", "x/C_/a.png"),
        ("//host/share/a.png", "host/share/a.png"),
        ("/%5C%5Chost%5Cshare%5Ca.png", "host/share/a.png"),
        ("/%5C%5C?%5CC:%5Ca.png", None),
    ],
)
def test_a_drive_of_windows_is_a_folder_like_others(out, path, name):
    """The same name on every system, and inside the output folder."""
    stored = make({}, out)[0]._get_local_path(ORIGIN + path).relative_to(out).as_posix()
    assert ":" not in stored and (name is None or stored == name)


def site():
    return {
        ORIGIN + "/": page(
            '<a href="/story">1</a><a href="/story.html">2</a><img src="/a%3Fb.png"><img src="/a_b.png">'
        ),
        ORIGIN + "/story": page("one"),
        ORIGIN + "/story.html": page("two"),
        ORIGIN + "/a%3Fb.png": b"three",
        ORIGIN + "/a_b.png": b"four",
    }


@pytest.mark.parametrize("limit", [None, 1, 2, 4])
def test_both_are_saved_and_linked(out, limit):
    if limit:
        Crawl(site(), out, max_files=limit)
        assert json.loads((out / STATE_FILE).read_text())["names"]["story.html"] == "story"
    r = Crawl(site(), out)
    links = re.findall(r'(?:href|src)="([^"]+)"', r["index.html"])
    assert len(set(links)) == 4
    for link, text in zip(links, ("one", "two", "three", "four"), strict=True):
        assert text in (out / unquote(link)).read_text()


@pytest.mark.parametrize("names", [[], {"a": 1}, "x"])
def test_a_damaged_list_of_names_stops_the_run(out, names):
    Crawl(site(), out, max_files=1)
    state = json.loads((out / STATE_FILE).read_text())
    (out / STATE_FILE).write_text(json.dumps({**state, "names": names}))
    r = Crawl(site(), out)
    assert "damaged" in str(r.err) and not r.urls
    assert "\nSaved: " in Crawl(site(), out, fresh=True).out
