"""A relative url() in CSS keeps its query, and points at the file named after it."""

from tests.fake_wayback import ORIGIN, Crawl, page


def test_css_query(out):
    r = Crawl(
        {
            ORIGIN + "/": page("", '<link rel="stylesheet" href="s.css">'),
            ORIGIN + "/s.css": b"a{background:url(i.png?abc)}",
            ORIGIN + "/i.png?abc": b"x",
        },
        out,
    )
    assert r["s.css"] == "a{background:url(i__q072532a50f.png?abc)}" and (out / "i__q072532a50f.png").exists()
