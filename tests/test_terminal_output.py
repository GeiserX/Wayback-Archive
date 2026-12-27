"""Nothing an archived page holds can act on the terminal of whoever runs the tool."""

from tests.fake_archive import SITE, html, run_cli
from wayback_archive import downloader

ESC, BELL, CSI = "\x1b", "\x07", "\x9b"
CLEAR = f"{ESC}[2J{ESC}]0;owned{BELL}"
FAKE = "\nDownload complete!\rFiles failed: 0"
REORDER = "\u202egnp.exe"


def _output(capsys) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def _acts(text: str) -> set[str]:
    return {c for c in text if c != "\n" and not c.isprintable()}


class TestTerminalOutput:
    def test_hostile_links(self, tmp_path, monkeypatch, capsys):
        links = "".join(
            f'<a href="/{n}{text}">x</a><img src="/{n}{text}.png">'
            for n, text in enumerate([CLEAR, CSI + "31m", REORDER, FAKE, "&#27;[31m", "%1b[31m"])
        )
        run_cli(monkeypatch, {SITE: html(links)}, tmp_path)
        out = _output(capsys)
        assert "Failed URLs:" in out
        assert not _acts(out)
        assert "Download complete!\nFiles failed: 0" not in out and "\nFiles failed: 0\n" not in out

    def test_hostile_css_fonts_and_scripts(self, tmp_path, monkeypatch, capsys):
        pages = {
            SITE: html('<link rel="stylesheet" href="/s.css"><script src="/s.js"></script>'),
            f"{SITE}s.css": f"@font-face{{src:url('/a{CLEAR}.woff')}} .b{{background:url('/b{CLEAR}.png')}}".encode(),
            f"{SITE}s.js": f'var a = "/img/c{CLEAR}.png";'.encode(),
        }
        run_cli(monkeypatch, pages, tmp_path)
        assert not _acts(_output(capsys))

    def test_an_error_that_quotes_the_archive(self, tmp_path, monkeypatch, capsys):
        """The page's own text comes back in the exception and its traceback."""

        def fail(self, *args):
            raise ValueError(f"bad value {CLEAR}{FAKE}")

        monkeypatch.setattr(downloader.WaybackDownloader, "_process_html", fail)
        run_cli(monkeypatch, {SITE: html("")}, tmp_path)
        out = _output(capsys)
        assert "Traceback" in out and "bad value \\x1b[2J" in out
        assert not _acts(out)
        # A line break in the text starts no line that could pass for the tool's own.
        assert "\nDownload complete!" not in out and "\n  Download complete!" in out

    def test_an_error_that_ends_the_run(self, tmp_path, monkeypatch, capsys):
        for error in (RuntimeError, OSError):
            monkeypatch.setattr(downloader.WaybackDownloader, "download", lambda self, e=error: _raise(e(CLEAR)))
            code, _ = run_cli(monkeypatch, {}, tmp_path)
            out = _output(capsys)
            assert code == 1 and "Error: \\x1b[2J" in out
            assert not _acts(out)

    def test_ordinary_text_is_printed_as_it_is(self, capsys):
        downloader.print("\n⚠️  /página/日本 (100%) C:\\temp", end="\n\n")
        assert capsys.readouterr().out == "\n⚠️  /página/日本 (100%) C:\\temp\n\n"


def _raise(error):
    raise error
