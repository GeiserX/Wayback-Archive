"""Reading an address, for every layer: nothing here knows a crawl."""

import re
import urllib.parse
from urllib.parse import ParseResult, urlsplit


def urlparse(url: str) -> ParseResult:
    """urllib's, but a malformed address (http://[your-site]/) is one of no
    host and an unknown scheme instead of an exception: a page can hold any text as a link."""
    try:
        return urllib.parse.urlparse(url)
    except ValueError:
        return urllib.parse.urlparse("invalid:")


def _is_malformed(url: str) -> bool:
    return urlparse(url).scheme == "invalid"


_DOT_SEGMENT = re.compile(r"(?:\.|%2e){1,2}", re.IGNORECASE)


def _remove_dot_segments(url: str) -> str:
    """Resolve "." and ".." in the URL's path, "%2e" spellings included (RFC
    3986 section 5.2.4), as a browser does before it asks for the URL.

    Left in, they would be resolved only after the URL is appended to
    https://web.archive.org/web/<timestamp>/, where ".." climbs out of the
    archived site into another site's capture or another archive.org page.
    """
    # Not urlparse: it cuts ";x" off the last segment, so "..;x" would read as "..".
    parts = urlsplit(url)
    segments = parts.path.split("/")
    if segments[0] or not any(_DOT_SEGMENT.fullmatch(segment) for segment in segments):
        return url
    kept: list[str] = []
    for segment in segments[1:]:
        if not _DOT_SEGMENT.fullmatch(segment):
            kept.append(segment)
        elif kept and segment.lower().replace("%2e", ".") == "..":
            kept.pop()
    if _DOT_SEGMENT.fullmatch(segments[-1]):
        kept.append("")  # "/a/.." is the folder "/"
    return parts._replace(path="/" + "/".join(kept)).geturl()
