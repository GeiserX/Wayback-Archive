"""Two addresses never share a file, and two spellings of one address always do."""

import pytest

from tests.fake_wayback import ORIGIN, Crawl, make, page


def test_three_pages_and_one_name(tmp_path):
    clash = make({}, tmp_path)[0]
    clash._get_local_path(ORIGIN + "/story")
    hashed = clash._get_local_path(ORIGIN + "/story.html").name
    links = "".join(f'<a href="{path}">x</a>' for path in ("/story", "/" + hashed, "/story.html"))
    site = {ORIGIN + "/": page(links), ORIGIN + "/story": page("1"), ORIGIN + "/" + hashed: page("2")}
    Crawl({**site, ORIGIN + "/story.html": page("3")}, tmp_path)
    assert len(list(tmp_path.glob("story*"))) == 3


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize(
    "pair", [("/caf%E9.html", "/caf%25E9.html"), ("/AC%2FDC", "/AC/DC"), ("/a%5Cb.gif", "/a/b.gif")]
)
def test_an_escaped_character_tells_two_addresses_apart(tmp_path, pair, first):
    dl, _ = make({}, tmp_path)
    one, other = (dl._get_local_path(ORIGIN + path) for path in (pair[first], pair[1 - first]))
    assert one != other


@pytest.mark.parametrize("host", [ORIGIN, "https://img.example.net", "https://static1.squarespace.com"])
@pytest.mark.parametrize("names", [("/photo.jpg;w=100", "/photo.jpg;w=900"), ("/combo;base.css", "/combo;print.css")])
def test_what_follows_a_semicolon_counts_on_every_host(tmp_path, host, names):
    dl, _ = make({}, tmp_path)
    assert len({dl._get_local_path(host + name) for name in (*names, names[0].partition(";")[0])}) == 3


def test_spellings_of_one_address(tmp_path):
    dl, _ = make({}, tmp_path)
    assert (
        len({dl._get_local_path(ORIGIN + path) for path in ("/%7Ea/b", "/~a/b", "/~a/./b", "/~a//b", "/~a/x/%2e%2e/b")})
        == 1
    )
    assert len({dl._get_local_path(ORIGIN + path) for path in ("/%e9", "/%E9")}) == 1


@pytest.mark.parametrize("mistake", ['<script src="?"></script>', '<link rel="stylesheet" href="#">'])
@pytest.mark.parametrize("start", ["/index.php", "/about", "/blog/"])
def test_a_start_page_that_names_itself_as_a_script(tmp_path, start, mistake):
    site = {
        ORIGIN + start: page(mistake + '<a href="/other">o</a>'),
        ORIGIN + "/other": page(f'<a href="{start}">Home</a>'),
    }
    run = Crawl(site, tmp_path, url=ORIGIN + start)
    home = run["other.html"].partition('href="')[2].partition('"')[0]
    assert (tmp_path / home).is_file() and run.originals == [ORIGIN + start, ORIGIN + "/other"]


SID = "0123456789abcdef0123456789abcdef"


def test_a_phpbb_session_number_picks_no_content(tmp_path):
    links = "".join(
        f'<link rel="stylesheet" href="/style.php?sid={sid}&id=1">' for sid in (SID, SID[::-1], SID.replace("0", "9"))
    )
    run = Crawl({ORIGIN + "/": page("", links), f"{ORIGIN}/style.php?sid={SID}&id=1": b"a{}"}, tmp_path)
    assert len(run.urls) == 2 and len(list(tmp_path.glob("style*.css"))) == 1


@pytest.mark.parametrize("query", ["sid=12", f"sid={SID}0", f"id={SID}", f"SID={SID}", f"sid={SID.upper()}"])
def test_any_other_number_does(tmp_path, query):
    dl, _ = make({}, tmp_path)
    assert dl._get_local_path(f"{ORIGIN}/a.php?{query}") != dl._get_local_path(ORIGIN + "/a.php")


def test_a_path_that_no_system_opens_is_refused_unresolved(tmp_path, monkeypatch):
    import os

    long = ORIGIN + "/a" * 40000
    resolved = []
    real = os.path.realpath
    monkeypatch.setattr(
        "os.path.realpath", lambda path, **kwargs: resolved.append(len(str(path))) or real(path, **kwargs)
    )
    run = Crawl({ORIGIN + "/": page(f'<a href="{long}">x</a><img src="b.png">'), ORIGIN + "/b.png": b"PNG"}, tmp_path)
    assert run.err is None and "path too long" in run.out and max(resolved) < 2000
    assert long not in run.originals and (tmp_path / "b.png").is_file()
