"""What the package prints, safe to show in a terminal."""

import builtins
import sys
import traceback


def _visible(text: str) -> str:
    """The text with every character a terminal would act on spelled out
    ("\\x1b"): escape sequences, line breaks, invisible and reordering
    characters. A URL or a header of an archived page can hold any of them.
    """
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)


# For a terminal or a file that cannot show the marks, as cp1252 on Windows.
_PLAIN_MARKS = {"⚠️": "[!]", "⛔": "[x]", "✓": "[ok]", "🔄": "[>]", "📥": "[>]"}


def _printable(text: str, encoding: str | None) -> str:
    """The text in characters that encoding has; others are spelled out ("\\u65e5")."""
    try:
        text.encode(encoding or "utf-8")
    except UnicodeEncodeError:
        for mark, plain in _PLAIN_MARKS.items():
            text = text.replace(mark, plain)
        text = text.encode(encoding or "utf-8", "backslashreplace").decode(encoding or "utf-8")
    return text


def print(message: str, file=None, end: str = "\n", flush: bool = False) -> None:
    """The print of this package: no message can carry a control character.

    It takes the place of the built-in one so that a message added later is
    covered too. Only a line break the message starts with is kept."""
    start = "\n" if message.startswith("\n") else ""
    text = _printable(_visible(message.removeprefix("\n")), getattr(file or sys.stdout, "encoding", None))
    builtins.print(start + text, file=file, end=end, flush=flush)


def _print_traceback() -> None:
    """traceback.print_exc() for an error whose text may come from the archive."""
    # Indented: a line break in the text cannot start a line of its own.
    for line in traceback.format_exc().rstrip("\n").split("\n"):
        print(f"  {line}", file=sys.stderr)
