"""Each font is asked for once, and a broken one leaves every rule that names it."""

import re

import pytest

from tests.fake_wayback import FONT_FILE, ORIGIN, Crawl, make, page
from wayback_archive.downloader import WaybackDownloader

BROKEN = b"<!DOCTYPE html><html><body>404</body></html>"


def crawl(out, css, fonts, block=False, **options):
    """The saved CSS and the crawl, with the rule in s.css or in a <style> block."""
    start = page("", f"<style>{css}</style>" if block else '<link rel="stylesheet" href="s.css">')
    site = {ORIGIN + "/": start, ORIGIN + "/s.css": css, **{ORIGIN + "/" + n: b for n, b in fonts.items()}}
    r = Crawl(site, out, **options)
    saved = re.search("<style>(.*)</style>", r["index.html"])[1] if block else r["s.css"]
    return saved, r


@pytest.mark.parametrize("block", [False, True])
def test_twenty_fonts_cost_twenty_requests(out, block):
    fonts = {f"f{n}.woff": b"wOFF%d" % n for n in range(20)}
    _, r = crawl(out, "".join(f"@font-face{{src:url({name})}}" for name in fonts), fonts, block)
    assert len([u for u in r.urls if "/f" in u.rsplit("com", 1)[1]]) == 20
    assert all((out / name).read_bytes() == body for name, body in fonts.items())
    assert f"Saved: 1 page and {20 if block else 21} other files, " in r.out and not r.downloader._font_bodies


@pytest.mark.parametrize("block", [False, True])
def test_max_files_counts_the_probes(out, block):
    css = "".join(f"@font-face{{src:url(f{n}.woff)}}" for n in range(20))
    start = "</style><style>".join([css, css.replace("url(f", "url(g")]) if block else css
    _, r = crawl(out, start, {}, block, max_files=2)
    assert len({u.rsplit("/", 1)[1] for u in r.urls}) == 2


@pytest.mark.parametrize("block", [False, True])
def test_a_broken_font_with_a_query_leaves_the_rule(out, block):
    css = "@font-face{src:url(a.woff2?v=4.7),url(a.ttf?x=4)}"
    saved, r = crawl(out, css, {"a.woff2?v=4.7": BROKEN, "a.ttf?x=4": b"ttf"}, block)
    assert re.fullmatch(r"@font-face\{src:url\(a__q[0-9a-f]{10}\.ttf\?x=4\)\}", saved)
    assert "Corrupted fonts detected and removed: 1\n" in r.out


@pytest.mark.parametrize("block", [False, True])
def test_a_dropped_format_is_not_asked_for(out, block):
    css = "@font-face{src:url(a.eot);src:url(a.eot?#iefix),url(a.woff),url(a.svg#a)}"
    saved, r = crawl(out, css, {"a.woff": b"wOFF"}, block)
    assert saved == "@font-face{src:url(a.woff)}"
    assert not [u for u in r.urls if ".eot" in u or ".svg" in u]


def test_a_comment_does_not_leave_an_empty_entry(out):
    d, _ = make({}, out)
    css = (
        "@font-face{src:url('w.eot'); /* IE9 */ src:url('w.woff2') format('woff2'), /* new */\n"
        "url('w.ttf') format('truetype'), /* Safari */ url('w.svg') format('svg'); /* old iOS */}"
    )
    cleaned = d._remove_legacy_font_formats_from_css(css)
    assert (
        re.sub(r"\s+", "", cleaned) == "@font-face{src:url('w.woff2')format('woff2'),url('w.ttf')format('truetype');}"
    )
    d.corrupted_fonts.add(ORIGIN + "/w.ttf")
    css = "@font-face{src:url(w.woff),/* x */url(w.ttf)/* y */;}"
    assert d._remove_corrupted_fonts_from_css(css, ORIGIN + "/s.css") == "@font-face{src:url(w.woff);}"
    kept = "@font-face{src:url(k.woff) /* mine */}"
    assert d._remove_corrupted_fonts_from_css(kept, ORIGIN + "/s.css") == kept
    assert d._remove_legacy_font_formats_from_css(kept) == kept


def test_a_font_of_another_site_is_not_probed(out):
    font = "http://other.test/a.woff"
    start = page("", '<link rel="stylesheet" href="s.css">')
    site = {ORIGIN + "/": start, ORIGIN + "/s.css": f"@font-face{{src:url({font})}}", font: b"<html>gone"}
    r = Crawl(site, out)
    assert r.originals == [ORIGIN + "/", ORIGIN + "/s.css", font]
    assert r["s.css"] == f"@font-face{{src:url({font})}}" and "Corrupted fonts" not in r.out


def test_a_google_font_named_in_a_page_is_saved(out):
    r = Crawl({ORIGIN + "/": page("", f"<style>@font-face{{src:url({FONT_FILE})}}</style>"), FONT_FILE: b"wOF2"}, out)
    assert (out / "fonts.gstatic.com/s/r.woff2").read_bytes() == b"wOF2" and r.originals.count(FONT_FILE) == 1


def test_a_refused_font_ends_the_probes_of_the_whole_page(out):
    style = "".join(f"<style>@font-face{{src:url(f{n}.woff)}}</style>" for n in range(4))
    r = Crawl({ORIGIN + "/": page("", style), **{f"{ORIGIN}/f{n}.woff": (429, b"", {}) for n in range(4)}}, out)
    assert [k["timeout"] for u, k in r.raw if "woff" in u].count(5) == 1


def test_kept_fonts_have_a_size_limit(out):
    fonts = {f"f{n}.woff": b"wOFF" * 10 for n in range(3)}
    d, seen = make({ORIGIN + "/" + n: b for n, b in fonts.items()}, out)
    d.MAX_KEPT_FONT_BYTES = 85
    d._localize_css("".join(f"@font-face{{src:url({n})}}" for n in fonts), ORIGIN + "/s.css", ORIGIN + "/s.css")
    assert len(seen) == 3 and len(d._font_bodies) == 2
    assert all(d.download_file(ORIGIN + "/" + n) == b for n, b in fonts.items()) and len(seen) == 4


@pytest.mark.parametrize(
    "answer, count, reason",
    [
        ((404, b"not archived", {}), 1, "no usable capture (HTTP 404)"),
        ((403, b"blocked", {}), 1, "HTTP 403"),
        ((404, b"gone", {"memento-datetime": "date"}), 2, "no usable capture (archived HTTP 404)"),
        ((403, b"no", {"memento-datetime": "date"}), 2, "no usable capture (archived HTTP 403)"),
        ((302, b"", {"Location": "https://web.archive.org/save/x"}), 1, "/save/x"),
        ((200, b"", {}), 1, ""),
    ],
)
def test_a_font_that_is_not_there_is_asked_for_once(tmp_path, answer, count, reason):
    font = ORIGIN + "/f.woff"
    site = {
        ORIGIN + "/": page("", "<style>@font-face{src:url(/f.woff)}</style>"),
        font: answer,
        WaybackDownloader.CDX_URL: b"[]",
    }
    run = Crawl(site, tmp_path)
    assert run.originals.count(font) == 1 and len(run.urls) == 1 + count
    assert reason in run.out
