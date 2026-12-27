"""Text that only looks like a reference: strings in CSS, comments in JavaScript."""

import pytest

from tests.fake_wayback import ORIGIN, Crawl, cpu_seconds, make, page

SHEET = ORIGIN + "/s.css"


@pytest.mark.parametrize(
    "rule",
    [
        'a:before{content:"url(x.png)"}',
        "a:before{content:'see url(/x.png) or @import \"/x.css\"'}",
        r'a:before{content:"\"url(/x.png)"}',
        'a[title="url(http://example.com/x.png)"]{color:red}',
    ],
)
def test_a_css_string_is_kept_and_not_asked_for(out, rule):
    css = f"/* it's */{rule}b{{background:url(/real.png)}}"
    r = Crawl(
        {ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'), SHEET: css, ORIGIN + "/real.png": b"x"}, out
    )
    assert r["s.css"] == css.replace("/real.png", "real.png")
    assert r.originals == [ORIGIN + "/", SHEET, ORIGIN + "/real.png"]


@pytest.mark.parametrize(
    "css",
    [
        'a{b:url("/x.png")}',
        "@import '/x.png';",
        'a{b:image-set("/x.png" 1x)}',
        "a{b:url(/x.png)}c{content:'",
        "a{b:url(data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'/>)}c{b:url('/x.png')}",
    ],
)
def test_a_string_that_is_a_reference_is_still_read(out, css):
    d, _ = make({}, out)
    assert d._extract_css_urls(css, SHEET) == [ORIGIN + "/x.png"]
    assert "url(x.png)" in d._rewrite_css_urls(css, SHEET, SHEET) or '@import "x.png"' in d._rewrite_css_urls(
        css, SHEET, SHEET
    )


@pytest.mark.parametrize(
    "code,want",
    [
        ('// fetch("/no.json")\nfetch("/yes.json")', ["/yes.json"]),
        ('/* it\'s old: fetch("/no.json") */ fetch("/yes.json")', ["/yes.json"]),
        ('a = "http://b.test"; fetch("/yes.json") // fetch("/no.json")', ["/yes.json"]),
        # These only look like a comment.
        ('a = "http://b.test"; fetch("/yes.json")', ["/yes.json"]),
        ("a = '// ' ; fetch(\"/yes.json\")", ["/yes.json"]),
        ('a = b.replace(/["\']\\/*/g, ""); fetch("/yes.json")', ["/yes.json"]),
        ('return /[/*"]/.test(a) ? fetch("/yes.json") : 0', ["/yes.json"]),
        ('accept = "image/*"; fetch("/yes.json"); x = "*/"', ["/yes.json"]),
        ('t = `// ${a}`; fetch("/yes.json")', ["/yes.json"]),
    ],
)
def test_a_request_in_a_comment_is_none(out, code, want):
    assert make({}, out)[0]._extract_js_urls(code, ORIGIN + "/") == [ORIGIN + path for path in want]


@pytest.mark.parametrize(
    "text", ['"', "'\\", "/*", "url(", "url( ' ", "@import ", "=/[", "=/a", "= ", "`", "//", "\"url('"]
)
def test_time_is_linear(out, text):
    d, _ = make({}, out)
    assert cpu_seconds(lambda: d._extract_css_urls(text * 100_000, SHEET)) < 5
    assert cpu_seconds(lambda: d._rewrite_css_urls(text * 100_000, SHEET, SHEET)) < 5
    assert cpu_seconds(lambda: d._extract_js_urls(text * 100_000, SHEET)) < 5
