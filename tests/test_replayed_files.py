"""Saved scripts, stylesheets and drawings hold the site's own text, not what replay puts around it."""

from pathlib import Path

import pytest

from tests.fake_wayback import ORIGIN, make, page

# As https://s.w.org/wp-content/themes/pub/wporg/js/skip-link-focus-fix.js (GPL) replayed on 2026-12-27.
WRAPPED = (Path(__file__).parent / "data" / "wayback_wrapped.js").read_text(encoding="utf-8")
NOTICE = WRAPPED[WRAPPED.index("\n/*\n     FILE ARCHIVED ON") :]
HEADER = WRAPPED[: WRAPPED.index("/**")]


def saved(tmp_path, name, body, tag='<script src="{}"></script>'):
    make({ORIGIN + "/": page(tag.format(name)), f"{ORIGIN}/{name}": body}, tmp_path, minify_js=False)[0].download()
    return (tmp_path / name).read_bytes().decode()


class TestScripts:
    def test_the_recorded_file_is_the_site_s_own_again(self, tmp_path):
        js = saved(tmp_path, "a.js", WRAPPED)
        assert js.startswith("/**\n * File skip-link-focus-fix.js.") and js.endswith("\t}\n})();\n")
        assert "WB" not in js and "ARCHIVE" not in js

    def test_exactly_the_wrapper_goes(self, tmp_path):
        own = "const a = {\n  b: 1\n}\n// }"
        assert saved(tmp_path, "a.js", HEADER + own + "\n}\n" + NOTICE) == own

    @pytest.mark.parametrize(
        "body",
        [
            "let window = 1;\n{\n  a()\n}\n",
            "/*\n     FILE ARCHIVED ON a tape */\nrun();\n}\n",
            HEADER + "run();",
            "",
        ],
    )
    def test_a_file_without_both_ends_is_left_alone(self, tmp_path, body):
        assert make({}, tmp_path)[0]._strip_wayback_wrapper(body) == body

    def test_a_script_rewritten_to_need_the_wrapper_keeps_it(self, tmp_path):
        js = saved(tmp_path, "a.js", HEADER + "top.__WB_pmw(self).postMessage(1);\n}\n" + NOTICE)
        assert js == HEADER + "top.__WB_pmw(self).postMessage(1);\n}\n"


def test_a_stylesheet_loses_the_notice(tmp_path):
    css = saved(tmp_path, "a.css", "p{color:red}" + NOTICE, '<link rel="stylesheet" href="{}">')
    assert css == "p{color:red}"


class TestDrawings:
    XML = b'<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
    SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>a()</script><path d="M0 0"/></svg>'
    ADDED = b"<script>window.RufflePlayer=1;</script>\n<!-- End Wayback Rewrite JS Include -->\n"

    @pytest.mark.parametrize("added", [ADDED, b""])
    def test_a_drawing_starts_with_its_own_root(self, tmp_path, added):
        svg = saved(tmp_path, "bird.svg", self.XML + added + self.SVG, '<img src="{}">')
        assert svg.encode() == self.XML + self.SVG
