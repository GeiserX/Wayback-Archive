import sys

import pytest

from tests.fake_wayback import BANNER, CDN, FONT_CSS, FONT_FILE, INDENT, ORIGIN, TS, Crawl, make, page, progress_crawl
from wayback_archive.downloader import WaybackDownloader


@pytest.mark.parametrize(
    "text",
    [
        BANNER + "Wayback-Archive Downloader" + BANNER,
        f"\nStarting URL: {ORIGIN}/\nOutput directory: ",
        "\n⚠️  TEST MODE: Limited to 40 files\n",
        f"\n[1 (limit: 40)] Downloading HTML: {ORIGIN}/\n",
        f"\n{INDENT}Queue: 7 files remaining\n",
        f"\n{INDENT}✓ Downloaded (0.3 KB)\n",
        f"\n{INDENT}✓ Downloaded (1.0 MB)\n",
        f"\n{INDENT}Processing HTML and extracting links...\n",
        f"\n{INDENT}Found 8 new links to download\n",
        f"\n{INDENT}Processing CSS and extracting resources...\n",
        f"\n{INDENT}Found 1 resources in CSS\n",
        f"\n{INDENT}Processing JavaScript and extracting URLs...\n",
        f"\n{INDENT}Found 1 URLs in JavaScript\n",
        f"\n{INDENT}⚠️  Failed: got an HTML page instead of the file\n",
        f"\n{INDENT}📥 Queued Google Font file for download: {FONT_FILE}...\n",
        f"\n{INDENT}📥 Queued Google Fonts CSS for download: {FONT_CSS}...\n",
        f"\n{INDENT}🔄 Wayback failed, trying CDN: {CDN}...\n",
        f"\n{INDENT}✓ Downloaded from CDN (live fallback)\n",
        f"\n{INDENT}jQuery version unknown or not on code.jquery.com; substituting 3.7.1\n",
        f"\n{INDENT}⚠️  File is larger than 512 MiB, skipped\n",
        f"\n{INDENT}⚠️  Detected corrupted font in CSS: f.woff\n",
        f"\n{INDENT}⚠️  Font file is corrupted (HTML error page) - will be removed from CSS\n",
        "\nCorrupted fonts detected and removed: 1\n",
        f"\nFailed URLs:\n  {ORIGIN}/",
    ],
)
def test_progress_line(out, text):
    assert text in progress_crawl(out).out


def test_limit_notice(out):
    assert (
        f"{BANNER}⚠️  Reached MAX_FILES limit (1) - stopping download{BANNER}"
        in Crawl({ORIGIN + "/": page('<a href="/b">x</a>')}, out, max_files=1).out
    )


def capture(out, rows, good, n=1, bad=(403, b"no", {"memento-datetime": "x"})):
    url = ORIGIN + "/"
    site = {url: bad, ("20190101000000", url): good, WaybackDownloader.CDX_URL: rows}
    if n > 1:
        site[url] = page("".join(f'<img src="{i}.png">' for i in range(n)))
        site.update({f"{ORIGIN}/{i}.png": bad for i in range(n)})
    return Crawl(site, out)


def cdx_requests(crawl):
    return [kwargs for url, kwargs in crawl.raw if url == WaybackDownloader.CDX_URL]


ROWS = b'[["timestamp"],["20190101000000"]]'


def test_nearest_capture_query(out):
    c = capture(out, ROWS, page("ok"))
    assert (
        f"{INDENT}⚠️  Capture is archived HTTP 403; looking for the nearest good one\n" in c.out
        and f"{INDENT}Requested capture is archived HTTP 403; using nearest good capture 20190101000000\n" in c.out
    )
    assert cdx_requests(c) == [
        {
            "params": {
                "url": ORIGIN + "/",
                "output": "json",
                "fl": "timestamp",
                "filter": "statuscode:200",
                "closest": TS,
                "sort": "closest",
                "limit": "5",
            },
            "timeout": 30,
            "allow_redirects": False,
        }
    ]


