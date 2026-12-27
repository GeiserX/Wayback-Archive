"""Addresses that would share a file, and references that keep their fragment."""

import re
from pathlib import Path

import pytest

from tests.fake_wayback import ORIGIN, Crawl, make, page
from wayback_archive.downloader import WaybackDownloader
from wayback_archive.paths import _fold_name

CDN = "https://images.other.test"


@pytest.mark.parametrize("first, second", [("A.png", "a.png"), ("Dir/x.png", "dir/x.png"), ("é.png", "e\u0301.png")])
def test_names_that_are_one_file_on_some_disks_get_two_files(out, first, second):
    pictures = {f"{ORIGIN}/{first}": b"\x89PNG one", f"{ORIGIN}/{second}": b"\x89PNG two"}
    run = Crawl({ORIGIN + "/": page("".join(f'<img src="{url}">' for url in pictures)), **pictures}, out)
    links = re.findall(r'src="([^"]+)"', run["index.html"])
    assert len({link.casefold() for link in links}) == 2 and "Files failed: 0\n" in run.out
    assert sorted(f.read_bytes() for f in out.rglob("*.png")) == sorted(pictures.values())


def test_long_folders_do_not_hide_the_end_of_a_name(out):
    folder = f"{ORIGIN}/é/{'a' * 150}/{'b' * 150}/"
    d, _ = make({}, out)
    names = [d._get_local_path(folder + name).name for name in ("A.png", "a.png", "b.png")]
    assert names[0] == "A.png" and names[1].startswith("a~") and names[2] == "b.png"


def test_a_resumed_run_knows_the_names_in_any_case(out):
    site = {
        ORIGIN + "/": page('<img src="/A.png"><img src="/b.png"><a href="/p">p</a>'),
        ORIGIN + "/A.png": b"\x89PNG one",
        ORIGIN + "/a.png": b"\x89PNG two",
        ORIGIN + "/b.png": b"\x89PNG b",
        ORIGIN + "/p": page('<img src="/a.png">'),
    }
    Crawl(site, out, max_files=2)
    assert (out / "A.png").read_bytes() == b"\x89PNG one" and not (out / "p.html").exists()
    run = Crawl(site, out)
    assert (out / "A.png").read_bytes() == b"\x89PNG one"
    assert re.search(r'src="a~[0-9a-f]{8}\.png"', run["p.html"])


def test_a_later_link_does_not_rename_a_script(out):
    script = ORIGIN + "/bundle?v=1"
    run = Crawl(
        {
            ORIGIN + "/": page('<a href="/about">a</a><script src="/bundle?v=1"></script>'),
            ORIGIN + "/about": page('<a href="/bundle?v=1">code</a><script src="/bundle?v=1"></script>'),
            script: "run()",
        },
        out,
    )
    assert run.originals.count(script) == 1 and not list(out.glob("bundle__q*"))
    assert re.findall(r'(?:src|href)="([^"?]+)', run["about.html"]) == ["bundle.js", "bundle.js"]


def test_another_version_of_an_address_can_still_be_a_page(out):
    d, _ = make({}, out)
    assert d._get_local_path(ORIGIN + "/x?v=1", "script").name == "x.js"
    assert d._get_local_path(ORIGIN + "/x?v=2", "page").name.startswith("x__q")


def test_a_page_that_names_itself_as_a_stylesheet_keeps_its_name(out):
    start = ORIGIN + "/x?v=1"
    site = {
        start: page('<a href="/other">o</a>', '<link rel="stylesheet" href="#">'),
        ORIGIN + "/other": page('<a href="/x?v=1">back</a>'),
    }
    run = Crawl(site, out, url=start)
    (file,) = out.glob("x__q*.html")
    assert f'<a href="{file.name}?v=1"' in run["other.html"] and run.originals == list(site)


def test_well_known_is_saved(out):
    url = ORIGIN + "/.well-known/security.txt"
    run = Crawl({ORIGIN + "/": page(f'<a href="{url}">s</a>'), url: b"Contact: x"}, out)
    assert run[".well-known/security.txt"] == "Contact: x" and "Files failed: 0\n" in run.out


