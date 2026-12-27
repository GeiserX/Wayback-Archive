"""Every file of the site that a page names, in whatever attribute and form, is fetched and linked."""

import re

import pytest
from bs4 import BeautifulSoup

from tests.fake_wayback import FONT_CSS, ORIGIN, REPLAY, Crawl, page

# attribute with {} for the address, the file it names
PLACES = [
    ('<video poster="{}"></video>', "p.jpg"),
    ('<video><source src="{}"></video>', "v.mp4"),
    ('<video><track src="{}"></video>', "c.vtt"),
    ('<audio src="{}"></audio>', "a.mp3"),
    ('<embed src="{}">', "e.swf"),
    ('<object data="{}"></object>', "o.pdf"),
    ('<object><param name="Movie" value="{}"></object>', "m.swf"),
    ('<input type="image" src="{}">', "go.gif"),
    ('<map><area href="{}"></map>', "team.html"),
    ('<img data-src="{}">', "lazy.jpg"),
    ('<img data-lazy-src="{}">', "lazy2.jpg"),
    ('<img data-lazy-srcset="{} 300w">', "lazy3.jpg"),
    ('<div data-bg="url({})"></div>', "bg.jpg"),
    ('<svg><use href="{}#star"></use></svg>', "icons.svg"),
    ('<svg><image xlink:href="{}"></image></svg>', "in.png"),
    ('<svg><a xlink:href="{}">x</a></svg>', "b.html"),
    ('<frameset><frame src="{}#part"></frameset>', "f.html"),
    ('<img src="{}#view">', "s.svg"),
    ('<img srcset="{}#view 2x">', "s2.svg"),
    ('<table background="{}#x"><tr><td>x</td></tr></table>', "t.gif"),
    ('<link rel="icon" href="{}#dark">', "i.svg"),
]
FORMS = ["{}", "/sub/{}", ORIGIN + "/sub/{}", REPLAY + "/" + ORIGIN + "/sub/{}", "../sub/{}"]


@pytest.mark.parametrize("form", FORMS)
def test_every_place_in_every_form(tmp_path, form):
    body = "".join(tag.format(form.format(name)) for tag, name in PLACES if "frame" not in tag)
    site = {ORIGIN + "/sub/": page(body), **{ORIGIN + "/sub/" + name: b"x" for _, name in PLACES}}
    crawl = Crawl(site, tmp_path, url=ORIGIN + "/sub/")
    wanted = {name for tag, name in PLACES if "frame" not in tag}
    assert {url.rpartition("/")[2] for url in crawl.originals[1:]} == wanted
    # Once each: the second look at an attribute would ask for sub/sub/.
    assert len(crawl.originals) == len(wanted) + 1
    html = crawl["sub/index.html"]
    for tag, name in PLACES:
        if "frame" not in tag:
            attribute = re.search(r'[\w:-]+="[^"]*\{\}[^"]*"', tag)[0].format(name)
            assert attribute.replace(";", "") in html


@pytest.mark.parametrize("form", FORMS)
def test_a_frame_keeps_its_fragment(tmp_path, form):
    body = f'<html><frameset><frame src="{form.format("f.html")}#part"></frameset></html>'
    crawl = Crawl({ORIGIN + "/sub/": body}, tmp_path, url=ORIGIN + "/sub/")
    assert 'src="f.html#part"' in crawl["sub/index.html"] and crawl.originals[1] == ORIGIN + "/sub/f.html"


def test_the_link_follows_a_file_stored_under_another_name(tmp_path):
    body = '<img data-src=".thumbs/a.png"><video poster="p.jpg?id=3"></video>'
    crawl = Crawl({ORIGIN + "/": page(body), ORIGIN + "/.thumbs/a.png": b"x", ORIGIN + "/p.jpg?id=3": b"x"}, tmp_path)
    soup = BeautifulSoup(crawl["index.html"], "lxml")
    for reference in (soup.img["data-src"], soup.video["poster"]):
        assert (tmp_path / reference.partition("?")[0]).is_file()


@pytest.mark.parametrize(
    "tag",
    [
        '<div data-background="dark"></div>',
        '<img data-original="12.5">',
        '<img data-src="{{ item.image }}">',
        '<img data-src="/img/{size}.png">',
        '<object data=""></object>',
        '<param name="wmode" value="opaque.gif"/>',
        '<input type="text" value="a.gif"/>',
        '<map><area href="#a"/></map>',
        '<a data-href="#b">x</a>',
    ],
)
def test_what_is_no_reference_stays(tmp_path, tag):
    crawl = Crawl({ORIGIN + "/": page(tag)}, tmp_path)
    assert crawl.originals == [ORIGIN + "/"]
    assert BeautifulSoup(tag, "lxml").body.decode_contents() in crawl["index.html"]


def test_a_form_is_not_sent(tmp_path):
    body = '<form action="search.php"><button formaction="/buy">b</button></form>'
    crawl = Crawl({ORIGIN + "/": page(body)}, tmp_path)
    assert crawl.originals == [ORIGIN + "/"]


@pytest.mark.parametrize(
    "body", [f"<style>@import url({FONT_CSS});</style>", f"""<div style="background:url('{FONT_CSS}')"></div>"""]
)
def test_google_fonts_named_in_the_page_are_saved(tmp_path, body):
    crawl = Crawl({ORIGIN + "/": page(body), FONT_CSS: "a{}"}, tmp_path)
    link = re.search(r"url\(([^)]*)\)", crawl["index.html"])[1]
    assert (tmp_path / link).read_text() == "a{}"


@pytest.mark.parametrize("rel", ["StyleSheet", "STYLESHEET", "alternate StyleSheet"])
def test_rel_stylesheet_in_any_letter_case(tmp_path, rel):
    head = f'<link rel="{rel}" href="/style.php"><link rel="{rel}" href="{FONT_CSS}">'
    crawl = Crawl({ORIGIN + "/": page("", head), ORIGIN + "/style.php": "a{}", FONT_CSS: "b{}"}, tmp_path)
    assert crawl["style.php.css"] == "a{}"
    assert 'href="style.php.css"' in crawl["index.html"] and "fonts.googleapis.com/css-" in crawl["index.html"]
