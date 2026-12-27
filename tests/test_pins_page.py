import io

import pytest

from tests.fake_wayback import EOT, FONT_CSS, ORIGIN, REPLAY, Crawl, make, page, saved_html
from wayback_archive.downloader import WaybackDownloader


def test_replay_script(out):
    assert "script" not in saved_html(out, '<script src="/_static/js/wombat.js"></script>')


def test_ruffle_script(out):
    assert "script" not in saved_html(out, "<script>RufflePlayer.config={x:'archive.org'}</script>")


def test_archive_comment(out):
    assert "<!--" not in saved_html(out, "<!-- FILE ARCHIVED ON 01:02 -->").split("html>", 1)[1]


STUB = "<script>window.Static = window.Static || {}; window.Static.SQUARESPACE_CONTEXT = window.Static.SQUARESPACE_CONTEXT || { showAnnouncementBar: false };</script>"


def test_squarespace_stub(out):
    assert STUB + "<script>Static.x</script>" in saved_html(out, "<script>Static.x</script>")


def test_cookie_banner(out):
    assert "gtag" in saved_html(out, "<script>/*cookieyes*/gtag('config','x')</script>")


@pytest.mark.parametrize(
    "tag",
    [
        pytest.param('<script src="https://x.org/urchin.js"></script>'),
        pytest.param("<script>_gaq.push([1])</script>"),
        pytest.param('<script src="https://www.facebook.com/tr/?id=1"></script>'),
    ],
)
def test_tracker(out, tag):
    assert "<body></body>" in saved_html(out, tag)


def test_icon_link(out):
    assert 'href="http://o.com/"' in saved_html(
        out, '<ul class="Icons-Group"><li><a href="http://o.com/">x</a></li></ul>'
    )


def test_button_link(out):
    assert 'href="http://o.com/"' in saved_html(out, '<a class="btn" href="http://o.com/">x</a>')


def test_mail_link(out):
    assert '<a href="#">m</a>' in saved_html(out, '<a href="mailto:a@b.c">m</a>')


def test_anchor_removal_priority(out):
    assert "<body></body>" in saved_html(
        out,
        '<a href="http://o.com/">x</a>',
        remove_external_links_remove_anchors=True,
        remove_external_links_keep_anchors=True,
    )


X = "http://o.com/z"

X2 = "http://o.com/z;j=1"


@pytest.mark.parametrize(
    "body,head,opt",
    [
        ("<a href='@'>x</a>", "", {"remove_external_links_keep_anchors": False}),
        ("<img src='@'>", "", {}),
        ("<script src='@'></script>", "", {}),
        ("<iframe src='@'></iframe>", "", {}),
        ("<table background='@'></table>", "", {}),
        ("", "<link rel='icon' href='@'>", {}),
        ("", "<link rel='stylesheet' href='@'>", {}),
        ("<img alt='@'>", "", {}),
        ("<a class='btn' href='@'>x</a>", "", {}),
        ("<p class='icons-group'><a href='@'>x</a></p>", "", {}),
    ],
)
def test_unwrap_replay_url(out, body, head, opt):
    for u in (X,) if "alt" in body else (X, X2):
        h = saved_html(out, body.replace("@", f"{REPLAY}/{u}"), head.replace("@", f"{REPLAY}/{u}"), **opt)
        assert f'"{u}"' in h and "/web/" not in h


def test_wrapped_contact(out):
    assert '"mailto:a@b.c;d@e.f"' in saved_html(
        out, f'<a href="{REPLAY}/mailto:a@b.c;d@e.f">x</a>', remove_clickable_contacts=False
    )
    assert '"mailto:a@b.c"' in saved_html(
        out, f'<a href="{REPLAY}/mailto:a@b.c">x</a>', remove_clickable_contacts=False
    )


def test_absolute_original_link(out):
    assert f'<a href="{ORIGIN}/b">' in saved_html(
        out, '<a href="b">x</a>', make_internal_links_relative=False, make_non_www=False
    )


def test_absolute_image(out):
    assert f'<img src="{ORIGIN}/i.png"/>' in saved_html(out, '<img src="i.png">', make_internal_links_relative=False)


def test_refresh_target(out):
    assert 'content="5; url=n.html"' in saved_html(out, "", '<meta http-equiv="refresh" content="5;url=/n">')


def test_font_link_without_relative_mode(out):
    assert 'href="fonts.googleapis.com/css-5d17e8e1.css"' in saved_html(
        out, "", f'<link rel="stylesheet" href="{FONT_CSS}">', make_internal_links_relative=False
    )


def test_stylesheet_font_sources(out):
    assert (
        Crawl(
            {
                ORIGIN + "/": page("", '<link rel="stylesheet" href="s.css">'),
                ORIGIN + "/s.css": EOT.encode(),
                ORIGIN + "/f.eot": b"e",
                ORIGIN + "/f.woff": b"w",
            },
            out,
        )["s.css"]
        == '@font-face{src:url(f.woff) format("woff")}'
    )


def test_script_text(out):
    assert (
        Crawl(
            {ORIGIN + "/": page('<script src="a.js"></script>'), ORIGIN + "/a.js": b'x="http://example.com/i.png"'}, out
        )["a.js"]
        == 'x="http://example.com/i.png"'
    )


def test_jpeg_quality(out):
    from PIL import Image

    original = io.BytesIO()
    Image.effect_noise((64, 64), 80).convert("RGB").save(original, "JPEG", quality=98)
    c = original.getvalue()
    o = io.BytesIO()
    Image.open(io.BytesIO(c)).save(o, "JPEG", optimize=True, quality=85)
    assert make({}, out, optimize_images=True)[0]._optimize_image(c) == o.getvalue() and len(o.getvalue()) < len(c)


def test_image_formats(out, monkeypatch):
    seen = []
    monkeypatch.setattr(WaybackDownloader, "_optimize_image", lambda s, c, f: (seen.append(f), c)[1])
    Crawl(
        {
            ORIGIN + "/": page("".join(f'<img src="i.{e}">' for e in ("jpg", "png", "gif", "webp", "ico"))),
            **{f"{ORIGIN}/i.{e}": b"x" for e in ("jpg", "png", "gif", "webp", "ico")},
        },
        out,
        optimize_images=True,
    )
    assert seen[:3] == ["JPEG", "PNG", "GIF"]


def test_inline_script_whitespace(out):
    assert "var  a = 1 ;" in saved_html(out, "<script>var  a = 1 ;</script>", optimize_html=True)


def test_header_charset(out):
    assert (
        "Б"
        in Crawl(
            {
                ORIGIN + "/": (
                    200,
                    '<!DOCTYPE html><html><head><meta charset="iso-8859-5"></head><body>Б</body></html>'.encode(
                        "cp1251"
                    ),
                    {"Content-Type": "text/html; charset=windows-1251"},
                )
            },
            out,
        )["index.html"]
    )


def test_utf16_bom(out):
    h = Crawl({ORIGIN + "/": "<html><body>é</body></html>".encode("utf-16")}, out)["index.html"]
    assert "<body>é</body>" in h and "\x00" not in h


def test_xml_feed(out):
    x = b"<?xml version='1.0'?><rss><link>/x</link></rss>"
    assert (
        Crawl({ORIGIN + "/": page("", '<link rel="alternate" href="/feed/">'), ORIGIN + "/feed/": x}, out)[
            "feed/index.html"
        ]
        == x.decode()
    )