def test_unusable_alternative(out):
    assert f"{INDENT}⚠️  The capture at 20190101000000 is not usable either\n" in capture(out, ROWS, (404, b"", {})).out


def test_cdx_failure_limit(out):
    c = capture(out, (503, b"", {}), b"", n=5)
    assert (
        f"{INDENT}⚠️  The Wayback CDX index is not answering; no more capture lookups this run\n" in c.out
        and len(cdx_requests(c)) == 3
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"<html><title>Attention Required! | Cloudflare</title><body>"),
        pytest.param(b"<html><body>" + b" " * 9000 + b"<title>Just a moment...</title>"),
    ],
)
def test_challenge(out, body):
    assert "Capture is Cloudflare challenge page;" in capture(out, ROWS, page("ok"), bad=(200, body, {})).out


def boom(*a, **k):
    raise ValueError("boom")


def test_processing_and_save_errors(out, monkeypatch, capsys):
    monkeypatch.setattr(WaybackDownloader, "_process_html", boom)
    monkeypatch.setattr(WaybackDownloader, "_write_file", boom)
    r = Crawl({ORIGIN + "/": page("")}, out)
    assert (
        f"\nError processing HTML for {ORIGIN}/: boom\nError saving file {out / 'index.html'}: boom\n" in r.out
        and "Traceback" in capsys.readouterr().err
    )


def test_html_write_error(out, monkeypatch):
    monkeypatch.setattr(WaybackDownloader, "_write_file", boom)
    assert f"\nError saving HTML to {out / 'index.html'}: boom\n" in Crawl({ORIGIN + "/": page("")}, out).out


def patched_write(monkeypatch, end):
    real = WaybackDownloader._write_file
    monkeypatch.setattr(
        WaybackDownloader, "_write_file", lambda s, p, *a: boom() if str(p).endswith(end) else real(s, p, *a)
    )


def test_css_write_error(out, monkeypatch):
    patched_write(monkeypatch, ".css")
    assert (
        f"\nError saving CSS to {out / 's.css'}: boom\n"
        in Crawl({ORIGIN + "/": page("", '<link rel="stylesheet" href="s.css">'), ORIGIN + "/s.css": b"a{}"}, out).out
    )


def test_css_processing_fallback(out, monkeypatch):
    monkeypatch.setattr(WaybackDownloader, "_rewrite_css_urls", boom)
    r = Crawl({ORIGIN + "/": page("", '<link rel="stylesheet" href="s.css">'), ORIGIN + "/s.css": b"a{ }"}, out)
    assert f"\nWarning: Error processing CSS for {ORIGIN}/s.css: boom\n" in r.out and r["s.css"] == "a{ }"


def test_image_write_error(out, monkeypatch):
    patched_write(monkeypatch, ".png")
    assert (
        f"\nError processing {ORIGIN}/i.png: boom\n"
        in Crawl({ORIGIN + "/": page('<img src="i.png">'), ORIGIN + "/i.png": b"x"}, out).out
    )


def test_missing_start_page(out):
    r = Crawl({}, out)
    assert "Total files processed" not in r.out and isinstance(r.err, RuntimeError)


def test_optimization_fallback(out, monkeypatch, capsys):
    for n in ("rjsmin", "rcssmin", "minify_html"):
        monkeypatch.setitem(sys.modules, n, None)
    d, _ = make({}, out, minify_js=True, minify_css=True, optimize_html=True, optimize_images=True)
    assert (d._minify_js("a"), d._minify_css("b"), d._optimize_html("c"), d._optimize_image(b"d")) == (
        "a",
        "b",
        "c",
        b"d",
    )
    assert [x.split(":")[0] for x in capsys.readouterr().out.splitlines()] == [
        "Error minifying JS",
        "Error minifying CSS",
        "Error optimizing HTML",
        "Error optimizing image",
    ]
