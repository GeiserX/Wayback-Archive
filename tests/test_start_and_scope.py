"""Start addresses, the settings that go with them, and which pages belong to the crawl."""

import contextlib
import io
import json

import pytest

from tests.fake_wayback import ORIGIN, REPLAY, STATE_FILE, URL, Crawl, invoke, page
from wayback_archive import cli
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader


def moved(to):
    return 302, b"", {"Location": f"https://web.archive.org{REPLAY}/{to}"}


def start_of(address, tmp_path):
    return WaybackDownloader(Config(wayback_url=address, output_dir=str(tmp_path))).config


class TestStartAddress:
    @pytest.mark.parametrize("prefix", ["", f"https://web.archive.org{REPLAY}/"])
    @pytest.mark.parametrize("climb", ["/../../../save/x", "/a/%2e%2e/%2E./save/x"])
    def test_dot_segments_stay_on_the_site(self, tmp_path, prefix, climb):
        assert start_of(prefix + ORIGIN + climb, tmp_path).base_url == ORIGIN + "/save/x"

    @pytest.mark.parametrize("prefix", ["", f"https://web.archive.org{REPLAY}/"])
    @pytest.mark.parametrize(
        "host, ascii_host", [("München.de", "xn--mnchen-3ya.de"), ("i❤.ws", "xn--i-7iq.ws"), ("ex_a-.com", "ex_a-.com")]
    )
    def test_a_host_is_kept_as_it_goes_on_the_wire(self, tmp_path, prefix, host, ascii_host):
        config = start_of(f"{prefix}http://{host}:8080/", tmp_path)
        assert config.domain == f"{ascii_host}:8080" and config.base_url == f"http://{ascii_host}:8080/"

    @pytest.mark.parametrize("host", ["ab--cd.com", "-edge-.com", "under_score.org", "r3---sn.example.com"])
    def test_old_host_names_are_accepted(self, tmp_path, host):
        assert start_of(host, tmp_path).domain == host

    @pytest.mark.parametrize(
        "address",
        ["https://joe:secret@example.com/", "joe@example.com", "example.com/\x1b[31m", "exa mple.com", "a..com"]
        + ["ftp://example.com/", "localhost", "https://web.archive.org/", "example.com:0"],
    )
    def test_what_is_no_address_is_a_usage_error(self, tmp_path, capsys, address):
        with pytest.raises(SystemExit) as stop:
            cli.main([address, "-o", str(tmp_path / "out")])
        error = capsys.readouterr().err
        assert stop.value.code == 2 and "is not a web address" in error and "WAYBACK_URL" not in error
        assert error.count("\n") == 1 and "\x1b" not in error and not (tmp_path / "out").exists()

    def test_the_lookup_is_announced_and_its_failure_is_about_the_start(self, tmp_path):
        downloader = WaybackDownloader(Config(wayback_url="example.com", output_dir=str(tmp_path / "out")))
        log = io.StringIO()

        before = []

        def get(*args, **kwargs):
            before.append(log.getvalue())
            raise ValueError("no answer")

        downloader.session.get = get
        with contextlib.redirect_stdout(log), pytest.raises(RuntimeError, match="no readable answer"):
            downloader.download()
        assert "Looking up the capture of https://example.com/" in before[0]
        assert "no other capture" not in log.getvalue() and not (tmp_path / "out").exists()


class TestSettings:
    @pytest.mark.parametrize("value", ["2015", "deploy-7"])
    def test_a_timestamp_of_the_environment_is_ignored_beside_a_wayback_url(self, out, monkeypatch, value):
        monkeypatch.setenv("TIMESTAMP", value)
        run = Crawl({ORIGIN + "/": page("")}, out)
        assert not run.err and run.out.count("TIMESTAMP is ignored") == 1

    def test_one_that_was_asked_for_is_an_error(self, capsys, out):
        with pytest.raises(SystemExit) as stop:
            cli.main([URL, "--timestamp", "2015", "-o", str(out)])
        assert stop.value.code == 2 and "Leave out --timestamp" in capsys.readouterr().err

    def test_with_a_site_address_the_environment_counts(self, monkeypatch):
        monkeypatch.setenv("TIMESTAMP", "2015")
        assert Config(wayback_url="example.com").timestamp == "2015"
        monkeypatch.setenv("TIMESTAMP", "deploy-7")
        assert Config(wayback_url="example.com").errors

    @pytest.mark.parametrize("name, flag", [("MAX_FILES", "--max-files"), ("REQUEST_DELAY", "--request-delay")])
    def test_absurd_numbers_are_usage_errors(self, monkeypatch, capsys, name, flag):
        for value in ("9" * 5000, "1" + "0" * 30):
            code, _, error = invoke([URL, flag, value], capsys)
            assert code == 2 and "Traceback" not in error
            monkeypatch.setenv(name, value)
            code, _, error = invoke([URL], capsys)
            assert code == 2 and "Traceback" not in error and len(error) < 6000
            monkeypatch.delenv(name)

    def test_an_hour_between_requests_is_allowed(self):
        assert invoke([URL, "--request-delay", "3600"])[0] == 0
        assert invoke([URL, "--request-delay", "3601"])[0] == 2


