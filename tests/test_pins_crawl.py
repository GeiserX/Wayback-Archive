import pytest

from tests.fake_wayback import ORIGIN, Crawl, make, page, saved_html


def test_different_port(out):
    assert "<body><a>p</a></body>" in saved_html(out, '<a href="http://example.com:8080/x">p</a>')


def test_table_header_background(out):
    Crawl({ORIGIN + "/": page('<table><tr><th background="b.gif">x</th></tr></table>'), ORIGIN + "/b.gif": b"x"}, out)
    assert (out / "b.gif").exists()


@pytest.mark.parametrize(
    "js,want",
    [
        pytest.param(
            'axios.get("/a.json"); $.ajax("/b"); x.load("/c"); axios.post("/d")', ["/a.json", "/b", "/c", "/d"]
        ),
        pytest.param('location.href = "/next"', ["/next"]),
        pytest.param('var o={url: "http://example.com/api"}', ["/api"]),
    ],
)
def test_script_urls(out, js, want):
    assert make({}, out)[0]._extract_js_urls(js, ORIGIN + "/a.js") == [ORIGIN + w for w in want]


def test_inline_fetch(out):
    assert Crawl({ORIGIN + "/": page('<script>fetch("/x.json")</script>')}, out).originals == [ORIGIN + "/"]


def test_form_target(out):
    assert Crawl({ORIGIN + "/": page('<form action="http://example.com/s"></form>')}, out).originals == [ORIGIN + "/"]


def test_twitter_image(out):
    assert 'content="t.jpg"' in saved_html(out, "", '<meta name="twitter:image" content="http://example.com/t.jpg">')


def test_citation_and_description(out):
    r = Crawl({ORIGIN + "/": page('<q cite="http://example.com/c">x</q><img longdesc="http://example.com/l">')}, out)
    assert 'cite="c.html"' in r["index.html"] and 'longdesc="l.html"' in r["index.html"]
