import pytest

from tests.fake_wayback import ORIGIN, THROTTLED, make, page


def test_missing_page_resets_the_refusal_count(out):
    urls = [f"{ORIGIN}/p{i}.html" for i in range(6)]
    site = {url: THROTTLED for url in urls}
    site[urls[4]] = (404, b"", {})
    site[ORIGIN + "/"] = page("".join(f'<a href="{url}">x</a>' for url in urls))
    downloader, seen = make(site, out)
    downloader.download()
    assert any(url.endswith("/p5.html") for url, _ in seen)


def test_failed_css_rewrite_keeps_original_bytes(out, monkeypatch):
    def fail(*args):
        raise ValueError("bad stylesheet")

    css = b"body { color: red }"
    downloader, _ = make({ORIGIN + "/": page("", '<link rel="stylesheet" href="/s.css">'), ORIGIN + "/s.css": css}, out)
    monkeypatch.setattr(downloader, "_rewrite_css_urls", fail)
    downloader.download()
    assert (out / "s.css").read_bytes() == css


def test_resume_removes_known_bad_font_from_inline_style(out):
    face = "@font-face{font-family:x;src:url(/f/a.woff),url(/f/b.ttf)}"
    site = {
        ORIGIN + "/": page('<a href="/b.html">b</a>', '<link rel="stylesheet" href="/s.css">'),
        ORIGIN + "/s.css": face,
        ORIGIN + "/f/a.woff": page("x" * 50),
        ORIGIN + "/f/b.ttf": b"\x00\x01\x00\x00ok",
        ORIGIN + "/b.html": page('<a href="/c.html">c</a>'),
        ORIGIN + "/c.html": KeyboardInterrupt(),
    }
    downloader, _ = make(site, out)
    with pytest.raises(KeyboardInterrupt):
        downloader.download()
    site[ORIGIN + "/c.html"] = page("", f"<style>{face}</style>")
    resumed, seen = make(site, out)
    resumed.download()
    assert not any(url.endswith("/s.css") for url, _ in seen)
    html = (out / "c.html").read_text()
    assert "a.woff" not in html and "b.ttf" in html