class TestExclude:
    SITE = {
        ORIGIN + "/": page(
            '<a href="http://www.example.com/private/x">Private text</a><a href="/open">o</a>',
            '<link rel="stylesheet" href="/s.css">',
        ),
        ORIGIN + "/open": page("o"),
        ORIGIN + "/s.css": b"p{background:url(http://www.example.com/private/a.png)}",
    }

    @pytest.mark.parametrize("pattern", [r"//example\.com/private", r"//www\.example\.com/private"])
    @pytest.mark.parametrize("start", [ORIGIN + "/", "http://www.example.com/"])
    def test_with_or_without_www_is_one_site(self, out, pattern, start):
        run = Crawl({**self.SITE, start: self.SITE[ORIGIN + "/"]}, out, url=start, exclude=[pattern])
        assert not [url for url in run.originals if "private" in url] and not run.err
        # The words of a link that is left out stay on the page.
        assert "Private text" in run["index.html"] and 'href="private' not in run["index.html"]

    @pytest.mark.parametrize("pattern", ["/~joe/", "/%7Ejoe/", "/a b/", "/a%20b/"])
    def test_escaped_characters_are_the_same_ones(self, pattern):
        config = Config(exclude=[pattern])
        folder = "~joe" if "joe" in pattern else "a b"
        escaped = folder.replace("~", "%7E").replace(" ", "%20")
        assert config.excluded(f"{ORIGIN}/{folder}/x") and config.excluded(f"{ORIGIN}/{escaped}/x")
        assert not config.excluded(ORIGIN + "/x")

    def test_other_sites_keep_their_own_www(self):
        config = Config(exclude=[r"//cdn\.net/"])
        config.domain = "example.com"
        assert config.excluded("https://cdn.net/x") and not config.excluded("https://www.cdn.net/x")
        assert not config.excluded("https://example.com.cdn.org/x")

    def test_an_excluded_start_is_a_usage_error(self, out, capsys):
        run = Crawl(self.SITE, out, exclude=["example"])
        assert "matches an exclusion" in str(run.err) and not run.urls and not out.exists()
        with pytest.raises(SystemExit) as stop:
            cli.main([URL, "--exclude", "example", "-o", str(out)])
        assert stop.value.code == 2

    def test_an_excluded_live_cdn_is_not_asked(self, out):
        site = {ORIGIN + "/": page('<script src="/jquery.min.js"></script>')}
        live = "https://code.jquery.com/"
        assert any(url.startswith(live) for url in Crawl(site, out).urls)
        run = Crawl(site, out, fresh=True, exclude=[r"code\.jquery\.com"])
        assert not any(url.startswith(live) for url in run.urls)


