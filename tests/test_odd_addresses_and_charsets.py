"""File types of odd addresses, WWW in capitals, and a charset with a space."""

from pathlib import Path

from tests.fake_archive import SITE, START, FakeArchive, html
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader


def _run(tmp_path: Path, pages: dict[str, bytes], **options) -> tuple[Path, list[str]]:
    out = tmp_path / "out"
    cfg = Config(wayback_url=START, output_dir=str(out), request_delay=0, **options)
    dl = WaybackDownloader(cfg)
    archive = FakeArchive(pages)
    dl.session.get_adapter = lambda url: archive
    dl.download()
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() and not p.name.startswith("."))
    return out, files


def test_other_host_dir_with_query_saved_as_html_and_css_unprocessed(tmp_path: Path):
    """External stylesheet/image at a trailing-slash URL with a query gets .html
    from _cdn_path, skipping CSS processing and picture extension renaming."""
    pages = {
        SITE: html(
            '<link rel="stylesheet" href="https://cdn.other.com/theme/?name=dark">'
            '<img src="https://cdn.other.com/avatar/?id=42">'
            "<p>Hello</p>"
        ),
        "https://cdn.other.com/theme/?name=dark": b"body { background: url(bg.png); color: red; }",
        "https://cdn.other.com/theme/bg.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 20,
        "https://cdn.other.com/avatar/?id=42": b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>',
    }
    out, files = _run(tmp_path, pages)
    # Expected: stylesheet saved as .css, its bg.png downloaded, avatar saved as .svg.
    assert any(f.startswith("cdn.other.com/theme/") and f.endswith(".css") for f in files), f"Got files: {files}"
    assert "cdn.other.com/theme/bg.png" in files, f"Got files: {files}"
    assert any(f.startswith("cdn.other.com/avatar/") and f.endswith(".svg") for f in files), f"Got files: {files}"


def test_uppercase_www_with_make_www_creates_broken_link(tmp_path: Path):
    """With --make-www, an internal link using uppercase WWW. becomes
    www.WWW.<domain> and points to a nonexistent host folder while the file
    is saved at the root."""
    pages = {
        SITE: html('<a href="http://WWW.VICTIM.EXAMPLE/about">About</a><img src="http://WWW.VICTIM.EXAMPLE/logo.png">'),
        "http://WWW.VICTIM.EXAMPLE/about": html("<p>About page</p>"),
        "http://WWW.VICTIM.EXAMPLE/logo.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 20,
    }
    out, files = _run(tmp_path, pages, make_www=True)
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "about.html" in files and "logo.png" in files
    assert 'href="about.html"' in index, f"Got index.html: {index}"
    assert 'src="logo.png"' in index, f"Got index.html: {index}"


def test_meta_charset_with_space_before_equals_not_rewritten_to_utf8(tmp_path: Path):
    """A page with <meta http-equiv="Content-Type" content="text/html; charset = windows-1251">
    is decoded and saved as UTF-8, but keeps charset = windows-1251 so browsers show mojibake."""
    raw = (
        b"<!DOCTYPE html><html><head>"
        b'<meta http-equiv="Content-Type" content="text/html; charset = windows-1251">'
        b"</head><body><p>" + "Привет".encode("cp1251") + b"</p></body></html>"
    )
    out, _ = _run(tmp_path, {SITE: raw})
    saved_html = (out / "index.html").read_text(encoding="utf-8")
    assert "Привет" in saved_html
    assert "windows-1251" not in saved_html.lower(), f"Got index.html: {saved_html}"


def test_extensionless_favicon_saved_as_html_under_single_page(tmp_path: Path):
    """With --single-page (or --stay-in-path), an extensionless <link rel="icon">
    is tagged kind='media', preventing picture extension detection (.png/.ico/.svg)."""
    pages = {
        SITE: html('<link rel="icon" href="/favicon"><p>Hi</p>'),
        SITE + "favicon": b"\x89PNG\r\n\x1a\n" + b"\x00" * 20,
    }
    out, files = _run(tmp_path, pages, single_page=True)
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "favicon.png" in files, f"Got files: {files}, index: {index}"
    assert 'href="favicon.png"' in index, f"Got index: {index}"


def test_other_charset_spellings_stay_one_tag(tmp_path: Path):
    for number, spelling in enumerate(("charset=windows-1251", "charset= windows-1251", "charset  =windows-1251; x=1")):
        raw = f'<html><head><meta http-equiv="Content-Type" content="text/html; {spelling}"></head><body>Привет</body></html>'
        out, _ = _run(tmp_path / str(number), {SITE: raw.encode("cp1251")})
        saved = (out / "index.html").read_text(encoding="utf-8")
        assert "Привет" in saved and "1251" not in saved and saved.lower().count("<meta") == 1


def test_a_picture_at_the_root_of_another_host_has_its_type(tmp_path: Path):
    pages = {
        SITE: html('<img src="https://cdn.other.com/?id=1">'),
        "https://cdn.other.com/?id=1": b"\x89PNG\r\n\x1a\n" + b"\0" * 20,
    }
    out, files = _run(tmp_path, pages)
    (picture,) = [f for f in files if f.startswith("cdn.other.com/")]
    assert picture.startswith("cdn.other.com/index__q") and picture.endswith(".png")
    assert picture in (out / "index.html").read_text(encoding="utf-8")


def test_capital_www_with_make_non_www(tmp_path: Path):
    pages = {SITE: html('<a href="http://WWW.VICTIM.EXAMPLE/about">About</a>')}
    out, _ = _run(tmp_path, pages, make_non_www=True, make_internal_links_relative=False, max_files=1)
    assert "www." not in (out / "index.html").read_text(encoding="utf-8").lower()


def test_only_the_declaration_of_the_charset_changes(tmp_path: Path):
    text = "Use charset = windows-1251 for this file"
    head = f'<meta charset="utf-8" name="description" content="{text}">'
    out, _ = _run(tmp_path, {SITE: f"<html><head>{head}</head><body>x</body></html>".encode()})
    assert text in (out / "index.html").read_text(encoding="utf-8")
