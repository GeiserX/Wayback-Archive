"""What scripts load is saved, and halves of an address are not asked for."""

import re

import pytest

from tests.fake_wayback import ORIGIN, Crawl, make, page


def asked(tmp_path, site, **options):
    downloader, seen = make(site, tmp_path, **options)
    downloader.download()
    return [re.sub(r"^.*?/web/\d+[a-z_]*/", "", url) for url, _ in seen]


class TestInlineImages:
    @pytest.mark.parametrize(
        "body",
        [
            "<script>on = new Image(); on.src = 'images/on.gif';</script>",
            "<script type='text/JavaScript'>/* don't */ MM_preloadImages('images/off.txt','images/on.gif')</script>",
            """<a href="#" onmouseover="MM_swapImage('home','','images/on.gif',1)">x</a>""",
        ],
    )
    def test_a_rollover_image_is_saved(self, tmp_path, body):
        asked(
            tmp_path,
            {
                ORIGIN + "/": page('<a href="/menu/a.html">a</a>'),
                ORIGIN + "/menu/a.html": page(body),
                ORIGIN + "/menu/images/on.gif": b"GIF89a",
            },
        )
        assert (tmp_path / "menu/images/on.gif").is_file()

    def test_other_strings_are_not_asked_for(self, tmp_path):
        body = """<a onclick="go('/logout')">x</a><script>i.src = base + 'half.gif'; j.src = 'http://o.test/a.gif'
        </script><script type="text/template">"tpl.gif"</script><script type="application/json">["d.gif"]</script>"""
        assert asked(tmp_path, {ORIGIN + "/": page(body)}) == [ORIGIN + "/"]

    def test_the_page_s_own_variant_of_an_image_wins(self, tmp_path):
        body = "<script>a = '/i.png'</script><img src='/i.png?format=500w'>"
        urls = asked(tmp_path, {ORIGIN + "/": page(body), ORIGIN + "/i.png?format=500w": b"\x89PNG"})
        assert urls[1] == ORIGIN + "/i.png?format=500w"


class TestScriptFiles:
    @pytest.mark.parametrize(
        ("code", "want"),
        [
            ('x.open("GET", "/menu.json", true)', ["/menu.json"]),
            ("x.open('get','/menu.json')", ["/menu.json"]),
            ('x.open("POST", "/send")', []),
            ('$.get("/e.html")', ["/e.html"]),
            ('jQuery.getJSON("/d.json")', ["/d.json"]),
            ('$.post("/send")', []),
            ('$(b).load("/part.html #main")', ["/part.html"]),
            ('i.src = "/images/" + name + ".png"', []),
            ('fetch("/a.php?id=" + id)', []),
            ('s.src = "/js/a.js" + "?v=2"', ["/js/a.js"]),
            ('i.src = "/ok.png"', ["/ok.png"]),
        ],
    )
    def test_calls(self, tmp_path, code, want):
        assert make({}, tmp_path)[0]._extract_js_urls(code, ORIGIN + "/") == [ORIGIN + path for path in want]

    def test_a_script_on_a_cdn_names_files_of_the_site(self, tmp_path):
        script = "https://static1.squarespace.com/static/app.js"
        site = {ORIGIN + "/": page(f'<script src="{script}"></script>'), script: 'fetch("/api/menu.json")'}
        urls = asked(tmp_path, {**site, ORIGIN + "/api/menu.json": "{}"})
        assert urls == [ORIGIN + "/", script, ORIGIN + "/api/menu.json"]


def test_a_bare_image_extension_is_no_file(tmp_path):
    settings = 'window._wpemojiSettings = {"ext":".png","svgExt":".svg"}; hero = "img/a.png";'
    site = {ORIGIN + "/": page(f"<script>{settings}</script>"), ORIGIN + "/img/a.png": b"\x89PNG"}
    assert Crawl(site, tmp_path).originals == [ORIGIN + "/", ORIGIN + "/img/a.png"]