class TestStayInPath:
    @pytest.mark.parametrize("start, link", [("/~joe/", "/%7Ejoe/a"), ("/%7Ejoe/", "/~joe/a")])
    def test_a_folder_in_either_spelling(self, out, start, link):
        site = {
            ORIGIN + start: page(f'<a href="{link}">a</a><a href="/~jo/b">b</a>'),
            ORIGIN + link: page("a"),
            ORIGIN + "/~jo/b": page("b"),
        }
        assert Crawl(site, out, url=ORIGIN + start, stay_in_path=True).originals[1:] == [ORIGIN + link]

    @pytest.mark.parametrize("new", ["http://new.com", ORIGIN])
    def test_the_folder_is_where_the_start_page_ended(self, out, new):
        site = {
            ORIGIN + "/old/": moved(new + "/en/blog/"),
            new + "/en/blog/": page('<a href="/en/blog/a">a</a><a href="/en/shop">s</a>'),
            new + "/en/blog/a": page('<a href="/en/blog/b">b</a>'),
            new + "/en/blog/b": page("b"),
            new + "/en/shop": page("s"),
        }
        options = {"url": ORIGIN + "/old/", "stay_in_path": True}
        Crawl(site, out, **options, max_files=2)
        run = Crawl(site, out, **options)  # and a resumed run knows it
        assert not run.err and run.originals == [new + "/en/blog/b"]

    def test_a_redirect_does_not_let_the_crawl_out(self, out):
        site = {
            ORIGIN + "/blog/": moved(ORIGIN + "/"),
            ORIGIN + "/": page('<a href="/blog/a">a</a><a href="/shop">s</a>'),
            ORIGIN + "/blog/a": page("a"),
            ORIGIN + "/shop": page("s"),
        }
        run = Crawl(site, out, url=ORIGIN + "/blog/", stay_in_path=True)
        assert not run.err and ORIGIN + "/blog/a" in run.originals and ORIGIN + "/shop" not in run.originals


def test_a_page_keeps_the_link_to_itself_with_single_page(out):
    site = {ORIGIN + "/a/b": page('<a href="/a/b">self</a><a href="/a/b#x">part</a><a href="/c">c</a>')}
    text = Crawl(site, out, url=ORIGIN + "/a/b", single_page=True)["a/b.html"]
    assert text.count('href="b.html') == 2 and "/c" not in text and ">c" in text


def test_the_failed_list_shows_no_control_or_reordering_characters(out):
    names = [f"{ORIGIN}/{n}‮gnp.png" for n in range(51)]
    run = Crawl({ORIGIN + "/": page("".join(f'<img src="{name}">' for name in names))}, out)
    listed = run[".wayback-archive-failed.txt"]
    assert len(listed.splitlines()) == 51 and "‮" not in listed + run.out


def test_the_home_page_of_the_new_host_is_another_page(out):
    new = "http://new.com"
    site = {
        ORIGIN + "/": moved(new + "/en/"),
        new + "/en/": page('<h1>English</h1><a href="/">Home</a><a href="/en/">Start</a><a href="/x">x</a>'),
        new + "/": page('<h1>Choose</h1><a href="/en/">en</a>'),
        new + "/x": page('<a href="/">Home</a>'),
    }
    parts = out / "parts"
    Crawl(site, parts, max_files=2)
    for folder, run in ((out / "one", Crawl(site, out / "one")), (parts, Crawl(site, parts))):
        assert "English" in run["index.html"]
        home = [p for p in folder.glob("*.html") if "Choose" in p.read_text()]
        assert len(home) == 1 and home[0].name != "index.html"
        assert f'href="{home[0].name}"' in run["index.html"] and f'href="{home[0].name}"' in run["x.html"]


def test_checked_fonts_count_as_files_and_are_saved(out):
    fonts = [f"{ORIGIN}/{n}.woff" for n in range(6)]
    site = {
        ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'),
        ORIGIN + "/s.css": ('@import "t.css";' + "".join(f"@font-face{{src:url({url})}}" for url in fonts)).encode(),
        ORIGIN + "/t.css": b"p{color:red}",
        **dict.fromkeys(fonts, b"wOFF"),
    }
    first = Crawl(site, out, max_files=5)
    assert len(first.originals) == len(set(first.originals)) == 5
    assert len(list(out.glob("*.woff"))) == 3  # each one that was asked for is there
    state = json.loads((out / STATE_FILE).read_text())
    assert len(state["queue"]) == 4
    second = Crawl(site, out)
    assert sorted(second.originals) == sorted({*fonts, ORIGIN + "/t.css"} - set(first.originals))
    assert len(list(out.glob("*.woff"))) == 6


def test_a_short_trial_asks_for_the_pictures_before_the_fonts(out):
    pictures = [f"{ORIGIN}/{n}.png" for n in range(3)]
    images = "".join(f'<img src="{url}">' for url in pictures)
    site = {
        ORIGIN + "/": page(images, '<link rel="stylesheet" href="/s.css">'),
        ORIGIN + "/s.css": b"@font-face{src:url(a.woff)}@font-face{src:url(b.woff)}",
        **dict.fromkeys(pictures, b"PNG"),
    }
    assert set(Crawl(site, out, max_files=5).originals[2:]) == set(pictures)
