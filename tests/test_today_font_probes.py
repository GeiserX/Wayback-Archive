"""A font is checked once, with a short wait, and nothing outside @font-face is."""

from tests.fake_wayback import EOT, ORIGIN, Crawl, page, saved_html


def test_font_probes(out):
    r = Crawl(
        {
            ORIGIN + "/": page("", '<link rel="stylesheet" href="s.css">'),
            ORIGIN + "/s.css": b"@font-face{src:url(/f.woff)} a{background:url(/g.svg)}",
            ORIGIN + "/f.woff": b"w",
            ORIGIN + "/g.svg": b"<svg/>",
        },
        out,
    )
    assert [(u.split("com")[-1], k["timeout"]) for u, k in r.raw if u.endswith(("woff", "svg"))] == [
        ("/f.woff", 5),
        ("/g.svg", 15),
    ]


def test_inline_font_sources(out):
    assert '@font-face{src:url(f.woff) format("woff")}' in saved_html(out, "", f"<style>{EOT}</style>")