def test_a_malformed_address_does_not_stop_a_page_with_stay_in_path(out):
    head = '<link rel="stylesheet" href="http://[broken]/x.css">'
    site = {ORIGIN + "/d/": page('<a href="/d/b">b</a>', head), ORIGIN + "/d/b": page("b")}
    run = Crawl(site, out, url=ORIGIN + "/d/", stay_in_path=True)
    assert run.err is None and (out / "d/b.html").exists()


@pytest.mark.parametrize(
    "url, excluded",
    [
        ("https://example.com/private", True),
        ("https://example.com:443/private", True),
        ("http://example.com:80/private", True),
        ("https://example.com:80/private", False),
        ("https://example.com:8443/private", False),
    ],
)
def test_an_exclusion_with_www_covers_the_default_port(out, url, excluded):
    d, _ = make({}, out, exclude=[r"://www[.]example[.]com(?::\d+)?/private"])
    assert d.config.excluded(url) is excluded


def test_an_excluded_css_reference_keeps_its_fragment(out):
    d, _ = make({}, out, exclude=["sprite"])
    css, _ = d._localize_css("a{background:url(sprite.svg#icon)}", ORIGIN + "/s.css", ORIGIN + "/s.css")
    assert f"url({ORIGIN}/sprite.svg#icon)" in css


def test_a_srcset_picture_of_another_host_keeps_its_fragment(out):
    url = CDN + "/sprite.svg"
    run = Crawl({ORIGIN + "/": page(f'<img srcset="{url}#view 1x">'), url: b"<svg></svg>"}, out)
    assert 'srcset="images.other.test/sprite.svg#view 1x"' in run["index.html"]


def test_answers_for_missing_fonts_count_in_the_memory_limit(out):
    fonts = [f"f{n}.woff" for n in range(5)]
    d, seen = make({f"{ORIGIN}/{name}": (404, b"x" * 40, {}) for name in fonts}, out)
    d.MAX_KEPT_FONT_BYTES = 80
    d._localize_css("".join(f"@font-face{{src:url({n})}}" for n in fonts), ORIGIN + "/s.css", ORIGIN + "/s.css")
    assert len(seen) == 2 == len(d._probed_answers)


@pytest.mark.parametrize("folder", [".", "./", "copy", "./copy", None])
def test_every_way_to_name_the_folder_gives_the_same_files(tmp_path, monkeypatch, folder):
    monkeypatch.chdir(tmp_path)
    links = ["/About.html", "/about.html", "/Pics/a.html", "/pics/a.html"]
    site = {ORIGIN + "/": page("".join(f'<a href="{link}">x</a>' for link in links))}
    site |= {ORIGIN + link: page(f"this is {link}") for link in links}
    out = tmp_path if folder is None else Path(folder)
    assert not Crawl(site, out).err
    names = [path.relative_to(out).as_posix().casefold() for path in out.rglob("*.html")]
    assert len(set(names)) == 5 and all(
        any(f"this is {link}<" in text for text in map(Path.read_text, out.rglob("*.html"))) for link in links
    )


def test_a_copy_that_1_7_0_began_in_this_folder_keeps_its_names(tmp_path, monkeypatch):
    """It told About.html from about.html there, and the saved page has links to both."""
    monkeypatch.chdir(tmp_path)
    site = {ORIGIN + "/": page('<a href="/about.html">x</a><a href="/About.html">y</a>')}
    site |= {f"{ORIGIN}/{name}": page(name) for name in ("about.html", "About.html")}

    def old_key(self, file):
        return str(file)[:1] + "/".join(map(_fold_name, str(file)[1:].split("/")))

    with monkeypatch.context() as patch:
        patch.setattr(WaybackDownloader, "_name_key", old_key)
        Crawl(site, ".", max_files=2)
    run = Crawl(site, ".")
    links = re.findall(r'href="([^"]+)"', Path("index.html").read_text())
    assert not run.err and links == ["about.html", "About.html"]
    assert all(run.downloader._get_local_path(f"{ORIGIN}/{link}") == Path(link) for link in links)
