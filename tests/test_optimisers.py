"""The optional optimisers change the size of a file, never what it does."""

import subprocess
import sys
from io import BytesIO

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from tests.fake_wayback import ORIGIN, Crawl, page


def crawl(out, path, body, **options):
    return Crawl({ORIGIN + "/": page(f'<a href="{path}">x</a>'), ORIGIN + path: body}, out, **options)


@pytest.mark.parametrize(
    "css, minified",
    [
        ("a { background: url('https://cdn.other.com/my photo.png') }", "url(https://cdn.other.com/my%20photo.png)"),
        ('a { background: url( "my photo.png" ) }', "my%20photo.png"),
        ("a { background: url(\"data:image/svg+xml;utf8,<svg a='1  2'>\") }", "<svg a='1  2'>"),
        ("a { background: url('b.png') ; }", "a{background:url(b.png)}"),
    ],
)
def test_minified_css_keeps_the_spaces_of_a_file_name(tmp_path, css, minified):
    saved = crawl(tmp_path, "/s.css", css.encode(), minify_css=True)["s.css"]
    assert minified in saved.replace("url('b.png')", "url(b.png)")


@pytest.mark.parametrize("arrow", ["=> /a  b/", "=>/a  b/", "=>\n/a  b/"])
def test_a_script_with_a_regex_after_an_arrow_is_left_alone(tmp_path, arrow):
    js = f"const f = x {arrow}.test(x);"
    assert crawl(tmp_path, "/s.js", js.encode(), minify_js=True)["s.js"] == js


def test_a_comment_after_an_arrow_is_still_minified(tmp_path):
    js = b"const f = x => // why\n  x + 1;"
    assert "why" not in crawl(tmp_path, "/s.js", js, minify_js=True)["s.js"]


@pytest.mark.parametrize("gamma", [1.0, 0.45455])
def test_an_optimized_png_keeps_its_gamma(tmp_path, gamma):
    info = PngInfo()
    info.add(b"gAMA", round(gamma * 100000).to_bytes(4, "big"))
    out = BytesIO()
    Image.new("RGB", (64, 64), "red").save(out, "PNG", pnginfo=info, compress_level=0)
    crawl(tmp_path, "/a.png", out.getvalue(), optimize_images=True)
    saved = tmp_path / "a.png"
    assert saved.stat().st_size < len(out.getvalue())
    assert Image.open(saved).info["gamma"] == pytest.approx(gamma)


@pytest.mark.parametrize("tags", ["<div>", "<noframes>" + "<div>"])
def test_deeply_nested_tags_do_not_end_the_process(tmp_path, tags):
    # In a process of its own: the failure is a segmentation fault.
    code = (
        "import sys; from pathlib import Path; from tests.fake_wayback import *\n"
        "c = Crawl({ORIGIN + '/': page(sys.argv[2] + '<div>' * 30000 + 'end')}, Path(sys.argv[1]), optimize_html=True)\n"
        "assert 'not minified' in c.out and 'end' in c['index.html']"
    )
    subprocess.run([sys.executable, "-c", code, str(tmp_path), tags], check=True, timeout=60)


def test_an_ordinary_page_is_still_minified(tmp_path):
    html = Crawl({ORIGIN + "/": page("<div>" * 50 + "<p>a</p>   <p>b</p>")}, tmp_path, optimize_html=True)["index.html"]
    assert "<p>a<p>b" in html
