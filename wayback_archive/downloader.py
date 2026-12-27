"""Core downloader module for Wayback-Archive."""

import builtins
import codecs
import hashlib
import mimetypes
import os
import posixpath
import re
import sys
import traceback
import unicodedata
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlparse, urlsplit

import requests
from bs4 import BeautifulSoup, Comment, Tag
from bs4.dammit import EncodingDetector
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InvalidHeader, MaxRetryError
from urllib3.util.retry import Retry

from wayback_archive.config import Config


class UnsafeOutputPathError(ValueError):
    """Raised when a downloaded URL would be written outside OUTPUT_DIR."""


def _visible(text: str) -> str:
    """The text with every character a terminal would act on spelled out
    ("\\x1b"): escape sequences, line breaks, invisible and reordering
    characters. A URL or a header of an archived page can hold any of them.
    """
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)


def print(message: str, file=None, end: str = "\n", flush: bool = False) -> None:
    """The print of this module: no message can carry a control character.

    It takes the place of the built-in one so that a message added later is
    covered too. Only a line break the message starts with is kept."""
    start = "\n" if message.startswith("\n") else ""
    builtins.print(start + _visible(message.removeprefix("\n")), file=file, end=end, flush=flush)


def _print_traceback() -> None:
    """traceback.print_exc() for an error whose text may come from the archive."""
    # Indented: a line break in the text cannot start a line of its own.
    for line in traceback.format_exc().rstrip("\n").split("\n"):
        print(f"  {line}", file=sys.stderr)


def _host_matches(url: str, hosts) -> bool:
    """True when the URL's host is one of hosts or a subdomain of one.

    Any authority urllib and requests could read differently never matches:
    userinfo ("trusted.host@elsewhere" connects after the "@"), a backslash
    (requests ends the host there, urllib does not), whitespace, "%",
    control or non-ASCII characters.
    """
    # urlparse silently drops these, requests does not.
    if any(c in url for c in "\t\r\n"):
        return False
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
    except ValueError:  # a stray or misplaced bracket
        return False
    netloc = parsed.netloc
    if not netloc.isascii() or any(c in "\\@%" or c.isspace() or not c.isprintable() for c in netloc):
        return False
    host = (hostname or "").lower().removesuffix(".")
    return bool(host) and any(host == h or host.endswith("." + h) for h in hosts)


# Characters Unicode calls ignorable that are not in the category Cf. A Linux
# folder with case folding on (ext4, f2fs) skips them in a name.
_IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8\U000e0000-\U000e0fff]"
)


def _fold_name(name: str) -> str:
    """A file name reduced to what a case-insensitive disk compares.

    macOS opens ".git" for ".GIT", and "state" for "\u017ftate"; HFS+ also
    skips invisible characters such as U+200C. Compare names in this form
    before trusting that two of them are different files.
    """
    if name.isascii():
        return name.lower()
    # The start is enough: stored names are shorter, and some Python versions
    # normalize a long run of accents in quadratic time.
    visible = "".join(islice((c for c in _IGNORABLE.sub("", name) if unicodedata.category(c) != "Cf"), 300))
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", visible).casefold())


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


def _attr_text(tag: Tag, name: str) -> str:
    """A single-valued attribute (href, src, style...) as a string, "" when absent.

    bs4 types every attribute as a string or a list because class and rel can
    hold several values; the attributes read through here hold one.
    """
    value = tag.get(name)
    if value is None:
        return ""
    return value if isinstance(value, str) else " ".join(value)


class _RejectedResponse(Exception):
    """A response that must not be used: it came from a host it should not
    have, or its body is larger than MAX_BODY_BYTES."""


class _PoliteRetry(Retry):
    """Waits out a 429 as Retry-After asks, but never longer than RETRY_AFTER_MAX."""

    RETRY_AFTER_MAX = 120
    # urllib3 also retries a 503 or 413 that carries Retry-After by default.
    RETRY_AFTER_STATUS_CODES = frozenset({429})

    def get_retry_after(self, response):
        try:
            retry_after = super().get_retry_after(response)
        except (InvalidHeader, ValueError, OverflowError):
            return None  # not a number or a date: the usual waits apply
        return None if retry_after is None else min(retry_after, self.RETRY_AFTER_MAX)

    def increment(self, method=None, url=None, response=None, error=None, _pool=None, _stacktrace=None):
        # A 429 or 5xx with memento-datetime is an archived capture, not
        # Wayback refusing; MaxRetryError makes urllib3 hand it back without
        # retrying.
        if response is not None and response.headers.get("memento-datetime"):
            raise MaxRetryError(_pool, url, "archived capture")
        return super().increment(method, url, response, error, _pool, _stacktrace)


class _ArchiveSession(requests.Session):
    """A session that leaves redirects to _wayback_get, and that sends no
    login. Its other environment settings (proxies, certificates) still apply."""

    def __init__(self):
        super().__init__()
        # requests looks a login up in ~/.netrc only when it has no auth. This
        # one adds nothing; trust_env=False would also drop HTTPS_PROXY.
        self.auth = lambda request: request

    def get_redirect_target(self, resp):
        # Even with allow_redirects=False, requests reads the whole body of an
        # answer that has a target, whatever its size.
        return None


class WaybackDownloader:
    """Main downloader class for Wayback Machine archives."""

    # Google Fonts hosts: the stylesheet host and the font file host.
    GOOGLE_FONTS_CSS_HOSTS = ("fonts.googleapis.com",)
    GOOGLE_FONT_HOSTS = GOOGLE_FONTS_CSS_HOSTS + ("fonts.gstatic.com",)

    SQUARESPACE_CDN_HOSTS = (
        "static1.squarespace.com",
        "static.squarespace.com",
        "images.squarespace-cdn.com",
        "definitions.sqspcdn.com",
        "sqspcdn.com",
    )

    # The only hosts ever fetched from the live Internet, when Wayback does
    # not have the file. The archived site's own domain is never on it: it may
    # belong to someone else today, and what it serves now is not the archive.
    LIVE_FALLBACK_HOSTS = GOOGLE_FONT_HOSTS + ("code.jquery.com",) + SQUARESPACE_CDN_HOSTS

    # Trackers and ads are recognised by host and exact file name only, and
    # never on the archived site's own host: a word anywhere in the URL
    # (banner, popup, "ads." in threads.png) deleted the site's own files.
    # A host matches itself and its subdomains.
    TRACKER_HOSTS = (
        "google-analytics.com",
        "googletagmanager.com",
        "tagmanager.google.com",
        "facebook.net",
        "doubleclick.net",
        "googlesyndication.com",
    )
    # A host whose own name starts with one of these labels
    # (stats.wp.com, analytics.example.net).
    TRACKER_HOST_LABELS = ("analytics", "stats", "tracking")
    TRACKER_FILES = ("gtag.js", "ga.js", "analytics.js", "urchin.js")
    # Markers of the Google Analytics / Tag Manager snippets in inline code.
    TRACKER_INLINE_MARKERS = (
        "gtag('config'",
        'gtag("config"',
        "googletagmanager.com/gtm.js",
        "googleanalyticsobject",
        "_gaq.push",
    )

    AD_HOSTS = (
        "advertising.com",
        "doubleclick.net",
        "googlesyndication.com",
        "googleadservices.com",
    )
    AD_HOST_LABELS = ("ads", "adserver", "googleads")

    # Contact link patterns
    CONTACT_PATTERNS = [
        r"^mailto:",
        r"^tel:",
        r"^sms:",
        r"^whatsapp:",
        r"^callto:",
    ]

    # Extension to give a URL that carries none, chosen by how it was
    # referenced. A stylesheet or a script has to land on the right extension
    # or a web server sends the wrong Content-Type and the browser refuses
    # the file. Anything else keeps the historical .html: browsers sniff
    # images and media regardless, and guessing wrong there would rename
    # files that work today.
    EXTENSION_FOR_KIND = {
        "stylesheet": ".css",
        "script": ".js",
    }
    DEFAULT_EXTENSION = ".html"

    # Server-side page extensions. The archived file is the HTML the script
    # produced, so it is fetched as a page and stored with .html appended
    # (index.php -> index.php.html): a static server then sends it as HTML,
    # and /index.php can sit next to an /index.php/ directory.
    PAGE_EXTENSIONS = frozenset({".php", ".asp", ".aspx", ".jsp", ".cfm", ".cgi", ".pl", ".shtml", ".phtml"})

    # References that name no file to fetch.
    NON_FETCHABLE_PREFIXES = (
        "data:",
        "javascript:",
        "vbscript:",
        "mailto:",
        "tel:",
        "sms:",
        "whatsapp:",
        "callto:",
        "about:",
        "blob:",
    )

    def __init__(self, config: Config):
        """Initialize downloader with configuration."""
        self.config = config
        self.session = _ArchiveSession()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
        # Wayback throttles with 429 and is often briefly down (502, 503,
        # 504, a read timeout): wait and retry, 0, 2, 4, 8 and 16 s apart
        # plus jitter. An archived error capture (it has memento-datetime)
        # is never retried, since Wayback replays those as such.
        polite = HTTPAdapter(
            max_retries=_PoliteRetry(
                total=5,
                connect=0,
                read=2,
                other=0,
                status_forcelist=[429, 502, 503, 504],
                backoff_factor=1,
                backoff_jitter=1,
                respect_retry_after_header=True,
                raise_on_status=False,
            )
        )
        for host in self.WAYBACK_HOSTS:
            # A redirect can lead to any of these.
            self.session.mount(f"https://{host}/", polite)
            self.session.mount(f"http://{host}/", polite)
        # Why the last download_file call failed when Wayback refused it:
        # "throttled" (429), "unavailable" (5xx or a read timeout after the
        # retries) or "connection" (no answer); None otherwise.
        self._last_failure: str | None = None
        # The same for the last stylesheet whose fonts were probed.
        self._probe_refusal: str | None = None
        # Track corrupted font files (HTML error pages instead of actual fonts)
        self.corrupted_fonts: set[str] = set()
        # Font URLs already probed this run, so each is fetched at most once
        # however many stylesheets name it.
        self._probed_fonts: set[str] = set()
        # How each stored path was first referenced, so the extension a URL
        # gets is decided once and every later lookup agrees with it.
        self._path_kinds: dict[str, str] = {}
        # The same answer keyed by the file finally written, so the download
        # loop can tell a stylesheet from a page when the URL cannot.
        self._kind_by_path: dict[str, str] = {}
        # Charset named by the last response download_file read.
        self._last_charset: str | None = None
        # The URL that response finally came from, after redirects.
        self._last_final_url: str | None = None
        # CDX lookups for bad captures: how many this run, and how many
        # failed in a row. CDX is slow and often down, so both are capped.
        self._cdx_lookups = 0
        self._cdx_failures = 0
        self._parse_wayback_url()

    def _parse_wayback_url(self):
        """Parse the Wayback Machine URL to extract the original URL."""
        # Extract timestamp and URL from Wayback URL
        # Format: https://web.archive.org/web/TIMESTAMP[modifier_]/URL, where
        # the modifier is a replay mode such as if_ or id_ and archive.org is
        # an alias of web.archive.org.
        match = re.match(
            r"https?://(?:web\.)?archive\.org(?::(?:80|443))?/web/(\d+)(?:[a-z]+_?)?/(.+)",
            (self.config.wayback_url or "").strip(),
            re.IGNORECASE,
        )
        if match:
            timestamp, original_url = match.groups()
            # Wayback accepts "HTTPS://Host" and "https:/host" (a browser or a
            # proxy collapsed the double slash); read both as the site URL.
            scheme = re.match(r"(https?):/+", original_url, re.IGNORECASE)
            if scheme:
                original_url = f"{scheme.group(1).lower()}://{original_url[scheme.end() :]}"
            else:
                original_url = "http://" + original_url
            # An explicit default port names the same site; keeping it made
            # every port-less link on the site look external. Host names are
            # case-insensitive, the path is not.
            parsed_original = urlparse(original_url)
            netloc = self._strip_default_port(parsed_original.netloc.lower(), parsed_original.scheme)
            original_url = parsed_original._replace(netloc=netloc).geturl()
            self.config.base_url = original_url
            self.config.domain = netloc
            # Store original timestamp for timeframe fallback
            self.original_timestamp = timestamp
            # Parse timestamp to datetime for timeframe calculations. A short
            # timestamp (a year, a year and month) is valid Wayback input and
            # means the start of that period, so pad it with the earliest
            # valid month, day and time rather than zeros.
            padded = timestamp[:14] + "00000101000000"[len(timestamp[:14]) :]
            try:
                if len(timestamp) < 4:
                    raise ValueError(timestamp)
                self.original_datetime = datetime.strptime(padded, "%Y%m%d%H%M%S")
            except ValueError:
                # Not a date (/web/2/, /web/99999999999999/): Wayback serves
                # the latest capture, so search around now.
                self.original_datetime = datetime.now()
        else:
            raise ValueError(
                "WAYBACK_URL must look like https://web.archive.org/web/<timestamp>/<url>, "
                f"got: {self.config.wayback_url}"
            )

    @staticmethod
    def _strip_default_port(netloc: str, scheme: str) -> str:
        """Drop :80 from an http netloc and :443 from an https one."""
        default = {"http": ":80", "https": ":443"}.get((scheme or "").lower())
        if default and netloc.endswith(default):
            return netloc[: -len(default)]
        return netloc

    def _is_internal_url(self, url: str) -> bool:
        """Check if URL is internal to the site.

        Returns False for special schemes (tel:, mailto:, javascript:, etc.)
        """
        # Skip special URL schemes that shouldn't be downloaded
        non_downloadable_schemes = (
            "tel:",
            "mailto:",
            "javascript:",
            "data:",
            "ftp:",
            "file:",
            "sms:",
            "whatsapp:",
            "#",
        )
        url_lower = url.lower().strip()
        if url_lower.startswith(non_downloadable_schemes) or url_lower == "#":
            return False

        parsed = urlparse(url)

        # Also check the parsed scheme
        if parsed.scheme and parsed.scheme.lower() not in ("http", "https", ""):
            return False

        url_domain = self._strip_default_port(parsed.netloc.lower(), parsed.scheme).removeprefix("www.")
        base_domain = (self.config.domain or "").lower().removeprefix("www.")

        # Treat Squarespace CDN as internal so we rewrite and download those assets.
        if self._is_squarespace_cdn(url):
            return True

        return url_domain == base_domain or url_domain == ""

    def _is_squarespace_cdn(self, url: str) -> bool:
        """Check if URL is from Squarespace CDN (should be downloaded)."""
        return _host_matches(url, self.SQUARESPACE_CDN_HOSTS)

    def _is_google_fonts_css(self, url: str) -> bool:
        """Check if URL is a Google Fonts stylesheet (css?family=, css2?family=)."""
        return _host_matches(url, self.GOOGLE_FONTS_CSS_HOSTS) and "/css" in urlparse(url).path

    @staticmethod
    def _is_html_url(url: str, parsed=None) -> bool:
        """Determine if a URL likely points to an HTML page based on its path."""
        if parsed is None:
            parsed = urlparse(url)
        path_lower = parsed.path.lower()
        if not path_lower or path_lower == "/":
            return True
        if path_lower.endswith(".html") or path_lower.endswith(".htm"):
            return True
        ext = os.path.splitext(path_lower)[1]
        if ext in WaybackDownloader.PAGE_EXTENSIONS:
            return True
        if ext:
            return False
        non_html = {
            ".css",
            ".js",
            ".jpg",
            ".jpeg",
            ".png",
            ".gif",
            ".svg",
            ".woff",
            ".woff2",
            ".ttf",
            ".eot",
            ".otf",
            ".ico",
            ".json",
            ".xml",
            ".txt",
            ".pdf",
        }
        return not any(path_lower.endswith(e) for e in non_html)

    def _third_party_parts(self, url: str) -> tuple[str, str] | None:
        """(host, path) of a URL on another host, None for the site's own."""
        url = self._extract_original_url_from_path(url) or url
        parsed = urlparse("https:" + url if url.startswith("//") else url)
        host = (parsed.hostname or "").lower()
        if not host or host.removeprefix("www.") == (self.config.domain or "").lower().removeprefix("www."):
            return None
        return host, parsed.path

    def _matches_blocklist(self, url: str, hosts, labels, files=()) -> bool:
        parts = self._third_party_parts(url)
        if not parts:
            return False
        host, path = parts
        return (
            any(host == h or host.endswith("." + h) for h in hosts)
            or host.split(".")[0] in labels
            or posixpath.basename(path).lower() in files
        )

    def _is_tracker(self, url: str) -> bool:
        """Check if URL is a tracker/analytics script."""
        parts = self._third_party_parts(url)
        if parts and _host_matches("https://" + parts[0], ("facebook.com",)) and parts[1].rstrip("/") == "/tr":
            return True
        return self._matches_blocklist(url, self.TRACKER_HOSTS, self.TRACKER_HOST_LABELS, self.TRACKER_FILES)

    def _is_ad(self, url: str) -> bool:
        """Check if URL is an ad."""
        return self._matches_blocklist(url, self.AD_HOSTS, self.AD_HOST_LABELS)

    # One URL and nothing else: no whitespace, no JSON or script punctuation.
    _SINGLE_URL = re.compile(r"[^\s{}\[\]\"'<>;]+")

    def _is_single_url_attr(self, attr_name: str, value: str) -> bool:
        """
        True when an attribute value is plainly one URL.

        The catch-all passes used to rewrite any value that mentioned the
        site, which turned JSON settings, inline handlers and meta refresh
        content into a percent-encoded file name.
        """
        if attr_name.startswith("on") or attr_name in ("style", "srcset", "imagesrcset"):
            return False
        value = value.strip()
        return bool(self._SINGLE_URL.fullmatch(value)) and value.startswith(("http://", "https://", "/"))

    def _is_contact_link(self, url: str) -> bool:
        """Check if URL is a contact link."""
        for pattern in self.CONTACT_PATTERNS:
            if re.search(pattern, url, re.IGNORECASE):
                return True
        return False

    def _convert_to_wayback_url(self, url: str) -> str:
        """Convert a regular URL to a Wayback Machine URL.

        This method is kept for backward compatibility.
        For timeframe fallback, use _convert_to_wayback_url_with_timestamp().
        """
        return self._convert_to_wayback_url_with_timestamp(url)

    def _referenced_kind(self, url: str) -> str | None:
        """
        What a URL was referenced as, if anything recorded it.

        Args:
            url: The URL about to be fetched.

        Returns:
            "stylesheet", "script", ... or None when nothing referenced it.
        """
        try:
            return self._kind_by_path.get(str(self._get_local_path(url)))
        except UnsafeOutputPathError:
            return None

    def _convert_to_wayback_url_with_timestamp(
        self, url: str, timestamp: str | None = None, use_iframe: bool = False
    ) -> str:
        """Convert a regular URL to a Wayback Machine URL with optional timestamp.

        Args:
            url: The original URL
            timestamp: Optional timestamp (YYYYMMDDHHMMSS). If None, uses original timestamp.
            use_iframe: If True, use 'if_' prefix to get unwrapped HTML content (no Wayback interface)
        """
        parsed = urlparse(url)
        if (
            parsed.scheme in ("http", "https")
            and "@" not in parsed.netloc
            and parsed.hostname in self.WAYBACK_HOSTS
            and parsed.path.startswith("/web/")
        ):
            return url

        if timestamp is None:
            timestamp = self.original_timestamp

        # For HTML pages, use 'if_' prefix to get unwrapped content (no Wayback interface)
        if use_iframe:
            return f"https://web.archive.org/web/{timestamp}if_/{url}"

        # Determine asset type prefix (im_, cs_, js_)
        path = parsed.path.lower()
        asset_prefix = ""

        # A URL with no extension gives the guesses below nothing to work
        # with, so Wayback serves its wrapped replay page instead of the raw
        # file. The element that referenced it knows better.
        # Compare the real extension: a substring test gave news.jsp js_.
        ext = os.path.splitext(os.path.basename(path))[1]
        if not ext or ext in self.PAGE_EXTENSIONS:
            prefix_for_kind = {"stylesheet": "cs_", "script": "js_", "image": "im_"}
            asset_prefix = prefix_for_kind.get(self._referenced_kind(url) or "", "")
            if asset_prefix:
                return f"https://web.archive.org/web/{timestamp}{asset_prefix}/{url}"

        if ext in (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp"):
            asset_prefix = "im_"
        elif ext in (".woff", ".woff2", ".ttf", ".eot", ".otf"):
            # Font files also use im_ prefix in Wayback Machine
            asset_prefix = "im_"
        elif ext == ".css":
            asset_prefix = "cs_"
        elif ext in (".js", ".mjs"):
            asset_prefix = "js_"

        if asset_prefix:
            return f"https://web.archive.org/web/{timestamp}{asset_prefix}/{url}"
        return f"https://web.archive.org/web/{timestamp}/{url}"

    def _make_relative_path(self, url: str, kind: str = "asset") -> str:
        """Convert absolute URL to relative path."""
        # CSS url() and data-* attributes point at the same files as HTML
        # attributes do, so they go through the same builder.
        return self._get_relative_link_path(url, kind)

    # What may precede "/web/<timestamp>/" in a Wayback reference: a url(
    # wrapper or quote, then the archive host (archive.org or any of its
    # subdomains: web., wayback., web-beta.), any scheme. Matched with
    # re.IGNORECASE: host names are case-insensitive.
    # The value is stripped first, and each \s* belongs to what comes before
    # it: two that can meet split a run of spaces in every possible way, and
    # a page full of spaces then takes minutes.
    _WAYBACK_PREFIX = r"""(?:url\(\s*)?(?:["']\s*)?(?:https?://(?:[a-z-]+\.)?archive\.org(?::\d+)?)?"""

    def _extract_original_url_from_path(self, path: str) -> str | None:
        """Extract original URL from Wayback Machine path in HTML."""
        if not path or not isinstance(path, str):
            return None

        try:
            path = path.lstrip()
            # Handle protocol-relative URLs: //web.archive.org/web/...
            if path.startswith("//"):
                path = "https:" + path

            # Pattern: /web/TIMESTAMP/https://original.com/path and replay variants
            # such as im_, cs_, js_, jm_, if_, and fw_. Anchored at the start
            # (after an optional url( wrapper or quote): a site's own path
            # such as /blog/web/2020/http://... is not a Wayback reference.
            wayback_url_pattern = self._WAYBACK_PREFIX + r"/web/\d+(?:[a-z]+_)?/(https?://[^\"\s'<>]+)"
            match = re.match(wayback_url_pattern, path, re.IGNORECASE)
            if match:
                extracted = match.group(1)
                extracted = extracted.rstrip(".,;:'\"")
                # A ")" belongs to the URL when it closes a "(" inside it
                # (File_(2).png); an unmatched one closes a url(...) wrapper.
                unmatched = extracted.count(")") - extracted.count("(")
                end = len(extracted)
                while unmatched > 0 and extracted[end - 1] == ")":
                    unmatched -= 1
                    end -= 1
                    while extracted[end - 1] in ".,;:'\"":
                        end -= 1
                return extracted[:end]

            # Pattern for mailto:/tel:/whatsapp: in wayback URLs
            # Handle both /web/... and https://web.archive.org/web/...
            wayback_protocol_pattern = (
                self._WAYBACK_PREFIX + r"/web/\d+[a-z]*/(mailto:|tel:|whatsapp:|sms:|callto:)(.+)"
            )
            match = re.match(wayback_protocol_pattern, path, re.IGNORECASE)
            if match:
                protocol = match.group(1)
                rest = match.group(2).split("?")[0].split("&")[0]  # Remove query params
                return protocol + rest
        except Exception:
            # Silently fail - return None if extraction fails
            pass

        return None

    def _normalize_url(self, url: str, base_url: str) -> str:
        """Normalize URL and handle www/non-www conversion."""
        # data:, mailto: and the like are not addresses on any host; joining
        # them onto the page turned data:image/png;... into a local path.
        if url.strip().lower().startswith(self.NON_FETCHABLE_PREFIXES):
            return url
        # Extract original URL from wayback paths first (handles both absolute and relative)
        original = self._extract_original_url_from_path(url)
        if original:
            url = original
        # Handle relative URLs (but not wayback paths - those should have been extracted above)
        elif not url.startswith(("http://", "https://", "//")):
            # Check if it's a relative wayback path
            if url.startswith("/web/"):
                # Try to construct full URL first
                full_url = urljoin(base_url, url)
                original = self._extract_original_url_from_path(full_url)
                if original:
                    url = original
                else:
                    url = full_url
            else:
                url = urljoin(base_url, url)

        # Handle protocol-relative URLs
        # Use the scheme from base_url to preserve http/https consistency
        if url.startswith("//"):
            parsed_base = urlparse(base_url)
            scheme = parsed_base.scheme if parsed_base.scheme else "http"
            url = f"{scheme}:{url}"

        parsed = urlparse(url)
        parsed_base = urlparse(base_url)

        # For internal URLs, preserve the scheme from base_url to ensure consistency
        # This prevents http:// URLs from being converted to https://
        url_domain = self._strip_default_port(parsed.netloc.lower(), parsed.scheme).removeprefix("www.")
        base_domain = parsed_base.netloc.lower().removeprefix("www.")
        if url_domain == base_domain or url_domain == "":
            # Internal URL - use base_url scheme. Its default port goes with
            # the old scheme: http://site:80 is not https://site:80.
            if parsed_base.scheme and parsed.scheme != parsed_base.scheme:
                parsed = parsed._replace(
                    scheme=parsed_base.scheme,
                    netloc=self._strip_default_port(parsed.netloc, parsed.scheme),
                )

        # Handle www/non-www conversion, for the archived site's host only:
        # www.gstatic.com and cdn.jsdelivr.net are other people's names.
        site_domain = (self.config.domain or "").lower().removeprefix("www.")
        if url_domain == site_domain:
            if self.config.make_www and not parsed.netloc.startswith("www."):
                parsed = parsed._replace(netloc="www." + parsed.netloc)
            elif not self.config.make_www and self.config.make_non_www and parsed.netloc.startswith("www."):
                parsed = parsed._replace(netloc=parsed.netloc[4:])

        # Drop the fragment, which never reaches the server. The query stays:
        # _get_local_path decides whether it names a different file.
        url_normalized = parsed._replace(fragment="").geturl()

        return _remove_dot_segments(url_normalized)

    # Path separators to split on. Backslash is included because Windows
    # resolves it as a separator, so a percent-decoded "\\" must not survive
    # inside a single path component.
    _PATH_SEPARATORS = re.compile(r"[/\\]")

    def _sanitize_output_relpath(self, path: str, max_name_bytes: int | None = None) -> str:
        """
        Collapse a URL-derived path into a safe path relative to output_dir.

        Archived pages are third-party content we do not control, so their
        URLs can contain "." and ".." segments - plain or percent-encoded -
        that would otherwise make the downloader write outside OUTPUT_DIR.
        This applies the same dot-segment removal a web server performs
        before serving a file (RFC 3986 section 5.2.4): "a/../b" becomes "b",
        and a ".." that would climb above the root is dropped.

        Args:
            path: A percent-decoded URL path, or a "domain/path" string.
            max_name_bytes: The longest component to keep, in UTF-8 bytes;
                MAX_NAME_BYTES when not given.

        Returns:
            A relative path using "/" separators that cannot escape upwards.
        """
        # A drive letter or UNC prefix would make the later join absolute on
        # Windows. splitdrive is a no-op on POSIX.
        path = os.path.splitdrive(path)[1]

        segments: list[str] = []
        for segment in self._PATH_SEPARATORS.split(path):
            # NUL is not writable in a filename and would raise on open().
            segment = segment.replace("\x00", "")

            # Windows silently trims trailing dots and spaces from a path
            # component, so "..", ".. " and "..." all address the parent
            # there. Treat any dots-and-spaces-only component as a relative
            # reference rather than a real directory name.
            if not segment.strip(" ."):
                if ".." in segment and segments:
                    segments.pop()
                continue

            segments.append(self._portable_name(segment, max_name_bytes or self.MAX_NAME_BYTES))

        return "/".join(segments)

    # Names Windows refuses as a file or directory, with any extension.
    _WINDOWS_RESERVED = frozenset(
        ["CON", "PRN", "AUX", "NUL"] + [f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)]
    )
    # U+F000 to U+F0FF: on exFAT and FAT disks macOS uses these for the same
    # characters, and drops or replaces them in the name.
    _WINDOWS_FORBIDDEN = re.compile(r'[<>:"|?*\x01-\x1f\uf000-\uf0ff]')
    # Most filesystems cap one name at 255 bytes; stay well under it so an
    # appended ".html" still fits.
    MAX_NAME_BYTES = 200
    # What _get_local_path may still add to a name after sanitising it: a
    # query suffix ("__q" and 10 hex) and ".html". A URL name is capped this
    # much shorter, so the final name never needs a second cut, which would
    # drop the .php and the query suffix.
    NAME_SUFFIX_ROOM = len("__q") + 10 + len(".html")

    def _portable_name(self, name: str, max_name_bytes: int) -> str:
        """
        Make one path component valid on Windows, macOS and Linux alike.

        Applied on every OS, so an archive made on Linux can be copied to
        Windows as is: forbidden characters become "_", trailing dots and
        spaces go, a reserved name (CON, nul.txt) gets "_" after its stem, a
        leading dot becomes "_" (except in .well-known), and a name over
        max_name_bytes keeps its head and extension around a hash of the full
        name.

        Args:
            name: One non-empty, non-dot path component.
            max_name_bytes: The longest name to return, in UTF-8 bytes.

        Returns:
            The component to write.
        """
        name = self._WINDOWS_FORBIDDEN.sub("_", name).rstrip(" .") or "_"
        stem, dot, rest = name.partition(".")
        if stem.upper() in self._WINDOWS_RESERVED:
            name = f"{stem}_{dot}{rest}"
        # Many tools read settings, and commands to run, from a dot name in the
        # folder they start in (.git, .hg, .env, .npmrc, .vscode, .htaccess):
        # the archive must not write one. git~1 is what Windows calls .git.
        folded = _fold_name(name)
        if (folded.startswith(".") and folded != ".well-known") or re.match(r"git~\d", folded):
            name = "_" + name.removeprefix(".")
        encoded = name.encode("utf-8")
        if len(encoded) > max_name_bytes:
            ext = os.path.splitext(name)[1]
            if len(ext.encode("utf-8")) > 16:
                ext = ""
            tag = "~" + hashlib.sha1(encoded).hexdigest()[:8]
            room = max_name_bytes - len(tag) - len(ext.encode("utf-8"))
            head = name[: len(name) - len(ext)].encode("utf-8")[:room].decode("utf-8", "ignore")
            name = head + tag + ext
        return name

    def _encode_link_path(self, path: str) -> str:
        """
        Percent-encode a decoded path so it is a valid URL reference.

        On-disk paths are decoded; the links pointing at them must not be. A
        file named "a#b.png" written into a link verbatim makes the browser
        read "#b.png" as a fragment and fetch "a" instead, and "?" starts a
        query string the same way. Encoding fixes both, and the browser
        decodes it straight back to the real filename.

        Args:
            path: A decoded path, using "/" separators.

        Returns:
            The same path with reserved and non-ASCII characters escaped.
        """
        return quote(path, safe="/")

    def _note_reference_kind(self, url: str, kind: str) -> None:
        """
        Record what a URL is, whether or not its link gets rewritten.

        With make_internal_links_relative off nothing calls the link builder,
        so without this the download loop meets an extensionless stylesheet
        with no context, treats it as a page, and rewrites the CSS as HTML.

        Args:
            url: The normalized URL of the referenced resource.
            kind: "stylesheet", "script", ...
        """
        try:
            self._get_local_path(url, kind)
        except UnsafeOutputPathError:
            # The download loop will refuse this URL as well; nothing to note.
            pass

    def _place_in_output(self, path: str, kind: str | None, default_extension: str) -> Path:
        """
        Resolve a URL-derived path inside output_dir, naming it by its kind.

        A path with no file extension gets one chosen by how the URL was
        first referenced, and that choice is remembered: the download loop
        resolves the same URL again with no context, and both answers have
        to name the same file.

        Args:
            path: Relative path derived from the URL.
            kind: How the URL was referenced, or None where not known.
            default_extension: Used when the kind says nothing - ".html" for
                site paths, "" for CDN paths that are stored verbatim.

        Returns:
            A path inside output_dir.
        """
        name = os.path.basename(path)
        if "." in name and os.path.splitext(name)[1].lower() not in self.PAGE_EXTENSIONS:
            return self._resolve_output_path(path)

        if kind and path not in self._path_kinds:
            self._path_kinds[path] = kind
        resolved_kind = self._path_kinds.get(path) or kind or ""
        extension = self.EXTENSION_FOR_KIND.get(resolved_kind, default_extension)

        if extension:
            directory = os.path.dirname(path)
            base = os.path.basename(path) or "index"
            path = os.path.join(directory, base + extension) if directory else base + extension
        elif path.endswith("/"):
            # A folder of a CDN. Stored as a file called "dir", it would keep
            # every file below dir/ from being stored.
            path += "index.html"

        resolved = self._resolve_output_path(path)
        if resolved_kind:
            self._kind_by_path[str(resolved)] = resolved_kind
        return resolved

    def _resolve_output_path(self, relative_path: str) -> Path:
        """
        Join a URL-derived path onto output_dir, guaranteeing containment.

        Args:
            relative_path: Path fragment derived from a downloaded URL.

        Returns:
            A path inside output_dir.

        Raises:
            UnsafeOutputPathError: If the result would land outside
                output_dir, or on output_dir itself, which would replace a
                symlinked one with a file. _sanitize_output_relpath makes this
                unreachable for normal input; it is the backstop that keeps
                any future or platform-specific gap from becoming an
                arbitrary write.
        """
        output_dir = Path(self.config.output_dir)
        relative = self._sanitize_output_relpath(relative_path)
        # git takes any folder for a repository, and runs commands named in its
        # config, once it holds a readable file HEAD: no .git folder needed. No
        # layout works without that file, so storing none is enough. A page
        # called /HEAD is HEAD.html and keeps its name.
        if _fold_name(posixpath.basename(relative)) == "head":
            relative += "_"
        candidate = output_dir / relative

        # By name only: every link of a page comes through here, and realpath
        # takes time that grows with the square of the depth. download() calls
        # _require_inside_output before it stores anything.
        root = os.path.abspath(output_dir)
        resolved = os.path.abspath(candidate)
        if not resolved.startswith(root + os.sep):
            raise UnsafeOutputPathError(f"refusing to write outside output directory: {candidate}")

        return candidate

    def _require_inside_output(self, path: Path) -> None:
        """Raise UnsafeOutputPathError if a symbolic link takes path out of output_dir."""
        root = os.path.realpath(self.config.output_dir)
        if not os.path.realpath(path).startswith(root + os.sep):
            raise UnsafeOutputPathError(f"refusing to write outside output directory: {path}")

    def _get_local_path(self, url: str, kind: str | None = None) -> Path:
        """
        Get local file path for a URL.
        This ensures consistent file naming that works with static file servers.
        The fragment never counts; the query counts unless it only busts
        caches (see _with_query_suffix).

        Args:
            url: The URL to place on disk.
            kind: How the URL was referenced ("stylesheet", "script", "page",
                  ...). Only used to pick an extension for a URL that has
                  none. The first kind seen for a path wins, because the
                  download loop resolves the same URL again with no context
                  and both answers have to name the same file.

        Raises:
            UnsafeOutputPathError: If the URL resolves outside output_dir.
        """
        parsed = urlparse(url)

        # A Google Fonts stylesheet is chosen by its query (?family=...), so
        # the query is part of its name: one file per family set.
        if self._is_google_fonts_css(url):
            query_hash = hashlib.md5(parsed.query.encode()).hexdigest()[:8]
            return self._place_in_output(f"fonts.googleapis.com/css-{query_hash}.css", kind, "")

        # Special handling for Google Fonts - preserve domain structure
        if _host_matches(url, self.GOOGLE_FONT_HOSTS):
            # For Google Fonts, preserve the full domain and path structure
            # e.g., fonts.googleapis.com/css-abc123.css or fonts.gstatic.com/s/montserrat/v29/file.woff2
            # Default to no extension: these paths are stored verbatim, and
            # only a known stylesheet or script earns one.
            return self._place_in_output(self._cdn_path(parsed), kind, "")

        # Special handling for Squarespace CDN - preserve domain structure
        # This prevents CDN root URLs from overwriting index.html
        if self._is_squarespace_cdn(url):
            return self._place_in_output(self._cdn_path(parsed), kind, "")

        path = unquote(parsed.path)

        # A trailing slash means a directory; record it before dot-segment
        # removal strips the trailing empty component.
        is_directory = not path or path.endswith("/")

        # Remove leading slashes, collapse duplicate slashes, and resolve
        # "." / ".." segments so archived content cannot escape output_dir.
        path = self._sanitize_output_relpath(path, self.MAX_NAME_BYTES - self.NAME_SUFFIX_ROOM)

        # Directories get an index.html *inside* them. Replacing the whole
        # path here instead made every /section/ page overwrite the root
        # index.html, so only the last one archived survived.
        if is_directory or not path:
            path = posixpath.join(path, "index.html")

        path = self._with_query_suffix(path, parsed.query)

        # A path with no extension is treated as a page unless the reference
        # said otherwise.
        return self._place_in_output(path, kind, self.DEFAULT_EXTENSION)

    def _cdn_path(self, parsed) -> str:
        """The path of a CDN file, always inside the folder named after its host.

        The URL path is made safe on its own, before the host goes in front:
        together, a "%2f..%2f.." in it climbed out of the host's folder. A
        path with nothing left is index.html.
        """
        path = unquote(parsed.path)
        # No length limit here: _resolve_output_path shortens the final name.
        safe = self._sanitize_output_relpath(path, sys.maxsize)
        if not safe:
            return f"{parsed.netloc}/index.html"
        return f"{parsed.netloc}/{safe}" + ("/" if path.endswith("/") else "")

    # Query keys that only defeat caches: a URL whose query holds nothing
    # else is the same file as the URL without it.
    CACHE_BUSTER_KEYS = frozenset(
        {
            "v",
            "ver",
            "version",
            "rev",
            "r",
            "t",
            "ts",
            "_",
            "cb",
            "cache",
            "nocache",
            "hash",
            "h",
            "build",
            "timestamp",
            "cachebuster",
        }
    )

    def _with_query_suffix(self, path: str, query: str) -> str:
        """
        Name the file of a URL whose query picks the content.

        /page?id=1 and /page?id=2 are different pages, so each gets its own
        file, page__q<hash>.html, with the hash taken over the query's
        key=value pairs sorted, so their order does not matter. Cache-buster
        keys (CACHE_BUSTER_KEYS) are left out of the hash, and a query of
        nothing else keeps the plain name: style.css?ver=5 is style.css.

        Args:
            path: The relative path the URL maps to.
            query: The URL's raw query string.

        Returns:
            path, with "__q<10 hex>" before the file's extension when the
            query matters.
        """
        pairs = sorted(
            (key, value)
            for key, value in parse_qsl(query, keep_blank_values=True)
            if key.lower() not in self.CACHE_BUSTER_KEYS
        )
        if not pairs:
            return path
        digest = hashlib.sha1(urlencode(pairs).encode("utf-8")).hexdigest()[:10]
        directory, name = posixpath.split(path)
        stem, ext = posixpath.splitext(name)
        return posixpath.join(directory, f"{stem}__q{digest}{ext}")

    def _output_relative_url(self, path: Path) -> str:
        """
        Express a path inside output_dir as a root-relative URL path.

        Args:
            path: A path from _get_local_path, or one of its parent dirs.

        Returns:
            The path relative to output_dir, with a leading "/".
        """
        return "/" + "/".join(self._output_parts(path))

    def _output_parts(self, path: Path) -> tuple[str, ...]:
        """The components of a path from _get_local_path below output_dir.

        Not relative_to: it builds every parent folder, which takes seconds
        for one link made of thousands of slashes."""
        return path.parts[len(Path(self.config.output_dir).parts) :]

    def _get_relative_link_path(self, url: str, kind: str = "page") -> str:
        """
        Get the link to write for a URL, relative to the current page.

        The target comes from _get_local_path rather than being worked out a
        second time, so a link cannot name a file the downloader does not
        write. Paths are relative to the page doing the linking, so the
        archive works opened straight from the filesystem with no web server.

        Args:
            url: The normalized URL to convert
            kind: How this reference uses the URL - "page", "stylesheet",
                  "script", "image" or "asset". Passed to _get_local_path,
                  which needs it only to pick an extension for a URL that
                  carries none.
        """
        parsed = urlparse(url)

        # Query and fragment belong to the reference, not to the file - except
        # for a Google Fonts stylesheet, whose query is in its file name.
        suffix = ""
        if parsed.query and not self._is_google_fonts_css(url):
            suffix += "?" + parsed.query
        if parsed.fragment:
            suffix += "#" + parsed.fragment

        path = self._output_relative_url(self._get_local_path(url, kind))

        # Hop from the directory holding the page that carries the link.
        current_url = getattr(self, "_current_page_url", None)
        if current_url:
            from_dir = self._output_relative_url(self._get_local_path(current_url).parent)
            path = posixpath.relpath(path, from_dir)

        return self._encode_link_path(path) + suffix

    def _to_relative_path(self, abs_path: str) -> str:
        """Convert a root-absolute path to one relative to the current page."""
        current_url = getattr(self, "_current_page_url", None)
        if not current_url or not abs_path.startswith("/"):
            return abs_path
        from_parsed = urlparse(current_url)
        from_path = unquote(from_parsed.path)
        if not from_path or from_path.endswith("/"):
            from_dir = from_path.rstrip("/") or "/"
        else:
            from_dir = posixpath.dirname(from_path)
        return posixpath.relpath(abs_path, from_dir or "/")

    # Offsets, in hours, of the other timestamps tried after a 404. Wayback
    # already answers any timestamp with the nearest capture, so a nearby
    # probe lands on the same answer; only a probe far enough away to have a
    # different nearest capture can find the file.
    FALLBACK_OFFSETS_HOURS = (-24, 24, -168)

    def _fallback_timestamps(self) -> list[str]:
        """The distinct timestamps to try after a 404, closest first."""
        timestamps = (
            (self.original_datetime + timedelta(hours=hours)).strftime("%Y%m%d%H%M%S")
            for hours in self.FALLBACK_OFFSETS_HOURS
        )
        return list(dict.fromkeys(timestamps))

    CDX_URL = "https://web.archive.org/cdx/search/cdx"
    CDX_MAX_LOOKUPS = 25
    CDX_MAX_CONSECUTIVE_FAILURES = 3
    # Only the exact titles: Cloudflare injects challenge-platform scripts
    # into normal pages too.
    CHALLENGE_TITLES = (
        b"<title>Just a moment...</title>",
        b"<title>Attention Required! | Cloudflare</title>",
    )

    def _bad_capture_reason(self, response) -> str | None:
        """Why an archived answer is not the page, or None when it is.

        Wayback replays an archived 403 or 5xx with that status and a
        memento-datetime header; its own errors carry no such header, and a
        404 has its own search.
        """
        status = response.status_code
        if status >= 400 and status != 404 and response.headers.get("memento-datetime"):
            return f"archived HTTP {status}"
        if status == 200 and any(title in response.content[:16384] for title in self.CHALLENGE_TITLES):
            return "Cloudflare challenge page"
        return None

    def _nearest_good_timestamp(self, url: str, bad_timestamp: str) -> str | None:
        """The timestamp of the capture of url with status 200 closest to the
        requested one, other than bad_timestamp, from one CDX query; None when
        there is none or CDX does not answer."""
        if self._cdx_lookups >= self.CDX_MAX_LOOKUPS or self._cdx_failures >= self.CDX_MAX_CONSECUTIVE_FAILURES:
            return None
        self._cdx_lookups += 1
        try:
            response = self._wayback_get(
                self.CDX_URL,
                params={
                    "url": url,
                    "output": "json",
                    "fl": "timestamp",
                    "filter": "statuscode:200",
                    "closest": self.original_datetime.strftime("%Y%m%d%H%M%S"),
                    "sort": "closest",
                    # A challenge archived as 200 passes the filter, so the
                    # closest row can be the bad capture itself.
                    "limit": "5",
                },
                timeout=30,
            )
            if response.status_code != 200:
                raise requests.exceptions.HTTPError(response=response)
            rows = response.json()
        except Exception:
            # Not a refusal of the file: the replay answered, and failed lookups
            # have a limit of their own.
            self._cdx_failures += 1
            print(
                "         ⚠️  The Wayback CDX index did not answer, so no other capture could be looked up", flush=True
            )
            if self._cdx_failures == self.CDX_MAX_CONSECUTIVE_FAILURES:
                print(
                    "         ⚠️  The Wayback CDX index is not answering; no more capture lookups this run", flush=True
                )
            return None
        self._cdx_failures = 0
        for row in rows[1:]:
            if row and str(row[0]) != bad_timestamp:
                return str(row[0])
        print("         ⚠️  No good capture found", flush=True)
        return None

    def _fetch_nearest_good_capture(self, url: str, reason: str, is_html_page: bool, bad_response) -> bytes | None:
        """Replace a bad capture of url with the nearest good one, if any."""
        print(f"         ⚠️  Capture is {reason}; looking for the nearest good one", flush=True)
        # The capture Wayback served, which can differ from the one asked for.
        served = re.search(r"/web/(\d{14})", bad_response.url or "")
        bad_timestamp = served.group(1) if served else self.original_datetime.strftime("%Y%m%d%H%M%S")
        timestamp = self._nearest_good_timestamp(url, bad_timestamp)
        if not timestamp:
            return None
        fallback_url = self._convert_to_wayback_url_with_timestamp(url, timestamp, use_iframe=is_html_page)
        try:
            response = self._wayback_get(fallback_url, timeout=15)
        except Exception as e:
            self._last_failure = self._refusal(e)
            return None
        self._last_failure = self._refusal(response)
        if self._last_failure:
            return None
        if response.status_code != 200 or self._bad_capture_reason(response):
            print(f"         ⚠️  The capture at {timestamp} is not usable either", flush=True)
            return None
        if url == self.config.base_url:
            # Assets resolve around the capture actually used.
            print(f"         Requested capture is {reason}; using nearest good capture {timestamp}", flush=True)
            self.original_timestamp = timestamp
            self.original_datetime = datetime.strptime(timestamp, "%Y%m%d%H%M%S")
        return self._body_of(response)

    def _is_corrupted_font(self, content: bytes, url: str) -> bool:
        """True when a font file is actually an HTML page.

        Wayback sometimes answers a font request with an HTML error page. An
        SVG (font or image) is XML and never reads as one.
        """
        ext = os.path.splitext(urlparse(url).path.lower())[1]
        if ext not in (".woff", ".woff2", ".ttf", ".eot", ".otf", ".svg"):
            return False
        head = content[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        if head.startswith((b"<!doctype html", b"<html")):
            return True
        # A <body> inside an SVG's <foreignObject> comes after its <svg>.
        match = re.search(rb"<(head|body)\b", head)
        return match is not None and b"<svg" not in head[: match.start()]

    def download_file(self, url: str) -> bytes | None:
        """Download a file from the given URL with timeframe fallback.

        If the file returns 404 at the original timestamp, searches nearby
        timestamps to find when the file was available.
        If all Wayback attempts fail and the URL is on a well-known CDN
        (LIVE_FALLBACK_HOSTS), tries that CDN live.
        """
        self._last_charset = None
        self._last_failure = None
        self._last_final_url = None
        # Determine if this is an HTML page (we should NOT fallback to live for HTML)
        parsed = urlparse(url)
        # A referenced stylesheet or script, or a Google Fonts stylesheet, is
        # never a page, whatever the URL looks like; asking for the iframe view
        # of one returns the Wayback wrapper rather than the file.
        is_html_page = (
            not self._is_google_fonts_css(url)
            and self._referenced_kind(url) not in ("stylesheet", "script")
            and self._is_html_url(url, parsed)
        )

        # For HTML pages, try the 'if_' version first to get unwrapped content
        # This avoids the Wayback Machine interface wrapper
        if is_html_page:
            wayback_url_if = self._convert_to_wayback_url_with_timestamp(url, use_iframe=True)
            try:
                response = self._wayback_get(wayback_url_if, timeout=15)
                reason = self._bad_capture_reason(response)
                if reason:
                    return self._fetch_nearest_good_capture(url, reason, is_html_page, response)
                self._last_failure = self._refusal(response)
                if self._last_failure:
                    # Still refused after the retries; the plain URL would be too.
                    return None
                response.raise_for_status()
                content = self._body_of(response)

                # Verify it's actually HTML content, not an error page
                content_start = content[:200].strip()
                if content_start.startswith((b"<!doctype", b"<!DOCTYPE", b"<html", b"<HTML")):
                    # The if_ version still has Wayback scripts but also contains the actual page
                    # Check if it has actual page content (not just the wrapper interface)
                    try:
                        html_str = content.decode("utf-8", errors="replace")[:5000]
                        # Check if it's ONLY the wrapper (has Wayback Machine title AND no actual page content)
                        # The if_ version will have both Wayback scripts AND the actual page content
                        is_only_wrapper = (
                            "<title>Wayback Machine</title>" in html_str
                            and "<!-- This is Squarespace. -->" not in html_str
                            and "<body" not in html_str.lower()
                            or (
                                html_str.count("<body") == 0
                                and "<!-- End Wayback Rewrite JS Include -->" not in html_str
                            )
                        )
                        if not is_only_wrapper:
                            # Got content (even if it has Wayback scripts, it has the actual page)
                            return content
                    except Exception:
                        # If we can't decode, assume it's good
                        return content
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as e:
                self._last_failure = self._refusal(e)
                return None
            except _RejectedResponse:
                return None
            except Exception:
                # If if_ version fails, fall through to regular download
                pass

        # Try original timestamp first (or fallback from if_)
        wayback_url = self._convert_to_wayback_url_with_timestamp(url)
        try:
            response = self._wayback_get(wayback_url, timeout=15)
            reason = self._bad_capture_reason(response)
            if reason:
                return self._fetch_nearest_good_capture(url, reason, is_html_page, response)
            response.raise_for_status()
            content = self._body_of(response)

            # Check if font file is corrupted (HTML error page)
            if self._is_corrupted_font(content, url):
                # Mark as corrupted and don't return it
                normalized_url = self._normalize_url(url, self.config.base_url or "")
                self.corrupted_fonts.add(normalized_url)
                print("         ⚠️  Font file is corrupted (HTML error page) - will be removed from CSS", flush=True)
                return None

            return content
        except requests.exceptions.HTTPError as e:
            if hasattr(e, "response") and e.response is not None and e.response.status_code == 404:
                # File not found at original timestamp, try a few others
                for timestamp in self._fallback_timestamps():
                    try:
                        variant_url = self._convert_to_wayback_url_with_timestamp(
                            url, timestamp, use_iframe=is_html_page
                        )
                        variant_response = self._wayback_get(variant_url, timeout=15)
                        refusal = self._refusal(variant_response)
                        if variant_response.status_code == 200 and not self._bad_capture_reason(variant_response):
                            content = self._body_of(variant_response)
                            if self._is_corrupted_font(content, url):
                                normalized_url = self._normalize_url(url, self.config.base_url or "")
                                self.corrupted_fonts.add(normalized_url)
                                print(
                                    "         ⚠️  Font file is corrupted (HTML error page) - will be removed from CSS",
                                    flush=True,
                                )
                                continue  # Try next timestamp
                            self._last_failure = None
                            return content
                    except Exception as error:
                        refusal = self._refusal(error)
                    # One refusal can be a single damaged capture. Throttling, or
                    # a second refusal, means the others would be refused too.
                    if refusal:
                        refused_before = self._last_failure is not None
                        self._last_failure = refusal
                        if refused_before or refusal == "throttled":
                            break

                # All Wayback attempts failed - try a well-known CDN live (only for assets, not HTML pages)
                if not is_html_page:
                    return self._fetch_from_live_cdn(url)
            else:
                # Other HTTP errors - skip silently
                self._last_failure = self._refusal(e)
        except requests.exceptions.Timeout as e:
            self._last_failure = self._refusal(e)
            # Timeout on Wayback - try a well-known CDN live (only for assets)
            if not is_html_page:
                return self._fetch_from_live_cdn(url)
        except Exception as e:
            self._last_failure = self._refusal(e)

        return None

    def _refusal(self, outcome) -> str | None:
        """Why Wayback did not serve a request, from its answer or the error it
        ended in; None when it did answer (a missing file, an archived error).

        Every request goes through this: one left out lets a run go on asking
        an archive that is down, and records its files as missing for good.
        """
        if isinstance(outcome, requests.exceptions.HTTPError):
            outcome = outcome.response
        if isinstance(outcome, requests.exceptions.ConnectionError):
            return self._connection_failure(outcome)
        if isinstance(outcome, requests.exceptions.Timeout):
            return "unavailable"
        if isinstance(outcome, requests.exceptions.ChunkedEncodingError):
            return "connection"  # cut while the body was read
        if outcome is None or isinstance(outcome, BaseException) or self._bad_capture_reason(outcome):
            return None
        if outcome.status_code == 429:
            return "throttled"
        return "unavailable" if outcome.status_code >= 500 else None

    @staticmethod
    def _connection_failure(error) -> str:
        """Name a ConnectionError: a read timeout that outlived the retries
        (urllib3 hands it over wrapped in one) is "unavailable", anything
        else "connection"."""
        from urllib3.exceptions import ReadTimeoutError

        reason = error.args[0] if error.args else None
        reason = getattr(reason, "reason", reason)
        return "unavailable" if isinstance(reason, ReadTimeoutError) else "connection"

    # Hosts a Wayback request may go through and end on.
    WAYBACK_HOSTS = ("web.archive.org", "archive.org")
    # As many redirects as requests follows by default.
    MAX_REDIRECTS = 30
    # How often a file whose body was cut off is asked for again.
    BODY_RETRIES = 2
    # No single file is read past this size.
    MAX_BODY_BYTES = 512 * 1024 * 1024

    def _pace(self) -> None:
        """Wait REQUEST_DELAY seconds, give or take 20%, before a Wayback request."""
        delay = getattr(self.config, "request_delay", 0.0) or 0.0
        if delay > 0:
            import random
            import time

            time.sleep(delay * random.uniform(0.8, 1.2))

    def _wayback_get(self, url: str, **kwargs):
        """GET from the Wayback Machine, paced, with the body read under the
        size cap. Redirects are followed here, one by one, so that a URL that
        is no capture is never asked: it raises _RejectedResponse instead.

        A body cut half-way is asked for again: the retries of the session end
        once the headers have come."""
        self._pace()
        redirects = cuts = 0
        while redirects <= self.MAX_REDIRECTS:
            response = self.session.get(url, stream=True, allow_redirects=False, **kwargs)
            final = getattr(response, "url", None)
            if isinstance(final, str) and final:
                self._require_wayback(final, response)
            target = self._redirect_target(response)
            if target is None:
                try:
                    self._read_body(response)
                    return response
                except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError):
                    response.close()
                    if response.status_code >= 400:
                        # An answer, however little of its error page came.
                        response._content, response._content_consumed = b"", True
                        return response
                    cuts += 1
                    if cuts > self.BODY_RETRIES:
                        raise
                    self._pace()
                    continue
            self._require_wayback(target, response)
            self._drop_body(response)
            url = target
            redirects += 1
            kwargs.pop("params", None)  # they belong to the first URL only
        raise requests.exceptions.TooManyRedirects(f"more than {self.MAX_REDIRECTS} redirects")

    def _require_wayback(self, url: str, response) -> None:
        """Raise _RejectedResponse, closing the response, unless url is a capture
        or an index lookup on Wayback. Its other pages act (/save/) or answer
        with a notice that is not the archived file."""
        if not (
            url.lower().startswith(("http://", "https://"))
            and _host_matches(url, self.WAYBACK_HOSTS)
            and re.match(r"/(?:web/\d|cdx/)", urlsplit(url).path)
        ):
            response.close()
            print(f"         ⚠️  Wayback redirected to a page that is no capture, ignored: {url[:80]}", flush=True)
            raise _RejectedResponse(url)

    def _redirect_target(self, response) -> str | None:
        """The absolute URL a 3xx answer points at, None for any other answer and
        for an empty Location, which would name the same URL again. The archived
        site wrote part of it, so its dot segments are resolved as in a link: first
        inside the archived URL, then in the whole. A test double, not a real requests.Response, redirects nowhere."""
        if not isinstance(response, requests.Response):
            return None
        try:
            location = requests.Session.get_redirect_target(self.session, response)
        except UnicodeDecodeError:  # not UTF-8, so nobody can say which URL it means
            response.close()
            print("         ⚠️  Wayback redirected to an address that is not valid UTF-8, ignored", flush=True)
            raise _RejectedResponse(response.url) from None
        if not location or not location.strip():
            return None
        capture = re.match(r"(?:(?:https?:)?//[^/]+)?/web/\d+(?:[a-z]+_)?/(?=https?://)", location, re.IGNORECASE)
        if capture:
            location = capture.group() + _remove_dot_segments(location[capture.end() :])
        return _remove_dot_segments(urljoin(response.url, location))

    @staticmethod
    def _drop_body(response) -> None:
        """Finish with a redirect: nobody needs its body. A short one is read,
        undecoded, so that the connection can be used again."""
        try:
            response.raw.read(65536, decode_content=False)
        except Exception:
            pass
        response.close()

    def _read_body(self, response) -> bytes:
        """Read a streamed body, at most MAX_BODY_BYTES; later reads of
        response.content get the same bytes. Raises _RejectedResponse past the
        cap. Anything that is not a real requests.Response (a test double)
        gives its .content."""
        if not isinstance(response, requests.Response):
            return response.content
        if response._content_consumed:
            return response.content
        too_big = f"         ⚠️  File is larger than {self.MAX_BODY_BYTES // (1024 * 1024)} MiB, skipped"
        length = response.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > self.MAX_BODY_BYTES:
            response.close()
            print(too_big, flush=True)
            raise _RejectedResponse("body too large")
        body = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            body += chunk
            if len(body) > self.MAX_BODY_BYTES:
                response.close()
                print(too_big, flush=True)
                raise _RejectedResponse("body too large")
        response._content = bytes(body)
        response._content_consumed = True
        return response._content

    def _body_of(self, response) -> bytes:
        """The response body, remembering the charset its Content-Type named."""
        content_type = str(getattr(response, "headers", {}).get("Content-Type") or "")
        match = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", content_type, re.IGNORECASE)
        self._last_charset = match.group(1) if match else None
        self._last_final_url = getattr(response, "url", None)
        return response.content

    # Latin-1 code points 0x80-0x9F that windows-1252 maps to other characters.
    _CP1252_OVER_LATIN1 = {
        b: bytes([b]).decode("cp1252") for b in range(0x80, 0xA0) if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)
    }

    # Not bs4's own pattern: it may cross into the next tag, and a page of
    # "<meta" and "charset=" then takes a minute.
    _DECLARED_CHARSET = re.compile(
        rb"<\s*meta[^<>]+?charset\s*=\s*[\"']?([^\s/;'\"<>]+)|\A\s*<\?xml[^<>]*?encoding=['\"]([^'\"<>]+)",
        re.IGNORECASE,
    )

    def _decode_text(self, content: bytes, charset: str | None = None, is_html: bool = False) -> str:
        """
        Decode a page, stylesheet or script without dropping characters.

        Tries, in order: a byte order mark, UTF-8, the charset the HTTP
        response named, the document's own declaration (<meta charset>,
        @charset), then windows-1252 (its five undefined bytes read as
        Latin-1). Valid UTF-8 is practically never Latin-1 text, and old
        servers labelled every response ISO-8859-1. Old European sites are
        mostly ISO-8859-1 and used to lose every accented letter. UTF-8 with a stray byte (a pasted
        windows-1252 quote) stays UTF-8 and loses only that byte.

        Args:
            content: The raw bytes.
            charset: The charset from the response's Content-Type, if any.
            is_html: Look for a <meta> declaration rather than @charset.
        """
        data, bom_encoding = EncodingDetector.strip_byte_order_mark(content)
        if is_html:
            # As far as bs4 looks: further down it can be an example or a script.
            match = self._DECLARED_CHARSET.search(data, 0, max(2048, len(data) // 20))
            declared = (match.group(1) or match.group(2)).decode("ascii", "replace") if match else None
        else:
            match = re.match(rb"\s*@charset\s+[\"']([\w.:-]+)[\"']", data, re.IGNORECASE)
            declared = match.group(1).decode("ascii") if match else None

        for candidate in (bom_encoding, "utf-8", charset, declared):
            if not candidate:
                continue
            try:
                name = codecs.lookup(candidate).name
            except (LookupError, ValueError):
                continue
            # No browser knows these, and punycode takes quadratic time.
            if name in ("punycode", "idna"):
                continue
            # As browsers do: latin-1 and ascii labels mean windows-1252, and
            # a UTF-16 label without a byte order mark means UTF-8.
            if name in ("latin-1", "iso8859-1", "ascii"):
                name = "cp1252"
            elif name.startswith(("utf-16", "utf-32")) and candidate != bom_encoding:
                name = "utf-8"
            try:
                return data.decode(name)
            except (UnicodeError, LookupError):  # LookupError: "hex" and others are no text encoding
                continue
        # At least as many valid multi-byte sequences as bad bytes: UTF-8
        # with a few stray bytes. Latin-1 text almost never forms one.
        text = data.decode("utf-8", errors="replace")
        bad = text.count("\ufffd")
        if sum(1 for c in text if c > "\x7f") - bad >= bad:
            return text
        # windows-1252 as browsers read it: the five bytes cp1252 leaves
        # undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D) keep their Latin-1 code
        # point instead of failing.
        return data.decode("latin-1").translate(self._CP1252_OVER_LATIN1)

    @staticmethod
    def _looks_like_markup(content: bytes) -> bool:
        """True when a body reads as HTML: text that opens with a tag, or
        names <html>, <head> or <body> near its start."""
        head = content[:1024]
        if b"\x00" in head:
            return False
        start = head.lstrip(b"\xef\xbb\xbf \t\r\n")
        return start.startswith(b"<") or re.search(rb"<(html|head|body)\b", head, re.I) is not None

    # Extensions of files that are never an HTML document.
    ASSET_EXTENSIONS = frozenset(
        {
            ".jpg",
            ".jpeg",
            ".png",
            ".gif",
            ".svg",
            ".webp",
            ".ico",
            ".bmp",
            ".tiff",
            ".woff",
            ".woff2",
            ".ttf",
            ".eot",
            ".otf",
            ".css",
            ".js",
            ".mjs",
        }
    )

    def _is_html_instead_of_asset(self, content: bytes, url: str) -> bool:
        """
        True when an image, font, script or stylesheet came back as an HTML
        document - Wayback answers some asset requests with its own page.
        """
        ext = os.path.splitext(urlparse(url).path.lower())[1]
        expects_asset = (
            ext in self.ASSET_EXTENSIONS
            or self._is_google_fonts_css(url)
            or self._referenced_kind(url) in ("stylesheet", "script", "image")
        )
        if not expects_asset:
            return False
        start = content[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        return start.startswith((b"<!doctype html", b"<html"))

    def _fetch_from_live_cdn(self, url: str) -> bytes | None:
        """Fetch a file Wayback does not have, if it lives on a well-known CDN.

        Anything not on LIVE_FALLBACK_HOSTS returns None without a request.
        The request always goes over https to the default port (http:// is
        upgraded, any other port refused). Redirects are not followed, so an
        allowed host cannot send the request anywhere else.
        """
        if not _host_matches(url, self.LIVE_FALLBACK_HOSTS):
            return None
        parsed = urlparse(url)
        try:
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme not in ("http", "https") or port not in (None, {"http": 80, "https": 443}[parsed.scheme]):
            return None
        url = parsed._replace(scheme="https", netloc=parsed.hostname or "").geturl()
        try:
            print(f"         🔄 Wayback failed, trying CDN: {url[:80]}...", flush=True)
            live_response = self.session.get(url, timeout=10, allow_redirects=False, stream=True)
            final = getattr(live_response, "url", None)
            if isinstance(final, str) and final and not _host_matches(final, self.LIVE_FALLBACK_HOSTS):
                live_response.close()
                return None
            if live_response.status_code != 200:
                live_response.close()
                return None
            self._read_body(live_response)
            content = self._body_of(live_response)
        except Exception:
            return None

        # Check if font file is corrupted
        if self._is_corrupted_font(content, url):
            normalized_url = self._normalize_url(url, self.config.base_url or "")
            self.corrupted_fonts.add(normalized_url)
            print("         ⚠️  Font file is corrupted (HTML error page) - will be removed from CSS", flush=True)
            return None

        print("         ✓ Downloaded from CDN (live fallback)", flush=True)
        return content

    def _get_file_type_from_url(self, url: str) -> str:
        """Get a human-readable file type from URL."""
        parsed = urlparse(url)
        path = parsed.path.lower()

        # Check for Google Fonts CSS files (they don't have .css extension)
        if self._is_google_fonts_css(url):
            return "CSS"

        if path.endswith(".html") or path.endswith(".htm") or not os.path.splitext(path)[1]:
            return "HTML"
        elif path.endswith(".css"):
            return "CSS"
        elif path.endswith(".js") or path.endswith(".mjs"):
            return "JavaScript"
        elif any(path.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico"]):
            return "Image"
        elif any(path.endswith(ext) for ext in [".woff", ".woff2", ".ttf", ".eot", ".otf"]):
            return "Font"
        elif path.endswith(".json"):
            return "JSON"
        elif path.endswith(".xml"):
            return "XML"
        else:
            return "Asset"

    def _unwrap_wayback(self, value: str) -> str:
        """
        The original address of a reference Wayback wrote in its own form.

        Used for references to another site that the archive does not
        download: /web/<ts>im_/https://cdn.other.com/x.png is a dead path
        offline and a Wayback request online, https://cdn.other.com/x.png is
        what the page had. Anything else comes back unchanged.
        """
        return self._extract_original_url_from_path(value) or value

    def _optimize_html(self, html: str) -> str:
        """Optimize HTML code."""
        if not self.config.optimize_html:
            return html

        try:
            import minify_html

            # minify-html is a Python 3.14+ compatible alternative to htmlmin
            # minify_html.minify() expects a string, not bytes
            return minify_html.minify(html, minify_js=False, minify_css=False)
        except Exception as e:
            print(f"Error optimizing HTML: {e}")
            return html

    def _minify_js(self, content: str) -> str:
        """Minify JavaScript."""
        if not self.config.minify_js:
            return content

        try:
            import rjsmin

            return rjsmin.jsmin(content)
        except Exception as e:
            print(f"Error minifying JS: {e}")
            return content

    def _check_and_remove_corrupted_fonts_in_css(self, css: str, base_url: str) -> str:
        """Proactively check font URLs in CSS and detect corrupted ones.

        This checks font files referenced in CSS to see if they're HTML error pages,
        even before they're queued for download.
        """
        # Probe the absolute URLs the stylesheet names, before the rewrite
        # turns them into local paths that no longer say which host they are
        # on. Only the @font-face rules: an .svg elsewhere is an image.
        font_extensions = (".woff", ".woff2", ".ttf", ".eot", ".otf", ".svg")
        self._probe_refusal = None
        probed = 0
        rules = "\n".join(self._FONT_FACE_BLOCK.findall(self._strip_css_comments(css)))
        for font_url in self._extract_css_urls(rules, base_url):
            if not font_url.lower().endswith(font_extensions):
                continue

            # Skip if already known corrupted or already probed this run
            if font_url in self.corrupted_fonts or font_url in self._probed_fonts:
                continue
            # A run that has tried its MAX_FILES asks for nothing more.
            if self.config.max_files and len(self.config.visited_urls) + probed >= self.config.max_files:
                break
            probed += 1
            self._probed_fonts.add(font_url)

            # Try to download and check if corrupted (with quick timeout).
            # _wayback_get applies the guards every Wayback fetch has; an
            # answer it rejects, like a bad capture, says nothing about the font.
            try:
                wayback_url = self._convert_to_wayback_url_with_timestamp(font_url)
                response = self._wayback_get(wayback_url, timeout=5)
                self._probe_refusal = self._refusal(response)
                if response.status_code == 200 and not self._bad_capture_reason(response):
                    if self._is_corrupted_font(response.content, font_url):
                        self.corrupted_fonts.add(font_url)
                        print(f"         ⚠️  Detected corrupted font in CSS: {os.path.basename(font_url)}", flush=True)
            except Exception as e:
                # If we can't check, skip - it will be checked when actually downloaded
                # Don't print errors here to avoid spam
                self._probe_refusal = self._refusal(e)
            if self._probe_refusal:
                # The other fonts would be refused too. They are queued, and
                # download() stops the run if the refusals go on.
                break

        return css

    # In every url() pattern below the reference starts on a non-space, and
    # spaces are matched after it only behind a closing quote (unquoted, they
    # are part of the reference). Otherwise \s* and the reference share a run
    # of spaces in every possible way, and an unclosed url( takes cubic time.

    # One src entry: url(), its format() and the comma joining it to the
    # entry before. [^"'()] keeps a match inside its own url().
    _FONT_SRC_ENTRY = re.compile(
        r'(,\s*)?url\s*\(\s*(?:(["\'])\s*)?((?:[^"\'()\s][^"\'()]*)?)(?(2)\2\s*)\)(?:\s*format\s*\([^)]*\))?',
        re.IGNORECASE,
    )
    _FONT_FACE_BLOCK = re.compile(r"@font-face\s*\{[^{}]*\}", re.IGNORECASE)

    @staticmethod
    def _tidy_font_src(block: str) -> str:
        """Drop the commas and empty src: an entry removal leaves behind."""
        block = re.sub(r",\s*,+", ",", block)
        block = re.sub(r",\s*(?=[;}])", "", block)
        block = re.sub(r"(src\s*:)\s*,", r"\1", block, flags=re.IGNORECASE)
        return re.sub(r"src\s*:\s*(?:;|(?=\}))", "", block, flags=re.IGNORECASE)

    @staticmethod
    def _font_ref_names(reference: str, font_url: str) -> bool:
        """
        True when a url() reference in a stylesheet names this font URL.

        The reference may still be the absolute URL, or the local path the
        rewrite wrote (../fonts/a.woff, fonts.gstatic.com/s/x.woff2), so it
        is compared on everything it names: host and path when absolute, the
        whole relative path otherwise. Query and fragment do not count.
        """
        ref = unquote(re.split(r"[?#]", reference.strip(), maxsplit=1)[0])
        font = urlparse(font_url)
        font_path = unquote(font.path)
        if not ref:
            return False
        if ref.startswith("//") or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", ref):
            parsed = urlparse("https:" + ref if ref.startswith("//") else ref)
            return (parsed.hostname or "").removeprefix("www.") == (font.hostname or "").removeprefix(
                "www."
            ) and unquote(parsed.path) == font_path
        if ref.startswith("/"):
            return ref == font_path
        tail = re.sub(r"^(?:\.\.?/)+", "", ref)
        # With no stylesheet to resolve against, a bare file name names only
        # a font with no folder: a.woff in /css/ is not /fonts/a.woff.
        if not tail or ("/" not in tail and "/" in font_path.lstrip("/")):
            return False
        return any(("/" + full).endswith("/" + tail) for full in (font_path.lstrip("/"), f"{font.netloc}{font_path}"))

    def _local_font_ref_names(self, reference: str, font_url: str, from_dir: str) -> bool | None:
        """
        Whether a page-relative reference names this font's local file.

        Answers None for a reference that is not page-relative, which
        _font_ref_names then judges.
        """
        ref = unquote(re.split(r"[?#]", reference.strip(), maxsplit=1)[0])
        if not ref or ref.startswith(("/", "//")) or self._HAS_SCHEME.match(ref):
            return None
        try:
            font_file = self._output_relative_url(self._get_local_path(font_url, "asset"))
        except Exception:
            return None
        return posixpath.normpath(posixpath.join(from_dir, ref)) == posixpath.normpath(font_file)

    def _remove_corrupted_fonts_from_css(self, css: str, css_url: str | None = None) -> str:
        """Remove references to corrupted font files from CSS.

        This prevents browsers from trying to load HTML error pages as fonts,
        which can break typography. Only @font-face blocks are touched, and a
        reference goes only when its whole path names a corrupted font: two
        fonts sharing a file name in different folders are different fonts.

        Args:
            css: The CSS, after _rewrite_css_urls.
            css_url: The URL of the stylesheet or page the CSS belongs to.
                Its relative references are resolved from that file's local
                folder; without it they are matched on their path alone.
        """
        if not self.corrupted_fonts:
            return css

        from_dir = None
        if css_url:
            try:
                from_dir = self._output_relative_url(self._get_local_path(css_url).parent)
            except Exception:
                from_dir = None

        def names(reference: str, font: str) -> bool:
            if from_dir is not None:
                local = self._local_font_ref_names(reference, font, from_dir)
                if local is not None:
                    return local
            return self._font_ref_names(reference, font)

        def drop_entry(match):
            if any(names(match.group(3), font) for font in self.corrupted_fonts):
                return ""
            return match.group(0)

        def clean_block(match):
            block = self._FONT_SRC_ENTRY.sub(drop_entry, match.group(0))
            return self._tidy_font_src(block) if block != match.group(0) else block

        return self._FONT_FACE_BLOCK.sub(clean_block, css)

    def _remove_legacy_font_formats_from_css(self, css: str) -> str:
        """Remove .eot and .svg font references from @font-face rules.

        These legacy formats are often corrupted (HTML error pages) in Wayback
        Machine, and modern browsers use .woff2, .woff or .ttf instead. A rule
        whose only sources are legacy keeps them: dropping them would leave
        the font with no source at all. Nothing outside @font-face changes.
        """

        def is_legacy(reference: str) -> bool:
            path = re.split(r"[?#]", reference, maxsplit=1)[0].lower()
            return path.endswith((".eot", ".svg"))

        def clean_block(match):
            block = match.group(0)
            entries = [m.group(3) for m in self._FONT_SRC_ENTRY.finditer(block)]
            if not any(is_legacy(e) for e in entries) or all(is_legacy(e) for e in entries):
                return block
            block = self._FONT_SRC_ENTRY.sub(lambda m: "" if is_legacy(m.group(3)) else m.group(0), block)
            return self._tidy_font_src(block)

        return self._FONT_FACE_BLOCK.sub(clean_block, css)

    def _minify_css(self, content: str) -> str:
        """Minify CSS."""
        if not self.config.minify_css:
            return content

        try:
            # rcssmin keeps the spaces calc() and @supports need; cssmin
            # turned calc(1px + -2px) into calc(1px+-2px), which is invalid.
            import rcssmin

            return rcssmin.cssmin(content)
        except Exception as e:
            print(f"Error minifying CSS: {e}")
            return content

    @staticmethod
    def _strip_css_comments(css: str) -> str:
        """The CSS without its comments: a commented-out rule loads nothing.

        CSS comments do not nest. Only the text up to the last "*/" is
        searched: past it, every "/*" would be followed to the end of the
        file in vain."""
        closed = css.rfind("*/") + 2 if "*/" in css else 0
        return re.sub(r"/\*.*?\*/", "", css[:closed], flags=re.DOTALL) + css[closed:]

    def _extract_css_urls(self, css: str, base_url: str) -> list[str]:
        """Extract URLs from CSS content."""
        urls: dict[str, None] = {}  # in order, each once
        css = self._strip_css_comments(css)

        # Extract @import URLs
        import_pattern = r'@import\s+(?:url\()?["\']?((?:[^"\'()]|\([^"\'()]*\))+)["\']?\)?'
        for match in re.finditer(import_pattern, css, re.IGNORECASE):
            import_url = match.group(1).strip()
            # Extract from wayback URLs
            original = self._extract_original_url_from_path(import_url)
            if original:
                import_url = original
            urls[self._normalize_url(import_url, base_url)] = None

        # Extract url() references (images, fonts, etc.)
        url_pattern = r'url\s*\(\s*(?:["\']\s*)?((?=\S)(?:[^"\'()]|\([^"\'()]*\))+)(?:["\']\s*)?\)'
        for match in re.finditer(url_pattern, css, re.IGNORECASE):
            css_url = match.group(1).strip()
            # Skip data URIs and special protocols
            if not css_url.startswith(("data:", "javascript:", "vbscript:", "#")):
                # Extract from wayback URLs
                original = self._extract_original_url_from_path(css_url)
                if original:
                    css_url = original
                # Convert relative paths to absolute URLs using base_url
                # This is critical for font files referenced with relative paths in CSS
                if css_url.startswith("/") and not css_url.startswith("//"):
                    # Absolute path from domain root - construct full URL
                    parsed_base = urlparse(base_url)
                    css_url = f"{parsed_base.scheme}://{parsed_base.netloc}{css_url}"
                urls[self._normalize_url(css_url, base_url)] = None

        return list(urls)

    def _rewrite_css_urls(self, css: str, base_url: str) -> str:
        """Rewrite URLs in CSS to relative paths."""

        def kind_of(match) -> str:
            """@import names a stylesheet; a bare url() names an asset, and
            the two want different extensions when the URL carries none."""
            before = match.start()
            while before and match.string[before - 1].isspace():
                before -= 1
            return "stylesheet" if match.string.endswith("@import", 0, before) else "asset"

        def follow_stored_name(match):
            """A relative url() is right as written, unless its file is stored
            under another name: .thumbs/a.png is _thumbs/a.png."""
            reference = match.group(1).strip()
            if "\\" in reference:
                return match.group(0)  # a CSS escape, not a folder separator
            normalized = self._normalize_url(reference, base_url)
            if not (self._is_internal_url(normalized) or self._is_squarespace_cdn(normalized)):
                return match.group(0)
            stored = self._make_relative_path(normalized, kind_of(match))
            parsed = urlparse(reference)
            if unquote(urlparse(stored).path) == posixpath.normpath(unquote(parsed.path)):
                return match.group(0)
            return f"url({stored}{'#' + parsed.fragment if parsed.fragment else ''})"

        def replace_css_url(match):
            """Rewrite a single CSS url() match to a relative local path."""
            full_match = match.group(0)
            url_part = match.group(1)

            # Extract original URL from wayback path
            original = self._extract_original_url_from_path(url_part)
            if original:
                url_part = original

            # Handle absolute paths starting with / in Google Fonts CSS files
            # These are relative to fonts.gstatic.com, not the site's domain
            if url_part.startswith("/") and not url_part.startswith("//"):
                # Check if this is a Google Fonts CSS file (base_url contains fonts.googleapis.com)
                if _host_matches(base_url, self.GOOGLE_FONTS_CSS_HOSTS):
                    # Convert to full Google Fonts URL
                    url_part = f"https://fonts.gstatic.com{url_part}"
                else:
                    # Regular absolute path - convert using base_url
                    parsed_base = urlparse(base_url)
                    url_part = f"{parsed_base.scheme}://{parsed_base.netloc}{url_part}"

            normalized = self._normalize_url(url_part, base_url)
            # Normalizing drops the fragment (sprite.svg#icon, filter.svg#f);
            # the reference keeps it.
            fragment = urlparse(url_part).fragment
            fragment = "#" + fragment if fragment else ""

            # Handle fonts.gstatic.com URLs - these need to be converted to local paths
            # to avoid CORS issues when loading from localhost
            is_google_font = _host_matches(normalized, self.GOOGLE_FONT_HOSTS)
            is_squarespace_cdn = self._is_squarespace_cdn(normalized)
            if self._is_internal_url(normalized) or is_google_font or is_squarespace_cdn:
                reference_kind = kind_of(match)
                if reference_kind == "stylesheet":
                    # Note it before the branch below, which does not run at
                    # all with relative links off - the imported stylesheet
                    # would then be downloaded as a page and rewritten as HTML.
                    # Only a stylesheet is worth pinning: recording "asset"
                    # would freeze the name for any later reference.
                    self._note_reference_kind(normalized, reference_kind)

                if self.config.make_internal_links_relative:
                    # _get_local_path knows where Google Fonts files are
                    # stored (css-<hash>.css for a stylesheet), so the link
                    # goes through it like any other.
                    new_path = self._make_relative_path(normalized, reference_kind)
                    return f"url({new_path}{fragment})"
                return f"url({normalized}{fragment})"

            # Another site's file: its own address, not the Wayback one
            if not original:
                return full_match
            value = match.group(1)
            if re.search(r"\s", value):
                # The extractor stops at whitespace, which only a quoted
                # url() can hold: strip the prefix and keep the quotes.
                quote = re.match(r"url\s*\(\s*([\"']?)", full_match, re.IGNORECASE).group(1)
                unwrapped = self._WAYBACK_WRAP.sub("", value, count=1)
                return f"url({quote}{unwrapped}{quote})" if quote and unwrapped != value else full_match
            return f"url({self._unwrap_wayback(value)})"

        def replace_bare_import(match):
            """Rewrite @import "path" - the form with no url() wrapper."""
            url_part = match.group(1).strip()
            if url_part.startswith(("data:", "javascript:", "#")):
                return match.group(0)

            original = self._extract_original_url_from_path(url_part)
            if original:
                url_part = original

            if url_part.startswith("/") and not url_part.startswith("//"):
                parsed_base = urlparse(base_url)
                url_part = f"{parsed_base.scheme}://{parsed_base.netloc}{url_part}"

            normalized = self._normalize_url(url_part, base_url)
            if not (
                self._is_internal_url(normalized)
                or self._is_squarespace_cdn(normalized)
                or self._is_google_fonts_css(normalized)
            ):
                return f'@import "{url_part}"' if original else match.group(0)

            # Note it before the branch below, which does not run with
            # relative links off - the import would then be downloaded as a
            # page and rewritten as HTML.
            self._note_reference_kind(normalized, "stylesheet")

            if not self.config.make_internal_links_relative:
                return f'@import "{normalized}"'
            return f'@import "{self._make_relative_path(normalized, "stylesheet")}"'

        # @import may name its stylesheet directly, with no url() around it.
        # _extract_css_urls already follows that form, so the file was being
        # downloaded and then left unreferenced while the archived stylesheet
        # kept pointing at the live site.
        css = re.sub(
            r'@import\s+["\']([^"\']+)["\']',
            replace_bare_import,
            css,
            flags=re.IGNORECASE,
        )

        # url() holding a path relative to the stylesheet. Braces and "<" are
        # those of a template that a script fills in.
        if self.config.make_internal_links_relative:
            css = re.sub(
                r"""url\s*\(\s*(?:["']\s*)?(?![a-z][a-z0-9+.-]*:|/)"""
                r"""([^"'()\s#{}<>](?:[^"'(){}<>]|\([^"'(){}<>]*\))*)(?:["']\s*)?\)""",
                follow_stored_name,
                css,
                flags=re.IGNORECASE,
            )

        # url() holding an absolute URL (Wayback form included) or a
        # root-relative path. One pass: a second pattern run after the first
        # re-matched the paths it had just written.
        css = re.sub(
            r'url\s*\(\s*["\']?((?:https?://|/)(?:[^"\'()]|\([^"\'()]*\))+)(?:["\']\s*)?\)',
            replace_css_url,
            css,
            flags=re.IGNORECASE,
        )

        return css

    def _extract_js_urls(self, js: str, base_url: str) -> list[str]:
        """Extract URLs from JavaScript content."""
        urls: dict[str, None] = {}  # in order, each once

        # More specific patterns to avoid false positives (like code snippets)
        patterns = [
            r'(?:fetch|XMLHttpRequest|axios\.get|axios\.post|\.load|\.ajax)\s*\(\s*["\']([^"\']+)["\']',  # Fetch/ajax calls
            r'\.src\s*=\s*["\']([^"\']+)["\']',  # src assignments
            r'\.href\s*=\s*["\']([^"\']+)["\']',  # href assignments
            r'url\s*[:=]\s*["\'](https?://[^"\']+)["\']',  # URL properties
            r'["\'](https?://[^"\']+)(?=["\'])',  # Asset URLs: those with a known extension, see below
        ]
        asset_extension = re.compile(r"\.(?:jpg|jpeg|png|gif|svg|webp|css|js|woff|woff2|ttf|eot|otf)")

        for pattern in patterns:
            for match in re.finditer(pattern, js):
                js_url = match.group(1).strip()
                # Searched on its own: inside the pattern, an unclosed string
                # was tried again from every extension in it.
                if pattern is patterns[-1] and not asset_extension.search(js_url, js_url.index("://") + 4):
                    continue
                # Skip if it looks like code, not a URL. A word test ("if")
                # threw away every .gif; code has spaces or braces. URLs may
                # hold parentheses and semicolons (File_(2).png, a.png;v=2).
                if re.search(r"[\s{}<>]", js_url):
                    continue
                if not js_url.startswith(("http://", "https://", "/")):
                    continue

                original = self._extract_original_url_from_path(js_url)
                if original:
                    js_url = original
                normalized = self._normalize_url(js_url, base_url)
                if normalized not in urls and self._is_internal_url(normalized):
                    urls[normalized] = None

        return list(urls)

    def _optimize_image(self, content: bytes, format: str = "JPEG") -> bytes:
        """Optimize image."""
        if not self.config.optimize_images:
            return content

        try:
            from io import BytesIO

            from PIL import Image

            img: Image.Image = Image.open(BytesIO(content))

            # Only re-encode a still image into the format it already is: a
            # favicon.ico came out as JPEG bytes, and an animated GIF as its
            # first frame.
            if (
                (img.format or "").upper() != format.upper()
                or getattr(img, "is_animated", False)
                or getattr(img, "n_frames", 1) > 1
            ):
                return content
            # A lossless WebP (VP8L chunk) would come back lossy. A stray
            # match elsewhere in the file only skips the optimization.
            if format.upper() == "WEBP" and b"VP8L" in content:
                return content

            # Colour profile and EXIF (orientation among it) shape how the
            # image looks, so they go into the new file.
            keep = {k: img.info[k] for k in ("icc_profile", "exif") if img.info.get(k)}

            # Convert only for JPEG (a CMYK one, say); PNG, GIF and WEBP keep
            # their mode and so their transparency. A CMYK profile does not
            # describe the RGB result, so it is not carried over.
            if format.upper() == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
                keep.pop("icc_profile", None)
            if format.upper() == "JPEG" and (img.info.get("progressive") or img.info.get("progression")):
                keep["progressive"] = True

            output = BytesIO()
            img.save(output, format=format, optimize=True, quality=85, **keep)
            optimized = output.getvalue()
            return optimized if len(optimized) < len(content) else content
        except Exception as e:
            print(f"Error optimizing image: {e}")
            return content

    @staticmethod
    def _split_srcset(srcset: str) -> list[tuple[str, str]]:
        """
        Split a srcset into (url, descriptor) candidates, as browsers do.

        A URL is a run of non-whitespace, so a comma inside it
        (Cloudinary's w_400,c_fill) stays part of it; candidates are
        separated by the comma after a descriptor or at the end of a URL.
        """
        candidates: list[tuple[str, str]] = []
        pos = 0
        while True:
            # None of these matches can fail: [\s,]* and [^,]* match the
            # empty string, and \S+ starts on the non-space character the
            # separators stopped at.
            separators = re.compile(r"[\s,]*").match(srcset, pos)
            assert separators is not None
            pos = separators.end()
            if pos >= len(srcset):
                return candidates
            url_match = re.compile(r"\S+").match(srcset, pos)
            assert url_match is not None
            url = url_match.group()
            pos += len(url)
            descriptor = ""
            if url.endswith(","):
                url = url.rstrip(",")
            else:
                descriptor_match = re.compile(r"[^,]*").match(srcset, pos)
                assert descriptor_match is not None
                descriptor = descriptor_match.group()
                pos += len(descriptor)
                descriptor = descriptor.strip()
            candidates.append((url, descriptor))

    def _rewrite_srcset(self, srcset: str, base_url: str, links_to_follow: list[str]) -> str:
        """Rewrite every srcset candidate to its local path and queue it."""
        srcset_parts = []
        for url_part, descriptor in self._split_srcset(srcset):
            item = f"{url_part} {descriptor}" if descriptor else url_part
            descriptor = f" {descriptor}" if descriptor else ""
            original_srcset = url_part
            # Extract wayback URL if present
            original = self._extract_original_url_from_path(url_part)
            if original:
                url_part = original

            normalized_srcset = self._normalize_url(url_part, base_url)
            is_squarespace_cdn = self._is_squarespace_cdn(normalized_srcset) or self._is_squarespace_cdn(
                original_srcset
            )

            if not (self._is_internal_url(normalized_srcset) or is_squarespace_cdn):
                # Another site's image: its own address, not the Wayback one
                srcset_parts.append(f"{self._unwrap_wayback(original_srcset)}{descriptor}" if original else item)
                continue

            # Queue for download
            if normalized_srcset not in self.config.visited_urls:
                links_to_follow.append(url_part)

            # Rewrite to local path
            if not self.config.make_internal_links_relative:
                self._note_reference_kind(normalized_srcset, "image")
                srcset_parts.append(f"{normalized_srcset}{descriptor}")
            else:
                relative_path = self._get_relative_link_path(normalized_srcset, "image")
                srcset_parts.append(f"{relative_path}{descriptor}")
        return ", ".join(srcset_parts)

    # Attributes that load or link to what they name. Other attributes (alt,
    # title, value, content) are text, even when the text is a URL.
    URL_ATTRS = frozenset(
        {
            "href",
            "src",
            "poster",
            "data",
            "action",
            "formaction",
            "cite",
            "background",
            "longdesc",
            "ping",
            "data-src",
            "data-srcset",
            "data-bg",
            "data-background",
            "data-lazy-src",
            "data-original",
            "data-href",
            "xlink:href",
        }
    )
    # <meta content> is a URL only for these names (property=, name= or itemprop=).
    URL_META_NAMES = frozenset(
        {
            "og:image",
            "og:image:url",
            "og:image:secure_url",
            "twitter:image",
            "twitter:image:src",
            "msapplication-tileimage",
            "image",
        }
    )
    _SRCSET_ATTRS = ("srcset", "imagesrcset", "data-srcset")

    # Text that only Wayback's own inline scripts contain. Plain "__wm" or
    # "wombat" also matched site variables, and "web.archive.org" any site
    # script that links to the archive.
    WAYBACK_INLINE_SCRIPT_TOKENS = ("__wm.", "_wm.wombat", "wombat.js", "/_static/js/", "archive_analytics")
    # Text of the comments Wayback adds around its toolbar and at the end of
    # the page, compared lowercased.
    WAYBACK_COMMENT_MARKERS = (
        "wayback",
        "web.archive.org",
        "file archived on",
        "playback timings",
        "internet archive",
    )
    _HAS_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
    # The Wayback part in front of an original http(s) address.
    _WAYBACK_WRAP = re.compile(r"^(?:(?:https?:)?//web\.archive\.org)?/web/\d+(?:[a-z]+_)?/(?=https?://)")
    # A Wayback-form http(s) address inside free text, such as a comment.
    _WAYBACK_URL_IN_TEXT = re.compile(r"(?:(?:https?:)?//web\.archive\.org)?/web/\d+(?:[a-z]+_)?/https?://[^\"'\s<>]+")

    def _is_url_attr(self, element, attr_name: str) -> bool:
        """True when this attribute of this element names something to load or follow."""
        if attr_name in self.URL_ATTRS:
            return True
        if element.name == "meta" and attr_name == "content":
            meta_name = element.get("property") or element.get("name") or element.get("itemprop") or ""
            return str(meta_name).lower() in self.URL_META_NAMES
        return False

    def _rewrite_conditional_comment_url(self, match, text: str, base_url: str, links_to_follow: list[str]) -> str:
        """The link to write for a Wayback-form address inside an IE conditional comment."""
        original = self._extract_original_url_from_path(match.group(0))
        if not original:
            return match.group(0)
        normalized = self._normalize_url(original, base_url)
        if not self._is_internal_url(normalized):
            return original
        if normalized not in self.config.visited_urls:
            links_to_follow.append(normalized)
        # The tag the address sits in says what it is (the extension may not).
        # No real tag is longer than 64 KB, and looking further back for each
        # address of a huge comment would add up.
        opened = text.rfind("<", max(0, match.start() - 65536), match.start())
        tag = re.compile(r"<\s*([a-zA-Z]+)").match(text, opened, match.start()) if opened >= 0 else None
        kind = {"script": "script", "link": "stylesheet", "img": "image"}.get(
            tag.group(1).lower() if tag else "", "asset"
        )
        if kind == "stylesheet":
            self._note_reference_kind(normalized, kind)
        if not self.config.make_internal_links_relative:
            return normalized
        return self._make_relative_path(normalized, kind)

    def _resolve_against_base(self, soup: BeautifulSoup, base_url: str) -> None:
        """
        Make the page-relative references of a page with <base href> absolute.

        Once the base is dropped, a reference the passes in _process_html
        leave as written (url(img/bg.png), <video poster>, <form action>)
        would resolve against the page's own file instead. Absolute, every
        pass treats it like any other URL: a local path when it is on the
        site, the base's host when it is not.
        """

        def resolve(value: str) -> str:
            value = value.strip()
            if (
                not value
                or value.startswith(("/", "#"))
                or self._HAS_SCHEME.match(value)
                or not self._SINGLE_URL.fullmatch(value)
            ):
                return value
            return urljoin(base_url, value)

        css_url = re.compile(
            r'url\s*\(\s*(?:(["\'])\s*)?((?=\S)(?:[^"\'()]|\([^"\'()]*\))+)(?(1)\1\s*)\)', re.IGNORECASE
        )

        def resolve_css(css: str) -> str:
            return css_url.sub(lambda m: f"url({m.group(1) or ''}{resolve(m.group(2))}{m.group(1) or ''})", css)

        for element in soup.find_all(True):
            for attr_name, value in list(element.attrs.items()):
                if not isinstance(value, str):
                    continue
                if attr_name in self._SRCSET_ATTRS:
                    element[attr_name] = ", ".join(
                        f"{resolve(url)} {descriptor}".rstrip() for url, descriptor in self._split_srcset(value)
                    )
                elif self._is_url_attr(element, attr_name):
                    element[attr_name] = resolve(value)
            style = element.get("style")
            if isinstance(style, str):
                element["style"] = resolve_css(style)
        for style_tag in soup.find_all("style"):
            if style_tag.string:
                style_tag.string = resolve_css(style_tag.string)

    # The longest <base href> a page's links are resolved against.
    MAX_BASE_LENGTH = 2048

    def _process_html(self, html: str, base_url: str) -> tuple[str, list[str]]:
        """Process HTML content and extract links."""
        self._current_page_url = base_url
        soup = BeautifulSoup(html, "lxml")
        links_to_follow: list[str] = []

        # <base href> changes what relative references resolve against, so
        # resolve against it. The links written below are relative to the
        # page's own file, and a base left in the output would re-base them.
        base_tag = soup.find("base", href=True)
        if base_tag is not None:
            # Every relative link grows by the length of the base, so a long one
            # multiplies the page in memory. No real address is that long.
            if len(_attr_text(base_tag, "href")) <= self.MAX_BASE_LENGTH:
                base_url = self._normalize_url(_attr_text(base_tag, "href"), base_url)
            del base_tag["href"]
            if not base_tag.attrs:
                base_tag.decompose()
            self._resolve_against_base(soup, base_url)

        # Remove Wayback Machine banner, scripts, and styles
        elements_to_remove = []
        for element in soup.find_all(["iframe", "div", "script", "link"], id=True):
            if element is None:
                continue
            try:
                element_id = element.get("id")
                if element_id and any(
                    banner_id in str(element_id).lower()
                    for banner_id in ["wm-ipp", "wm-bipp", "wm-toolbar", "wm-ipp-base"]
                ):
                    elements_to_remove.append(element)
            except (AttributeError, TypeError):
                continue
        for element in elements_to_remove:
            element.decompose()

        # Remove wayback machine script tags by src
        # But preserve cookie consent scripts (cookieyes, etc.) even if they come from external CDNs
        for script in soup.find_all("script", src=True):
            src = _attr_text(script, "src")
            # Preserve cookie consent scripts
            if "cookieyes" in src.lower() or "cookie-consent" in src.lower():
                continue
            # The toolbar is served from archive.org outside /web/ (today
            # web-static.archive.org/_static/). The page's own scripts replay
            # through web.archive.org/web/..., so that host alone says
            # nothing: matching it deleted the site's scripts. A bare
            # /static/js/ is the site's own (create-react-app bundles).
            parsed_src = urlparse(src)
            is_archive_host = (parsed_src.hostname or "").endswith("archive.org")
            if (
                (is_archive_host and not parsed_src.path.startswith("/web/"))
                or src.startswith("/_static/")
                or "bundle-playback.js" in src
                or "wombat.js" in src
                or "ruffle.js" in src
            ):
                script.decompose()

        # Remove wayback machine link tags by href (but keep internal links that need processing)
        for link in soup.find_all("link", href=True):
            if link is None:
                continue
            href = link.get("href", "")
            if not href:
                continue
            # Only remove wayback machine banner/styles, not internal assets that need processing
            if "banner-styles.css" in href or "iconochive.css" in href or "web-static.archive.org" in href:
                link.decompose()
            # For /web/ paths, we'll process them below, don't remove here

        # Remove wayback-specific meta tags and scripts
        for meta in soup.find_all("meta"):
            if meta is None:
                continue
            meta_property = meta.get("property")
            meta_content = meta.get("content", "")
            if meta_property == "og:url" and meta_content and "web.archive.org" in str(meta_content):
                meta.decompose()

        # Remove the inline scripts Wayback injects (__wm.init, __wm.wombat,
        # archive_analytics, its Ruffle loader). A site script that only
        # names web.archive.org or a "wombat" variable is the site's own.
        for script in soup.find_all("script"):
            if script.string:
                script_content = script.string
                if any(token in script_content for token in self.WAYBACK_INLINE_SCRIPT_TOKENS) or (
                    "RufflePlayer" in script_content and "archive.org" in script_content
                ):
                    script.decompose()

        # Add Static object stub if needed (for Squarespace sites)
        # Check if any script references Static but it's not defined
        needs_static_stub = False
        for script in soup.find_all("script"):
            if script.string and ("Static." in script.string or "window.Static" in script.string):
                needs_static_stub = True
                break

        if needs_static_stub:
            # Find the first script tag and add stub before it, or add after SQUARESPACE_ROLLUPS if present
            first_script = soup.find("script")
            if first_script:
                static_script = soup.new_tag("script")
                static_script.string = "window.Static = window.Static || {}; window.Static.SQUARESPACE_CONTEXT = window.Static.SQUARESPACE_CONTEXT || { showAnnouncementBar: false };"
                # Try to insert after SQUARESPACE_ROLLUPS script if it exists
                rollups_script = None
                for script in soup.find_all("script"):
                    if script.string and "SQUARESPACE_ROLLUPS" in script.string:
                        rollups_script = script
                        break
                if rollups_script:
                    rollups_script.insert_after(static_script)
                else:
                    first_script.insert_before(static_script)

        # Remove the comments Wayback adds (toolbar markers, the archive
        # notice and playback timings). The site's own stay: IE conditional
        # comments load scripts and styles, Knockout reads <!-- ko --> as code.
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            if comment.strip().startswith("[if"):
                # An IE conditional comment is markup: Wayback rewrote the
                # addresses inside it like any other, so point them back.
                original_text = str(comment)

                def rewrite(m: re.Match[str], t: str = original_text) -> str:
                    return self._rewrite_conditional_comment_url(m, t, base_url, links_to_follow)

                text = self._WAYBACK_URL_IN_TEXT.sub(rewrite, original_text)
                if text != comment:
                    comment.replace_with(Comment(text))
            elif any(marker in comment.lower() for marker in self.WAYBACK_COMMENT_MARKERS):
                comment.extract()

        # Remove trackers and analytics
        if self.config.remove_trackers:
            for script in soup.find_all("script", src=True):
                if script is None:
                    continue
                script_src = _attr_text(script, "src")
                if script_src and self._is_tracker(script_src):
                    script.decompose()

            # Remove inline tracking scripts (Google Analytics, gtag, dataLayer)
            # Note: Cookie consent scripts (like cookieyes) are preserved as they're part of site functionality
            for script in soup.find_all("script"):
                if script.string:
                    script_text = script.string.lower()
                    # Only remove tracking scripts, not cookie consent functionality
                    if any(marker in script_text for marker in self.TRACKER_INLINE_MARKERS):
                        # Skip cookieyes and cookie consent scripts - preserve them
                        if "cookieyes" not in script_text and "cookie consent" not in script_text:
                            script.decompose()

            # Note: Cookie popups and consent UI are preserved - they're part of site functionality

        # Remove ads
        if self.config.remove_ads:
            for element in soup.find_all(["script", "iframe", "img"], src=True):
                if self._is_ad(_attr_text(element, "src")):
                    element.decompose()

        # Remove external iframes
        if self.config.remove_external_iframes:
            for iframe in soup.find_all("iframe", src=True):
                if not self._is_internal_url(self._unwrap_wayback(_attr_text(iframe, "src"))):
                    iframe.decompose()

        # Process frames (<frame src="...">) and internal iframes
        # Frame-based pages (using <frameset>/<frame>) won't render without their frame content
        for frame in soup.find_all(["frame", "iframe"], src=True):
            src = _attr_text(frame, "src")
            if not src:
                continue
            # Extract wayback URL first
            original = self._extract_original_url_from_path(src)
            if original:
                src = original
            # Keep original URL with query strings for downloading
            original_url = src
            # Normalize for checking and final output
            normalized_url = self._normalize_url(src, base_url)

            if self._is_internal_url(normalized_url):
                if self.config.make_internal_links_relative:
                    # Frame content is HTML pages
                    frame["src"] = self._get_relative_link_path(normalized_url, "page")
                else:
                    frame["src"] = normalized_url

                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(original_url)
            else:
                frame["src"] = self._unwrap_wayback(_attr_text(frame, "src"))

        # Process links. The walk covers every element, to know which are, or are
        # inside, a floating-buttons container or an icon group: a walk up from
        # each link instead is quadratic on deeply nested pages.
        floating: set[int] = set()
        icon_group: set[int] = set()
        for link in soup.find_all(True):
            # Inside a link that is gone. Not link.decomposed: on a live tag it
            # searches the whole subtree for a child of that name.
            if "_decomposed" in vars(link):
                continue
            classes = _attr_text(link, "class").lower()
            if id(link.parent) in floating or "botonesflotantes" in classes or "sp-footeredu" in _attr_text(link, "id"):
                floating.add(id(link))
            if id(link.parent) in icon_group or "icons-group" in classes:
                icon_group.add(id(link))
            if link.name != "a":
                continue
            href = _attr_text(link, "href")
            if not href:
                continue
            # A same-page fragment or a script link names no other page.
            if href.startswith("#") or href.strip().lower().startswith(("javascript:", "data:", "blob:", "about:")):
                continue

            # Check if this link is inside a floating buttons container BEFORE processing
            is_floating_button = id(link.parent) in floating

            # For floating button links, preserve them as-is (don't process wayback URLs)
            if is_floating_button:
                # Extract wayback URL from href if present, but preserve tel:/mailto: protocols
                if (
                    href.startswith("https://web.archive.org/web/")
                    or href.startswith("http://web.archive.org/web/")
                    or href.startswith("/web/")
                ):
                    # Extract protocol-relative URL from wayback path (e.g., /web/TIMESTAMP/tel:xxx)
                    wayback_protocol_pattern = r"/web/\d+[a-z]*/(tel:|mailto:|whatsapp:)(.+)"
                    match = re.search(wayback_protocol_pattern, href)
                    if match:
                        protocol = match.group(1)
                        path = match.group(2)
                        # Remove query params if present in the path
                        if "?" in path:
                            path = path.split("?")[0]
                        href = protocol + path
                        link["href"] = href
                    else:
                        # Check if it's a direct mailto: link in wayback URL
                        # Handle both relative (/web/TIMESTAMP/mailto:...) and absolute (https://web.archive.org/web/TIMESTAMP/mailto:...)
                        mailto_direct_patterns = [
                            r"/web/\d+[a-z]*/(mailto:[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})",
                            r"https?://web\.archive\.org/web/\d+[a-z]*/(mailto:[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})",
                        ]
                        mailto_extracted = False
                        for pattern in mailto_direct_patterns:
                            mailto_direct_match = re.search(pattern, href)
                            if mailto_direct_match:
                                href = mailto_direct_match.group(1)
                                link["href"] = href
                                mailto_extracted = True
                                break

                        if not mailto_extracted:
                            # Check if it's an email address hidden in an https:// URL
                            # Pattern: /web/TIMESTAMP/https://domain.com/email@domain.com
                            mailto_pattern = (
                                r"/web/\d+[a-z]*/https?://[^/]+/([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})"
                            )
                            mailto_match = re.search(mailto_pattern, href)
                            if mailto_match:
                                email = mailto_match.group(1)
                                href = f"mailto:{email}"
                                link["href"] = href
                            else:
                                # Try regular extraction
                                original = self._extract_original_url_from_path(href)
                                if original:
                                    # Check if extracted URL looks like an email address (domain.com/email@domain.com -> mailto:)
                                    if "@" in original and "/" in original and not original.startswith("mailto:"):
                                        email_part = original.split("/")[-1]
                                        if "@" in email_part:
                                            href = f"mailto:{email_part}"
                                            link["href"] = href
                                    else:
                                        href = original
                                        link["href"] = href
                # Skip further processing for floating buttons - preserve them
                continue

            # Extract wayback URL first (for non-floating-button links)
            original = self._extract_original_url_from_path(href)
            if original:
                href = original
            # Keep original URL with query strings for downloading - normalize later for file paths
            original_url = href
            # Normalize only for checking if internal/external
            parsed_original = urlparse(original_url)
            normalized_for_check = parsed_original._replace(fragment="", query="").geturl()
            # Check if internal using normalized version
            is_internal = self._is_internal_url(normalized_for_check)

            # Handle contact links (but preserve floating buttons and icon groups - already handled above)
            # Check if link is in an icon group before removing contact links
            is_in_icon_group = id(link.parent) in icon_group

            if (
                self.config.remove_clickable_contacts
                and self._is_contact_link(original_url)
                and not is_floating_button
                and not is_in_icon_group
            ):
                if self.config.remove_external_links_remove_anchors:
                    link.decompose()
                else:
                    link["href"] = "#"
                continue

            # Handle external links (but preserve floating button contact links and contact links when not removing them)
            if not is_internal:
                # Preserve contact links (tel:, mailto:) when remove_clickable_contacts is False
                if self._is_contact_link(original_url) and not self.config.remove_clickable_contacts:
                    # Update href to the extracted URL (removes wayback prefix)
                    link["href"] = original_url
                    continue

                # Don't remove/modify contact links in floating buttons
                if is_floating_button and self._is_contact_link(original_url):
                    # Keep the original href for floating button contact links
                    continue

                # Preserve button links (sppb-btn classes) - these are styled buttons that should remain functional
                link_classes = link.get("class")
                if link_classes and isinstance(link_classes, list):
                    link_classes_str = " ".join(link_classes)
                elif link_classes:
                    link_classes_str = str(link_classes)
                else:
                    link_classes_str = ""

                is_button_link = "sppb-btn" in link_classes_str or "btn" in link_classes_str
                if is_button_link:
                    # Preserve button links - just clean up the href (remove wayback prefix)
                    link["href"] = original_url
                    continue

                # Preserve links in icon groups (sppb-icons-group-list) - these are social media icons
                if is_in_icon_group:
                    # Preserve icon group links - just clean up the href (remove wayback prefix)
                    link["href"] = original_url
                    continue

                if self.config.remove_external_links_remove_anchors:
                    link.decompose()
                elif self.config.remove_external_links_keep_anchors:
                    # Drop the link but keep what it wrapped: text, images, markup
                    # A hidden tag prints its children only. unwrap() gives the same
                    # page, in time quadratic in the number of children.
                    link.hidden = True
                    link.attrs = {"id": str(id(link))}  # bs4 compares tags by content, recursively
                    # What it held is no longer inside a container.
                    floating.discard(id(link))
                    icon_group.discard(id(link))
                else:
                    link["href"] = original_url
                continue

            # Process internal links - normalize for final HTML output
            normalized_url = self._normalize_url(original_url, base_url)
            # Normalizing drops the fragment; the link keeps it.
            fragment = "#" + parsed_original.fragment if parsed_original.fragment else ""
            if self.config.make_internal_links_relative:
                # Use _get_relative_link_path to ensure links match saved file paths
                relative_path = self._get_relative_link_path(normalized_url, "page")
                link["href"] = relative_path + fragment
            else:
                if self.config.make_non_www or self.config.make_www:
                    link["href"] = normalized_url + fragment

            # Add to links to follow - use original URL with query strings for downloading
            # Track by normalized URL to avoid downloading same file multiple times
            if normalized_url not in self.config.visited_urls:
                links_to_follow.append(original_url)

        # <meta http-equiv="refresh" content="5; url=...">: a redirect page.
        # Rewrite its target like a link and keep the delay.
        for meta in soup.find_all("meta", content=True):
            if str(meta.get("http-equiv", "")).lower() != "refresh":
                continue
            refresh = _attr_text(meta, "content").strip()
            match = re.match(r"(\d+)\s*[;,]\s*url\s*=\s*", refresh, re.IGNORECASE)
            if not match:
                continue
            delay, target = match.group(1), refresh[match.end() :]
            # One quote at either end, matching or not.
            target = target[1:] if target.startswith(("'", '"')) else target
            target = target[:-1] if target.endswith(("'", '"')) else target
            target = self._extract_original_url_from_path(target) or target
            normalized_url = self._normalize_url(target, base_url)
            if self._is_internal_url(normalized_url):
                # Normalizing drops the fragment; the redirect keeps it.
                fragment = urlparse(target).fragment
                fragment = "#" + fragment if fragment else ""
                if self.config.make_internal_links_relative:
                    target = self._get_relative_link_path(normalized_url, "page") + fragment
                else:
                    target = normalized_url + fragment
                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(normalized_url)
            meta["content"] = f"{delay}; url={target}"

        # Process images
        for img in soup.find_all("img", src=True):
            src = _attr_text(img, "src")
            # Keep original src before processing (for Squarespace CDN detection)
            original_src = src
            # Extract wayback URL first
            original = self._extract_original_url_from_path(src)
            if original:
                src = original
            # Keep original URL with query strings for downloading
            original_url = src
            # Normalize for checking and final output
            normalized_url = self._normalize_url(src, base_url)

            # Check if it's Squarespace CDN (should be downloaded even though external)
            is_squarespace_cdn = self._is_squarespace_cdn(normalized_url) or self._is_squarespace_cdn(original_src)

            if self._is_internal_url(normalized_url) or is_squarespace_cdn:
                if self.config.make_internal_links_relative:
                    img["src"] = self._get_relative_link_path(normalized_url, "image")
                else:
                    img["src"] = normalized_url

                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(original_url)
            else:
                img["src"] = self._unwrap_wayback(original_src)

        # Process HTML background attributes (legacy <body>, <table>, <td>, <tr>, <th>)
        for elem in soup.find_all(["body", "table", "td", "tr", "th"], attrs={"background": True}):
            bg = _attr_text(elem, "background")
            if not bg:
                continue
            original = self._extract_original_url_from_path(bg)
            if original:
                bg = original
            original_url = bg
            normalized_url = self._normalize_url(bg, base_url)
            if self._is_internal_url(normalized_url):
                if self.config.make_internal_links_relative:
                    elem["background"] = self._get_relative_link_path(normalized_url, "image")
                else:
                    elem["background"] = normalized_url
                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(original_url)
            else:
                elem["background"] = self._unwrap_wayback(_attr_text(elem, "background"))

        # Process srcset everywhere (img, picture > source, link
        # imagesrcset, lazy-load data-srcset): every candidate is rewritten
        # and downloaded, since the browser may pick any of them over src.
        for attr_name in ("srcset", "imagesrcset", "data-srcset"):
            for element in soup.find_all(None, {attr_name: True}):
                srcset = element.get(attr_name, "")
                if isinstance(srcset, str) and srcset.strip():
                    element[attr_name] = self._rewrite_srcset(srcset, base_url, links_to_follow)

        # Process CSS links
        for link in soup.find_all("link", rel="stylesheet", href=True):
            href = _attr_text(link, "href")
            if not href:
                continue
            # Keep original href before processing (for Google Fonts detection)
            original_href = href
            # Extract wayback URL first
            original = self._extract_original_url_from_path(href)
            if original:
                href = original
            # Keep original URL with query strings for downloading
            original_url = href
            # Normalize for checking and final output
            normalized_url = self._normalize_url(href, base_url)

            # Handle external links (e.g., Google Fonts, Squarespace CDN)
            # For Google Fonts and Squarespace CDN files available on Wayback Machine, download them
            # to ensure fonts and styles load correctly locally
            if not self._is_internal_url(normalized_url):
                # Check if this is a Google Fonts CSS file available on Wayback Machine
                # The original_href might be a wayback path like //web.archive.org/web/...cs_/http://fonts.googleapis.com/...
                is_google_font = _host_matches(normalized_url, self.GOOGLE_FONTS_CSS_HOSTS) or _host_matches(
                    original_href, self.GOOGLE_FONTS_CSS_HOSTS
                )
                is_squarespace_cdn = self._is_squarespace_cdn(normalized_url) or self._is_squarespace_cdn(original_href)

                if is_google_font or is_squarespace_cdn:
                    # Extract original URL from wayback path if present (use original_href which has the wayback path)
                    original_resource_url = self._extract_original_url_from_path(original_href)
                    if not original_resource_url:
                        # If extraction failed, try using the already-extracted href
                        original_resource_url = (
                            href
                            if (is_google_font and _host_matches(href, self.GOOGLE_FONTS_CSS_HOSTS))
                            or (is_squarespace_cdn and self._is_squarespace_cdn(href))
                            else None
                        )
                    if original_resource_url:
                        # Add to queue to download from Wayback Machine
                        links_to_follow.append(original_resource_url)
                        resource_type = "Google Fonts CSS" if is_google_font else "Squarespace CDN"
                        print(
                            f"         📥 Queued {resource_type} for download: {original_resource_url[:80]}...",
                            flush=True,
                        )
                        # Point the HTML at the file _get_local_path stores
                        # it as (for Google Fonts, css-<hash of query>.css).
                        if self.config.make_internal_links_relative:
                            target = original_resource_url
                            if not is_google_font:
                                target = urlparse(target)._replace(fragment="", query="").geturl()
                            link["href"] = self._get_relative_link_path(target, "asset")
                        else:
                            link["href"] = self._to_relative_path(
                                self._output_relative_url(self._get_local_path(original_resource_url))
                            )
                        continue

                # A stylesheet is part of the page, not a link to another
                # site: the external-link flags leave it. Drop the Wayback
                # prefix, which points nowhere offline.
                link["href"] = normalized_url if normalized_url.startswith(("http://", "https://")) else href
                continue

            # Note what this is before the branch: with relative links off
            # nothing below records it, and the download loop would treat an
            # extensionless stylesheet as a page.
            self._note_reference_kind(normalized_url, "stylesheet")

            if self.config.make_internal_links_relative:
                # CSS files are assets, preserve extension
                link["href"] = self._get_relative_link_path(normalized_url, "stylesheet")
            else:
                link["href"] = normalized_url

            if normalized_url not in self.config.visited_urls:
                links_to_follow.append(original_url)

        # Process script tags
        for script in soup.find_all("script", src=True):
            if script is None:
                continue
            src = _attr_text(script, "src")
            if not src:
                continue
            # Extract wayback URL first
            original = self._extract_original_url_from_path(src)
            if original:
                src = original
            # Keep original URL with query strings for downloading
            original_url = src
            # Normalize for checking and final output
            normalized_url = self._normalize_url(src, base_url)

            if self._is_internal_url(normalized_url):
                self._note_reference_kind(normalized_url, "script")

                if self.config.make_internal_links_relative:
                    # JavaScript files are assets, preserve extension
                    script["src"] = self._get_relative_link_path(normalized_url, "script")
                else:
                    script["src"] = normalized_url

                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(original_url)
            else:
                script["src"] = self._unwrap_wayback(_attr_text(script, "src"))

        # Process SVG use elements with xlink:href attributes
        for use_elem in soup.find_all("use"):
            xlink_href = use_elem.get("xlink:href") or use_elem.get("href")
            original_xlink = str(xlink_href) if xlink_href else ""
            if xlink_href:
                # Extract wayback URL if present
                original = self._extract_original_url_from_path(str(xlink_href))
                if original:
                    xlink_href = original
                # Remove wayback paths from xlink:href - just keep the fragment/anchor
                # Format: /web/20250818034506im_/https://qqnailspa.com/#email-icon -> #email-icon
                if "/web/" in original_xlink:
                    # Extract just the fragment part
                    if "#" in str(xlink_href):
                        target, fragment = str(xlink_href).split("#", 1)
                        fragment = "#" + fragment
                        # Remove query params from fragment if present
                        if "?" in fragment:
                            fragment = fragment.split("?")[0]
                        # <use> can only point into an SVG document. A page
                        # URL means a symbol on this page; anything else is a
                        # sprite file, which is kept and downloaded.
                        normalized_target = self._normalize_url(target, base_url)
                        if (
                            target
                            and not self._is_html_url(normalized_target)
                            and self._is_internal_url(normalized_target)
                        ):
                            if self.config.make_internal_links_relative:
                                fragment = self._get_relative_link_path(normalized_target, "image") + fragment
                            else:
                                fragment = normalized_target + fragment
                            if normalized_target not in self.config.visited_urls:
                                links_to_follow.append(normalized_target)
                        elif target and not self._is_internal_url(normalized_target):
                            # A sprite on another host keeps its address
                            fragment = target + fragment
                        use_elem["xlink:href"] = fragment
                        if use_elem.get("href"):
                            use_elem["href"] = fragment
                    elif str(xlink_href).startswith("#"):
                        # Already a fragment, just clean it
                        fragment = str(xlink_href).split("?")[0] if "?" in str(xlink_href) else str(xlink_href)
                        use_elem["xlink:href"] = fragment
                        if use_elem.get("href"):
                            use_elem["href"] = fragment

        # Process other link tags (favicon, etc.) - but skip stylesheets as they're handled above
        for link in soup.find_all("link", href=True):
            if link is None:
                continue
            link_rel = link.get("rel")
            # Skip stylesheets as they're already processed above
            if link_rel and (link_rel == ["stylesheet"] or (isinstance(link_rel, list) and "stylesheet" in link_rel)):
                continue
            href = _attr_text(link, "href")
            if not href:
                continue
            # Extract wayback URL first
            original = self._extract_original_url_from_path(href)
            if original:
                href = original
            normalized_url = self._normalize_url(href, base_url)

            is_squarespace_cdn = self._is_squarespace_cdn(normalized_url)
            if self._is_internal_url(normalized_url) or is_squarespace_cdn:
                if self.config.make_internal_links_relative:
                    link["href"] = self._make_relative_path(normalized_url)
                else:
                    link["href"] = normalized_url

                if normalized_url not in self.config.visited_urls:
                    links_to_follow.append(normalized_url)
            else:
                link["href"] = self._unwrap_wayback(_attr_text(link, "href"))

        # Process inline styles (background-image, etc.)
        for element in soup.find_all(style=True):
            style = _attr_text(element, "style")
            # Extract URLs from inline styles
            style_urls = self._extract_css_urls(style, base_url)
            for style_url in style_urls:
                is_squarespace_cdn = self._is_squarespace_cdn(style_url)
                if style_url not in self.config.visited_urls and (
                    self._is_internal_url(style_url) or is_squarespace_cdn
                ):
                    links_to_follow.append(style_url)

            # Rewrite URLs in inline styles. This is the same job
            # _rewrite_css_urls already does for <style> blocks and .css files.
            # The hand-rolled version that used to live here only matched
            # Wayback-form URLs, so a plain url(http://site/bg.png) was
            # downloaded but never repointed at the local copy - the archived
            # page kept calling out to the live site.
            if "web.archive.org" in style or "/web/" in style or "url(" in style.lower():
                new_style = self._rewrite_css_urls(style, base_url)
                # Remove references to corrupted fonts from inline styles
                new_style = self._remove_corrupted_fonts_from_css(new_style, self._current_page_url)
                element["style"] = new_style

        # Process <style> tags in HTML (not just inline styles)
        for style_tag in soup.find_all("style"):
            if style_tag.string:
                css_content = style_tag.string
                # Extract URLs from style tag content
                style_urls = self._extract_css_urls(css_content, base_url)
                for style_url in style_urls:
                    is_squarespace_cdn = self._is_squarespace_cdn(style_url)
                    if style_url not in self.config.visited_urls and (
                        self._is_internal_url(style_url) or is_squarespace_cdn
                    ):
                        links_to_follow.append(style_url)

                # Rewrite URLs in style tag CSS
                css_content = self._rewrite_css_urls(css_content, base_url)
                # Remove references to corrupted fonts
                css_content = self._remove_corrupted_fonts_from_css(css_content, self._current_page_url)
                style_tag.string = css_content

        # The two passes below rewrite URLs left in any attribute. Whatever
        # they point at locally has to be downloaded too, except navigation
        # (<a>, <form>, <base>, <link>), which the passes above handle.
        def rewrite_attr_url(element, attr_name, attr_value):
            # Extract original URL if it's a wayback path
            original = self._extract_original_url_from_path(attr_value)
            if original:
                attr_value = original

            # Normalize and convert to relative path if internal or Squarespace CDN
            normalized = self._normalize_url(attr_value, base_url)
            is_sqcdn_norm = self._is_squarespace_cdn(normalized)
            if not (self._is_internal_url(normalized) or is_sqcdn_norm):
                # Another site's file: its own address, not the Wayback one
                if original:
                    element[attr_name] = attr_value
                return
            # Normalizing drops the fragment (#team, a sprite's #icon); the
            # attribute keeps it.
            fragment = urlparse(attr_value).fragment
            fragment = "#" + fragment if fragment else ""
            kind = "image" if attr_name == "poster" or element.name in ("img", "image", "input") else "asset"
            if self.config.make_internal_links_relative:
                element[attr_name] = self._get_relative_link_path(normalized, kind) + fragment
            else:
                # Keep normalized URL but ensure it uses the correct scheme
                element[attr_name] = normalized + fragment
                if kind == "image":
                    self._note_reference_kind(normalized, kind)
            if element.name not in ("a", "form", "base", "link") and normalized not in self.config.visited_urls:
                links_to_follow.append(attr_value)

        # Process data-* attributes that contain URLs (e.g., data-video_src, data-src, data-href, etc.)
        # Convert domain URLs to relative paths to match Wayback Machine behavior
        for element in soup.find_all(True):  # All elements
            if not hasattr(element, "attrs") or not element.attrs:
                continue
            for attr_name, attr_value in list(element.attrs.items()):
                if (
                    attr_name.startswith("data-")
                    and isinstance(attr_value, str)
                    and self._is_single_url_attr(attr_name, attr_value)
                ):
                    # Check if attribute contains a domain URL
                    if (self.config.domain and self.config.domain in attr_value) or self._is_squarespace_cdn(
                        attr_value
                    ):
                        rewrite_attr_url(element, attr_name, attr_value.strip())

        # Convert any remaining domain references in text content and attributes to relative paths
        # This handles cases where domain URLs appear in href, src, or other attributes
        # The page's host, not the <base> one: a base on another host would
        # otherwise stop this pass from seeing the site's own URLs.
        base_domain = urlparse(self._current_page_url).netloc.lower().removeprefix("www.")

        for element in soup.find_all(True):  # All elements
            for attr_name, attr_value in list(element.attrs.items()):
                if not (isinstance(attr_value, str) and self._is_single_url_attr(attr_name, attr_value)):
                    continue
                attr_value = attr_value.strip()
                # Text that reads like a URL (alt, title, an input's value,
                # a meta description) is shown, not loaded: leave it, but a
                # Wayback-form address still gets its original back.
                if not (attr_name.startswith("data-") or self._is_url_attr(element, attr_name)):
                    unwrapped = self._unwrap_wayback(attr_value)
                    if unwrapped != attr_value:
                        element[attr_name] = unwrapped
                    continue
                if (
                    base_domain in attr_value.lower()
                    or self._is_squarespace_cdn(attr_value)
                    or "web.archive.org" in attr_value
                    or attr_value.startswith("/web/")
                ):
                    # Check if it's a full URL with the domain or a Squarespace CDN URL
                    is_squarespace_cdn = self._is_squarespace_cdn(attr_value)
                    if (
                        attr_value.startswith(("http://", "https://", "/web/"))
                        or is_squarespace_cdn
                        or "web.archive.org" in attr_value
                    ):
                        rewrite_attr_url(element, attr_name, attr_value)

        # Get processed HTML
        processed_html = str(soup)
        processed_html = self._optimize_html(processed_html)

        # Every append above records the reference as written, which may be
        # relative to this page. Resolve them here, in one place, so the
        # queue only ever holds absolute URLs.
        crawl_urls = dict.fromkeys(self._crawl_url(link_url, base_url) for link_url in links_to_follow)

        return processed_html, [url for url in crawl_urls if url]

    def _tracking_key(self, url: str) -> str:
        """The visited/queued key for a URL: the file it is stored as."""
        try:
            return str(self._get_local_path(url))
        except UnsafeOutputPathError:
            return url

    def _crawl_url(self, url: str, base_url: str) -> str | None:
        """
        The absolute URL to fetch for a reference found on a page.

        Wayback's if_ replay leaves relative links as written, and a raw
        "foo/" sent to Wayback is read as the host "foo".

        Args:
            url: The reference as written, possibly a Wayback path.
            base_url: The URL of the page carrying the reference.

        Returns:
            An absolute http(s) URL without fragment, or None for references
            that name nothing to fetch (data:, mailto:, "#top", ...).
        """
        url = (url or "").strip()
        if not url or url.startswith("#") or url.lower().startswith(self.NON_FETCHABLE_PREFIXES):
            return None
        url = self._extract_original_url_from_path(url) or url
        parsed = urlparse(urljoin(base_url, url))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None
        return _remove_dot_segments(parsed._replace(fragment="").geturl())

    MAX_CONSECUTIVE_REFUSALS = 5

    def _follow_start_redirect(self, url: str) -> str:
        """When the start capture redirected to another host, crawl that host.

        Otherwise every link on the page looks external and the archive is
        one broken page. Returns the URL the page actually came from.
        """
        final = self._extract_original_url_from_path(self._last_final_url or "")
        if not final:
            return url
        parsed = urlparse(final)
        host = self._strip_default_port(parsed.netloc.lower(), parsed.scheme)
        if not host or host.removeprefix("www.") == (self.config.domain or "").lower().removeprefix("www."):
            return url
        print(f"         ⚠️  The capture of {url} redirects to {final}; archiving {host} instead", flush=True)
        self.config.base_url = final
        self.config.domain = host
        return final

    STATE_FILE = ".wayback-archive-state.json"
    STATE_SAVE_EVERY = 25
    MAX_FAILED_URLS_SHOWN = 50

    def _write_file(self, path: Path, data: bytes | str, encoding: str | None = None) -> None:
        """Write a file so that it is either complete or absent.

        The bytes go to a temporary file in the same directory, which then
        replaces the target in one step: a run killed mid-write leaves no
        truncated file that a resumed run would take for a finished one.
        """
        if isinstance(data, str):
            data = data.encode(encoding or "utf-8", errors="replace")
        tmp = path.parent / f".wayback-archive-{os.getpid()}.part"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _state_path(self) -> Path:
        return Path(self.config.output_dir) / self.STATE_FILE

    def _is_own_file(self, path: Path) -> bool:
        """True when a stored path is, or lies in a folder named as, one of the
        tool's own files: the resume state, which would then resume a crawl
        the archive wrote, or a temporary .part file, which the next run
        deletes. Compared as a case-insensitive disk does."""
        names = [_fold_name(part) for part in self._output_parts(path)]
        return names[0] == self.STATE_FILE or any(
            name.startswith(".wayback-archive-") and name.endswith(".part") for name in names
        )

    def _state_key_out(self, key: str) -> str:
        """A visited key as the state file stores it: relative to output_dir,
        so the same folder named another way still resumes."""
        if key.startswith(("http://", "https://")):
            return key
        return Path(os.path.relpath(key, self.config.output_dir)).as_posix()

    def _state_key_in(self, key: str) -> str:
        if key.startswith(("http://", "https://")):
            return key
        return str(Path(self.config.output_dir) / key)

    def _save_state(
        self, start_url: str, queue, files_downloaded: int, failed_urls: list[str], files_skipped: int
    ) -> None:
        """Record where the crawl is, so an interrupted run can resume."""
        import json

        state = {
            "version": 1,
            "complete": False,
            "wayback_url": self.config.wayback_url,
            "start_url": start_url,
            "original_timestamp": self.original_timestamp,
            "base_url": self.config.base_url,
            "domain": self.config.domain,
            "visited": sorted(self._state_key_out(k) for k in self.config.visited_urls),
            "queue": list(queue),
            "files_downloaded": files_downloaded,
            "failed_urls": failed_urls,
            "files_skipped": files_skipped,
            "corrupted_fonts": sorted(self.corrupted_fonts),
            "path_kinds": self._path_kinds,
            "kind_by_path": {self._state_key_out(k): v for k, v in self._kind_by_path.items()},
        }
        self._write_file(self._state_path(), json.dumps(state))

    def _load_state(self, start_url: str) -> dict | None:
        """Restore an interrupted run of this same Wayback URL; None to start fresh."""
        import json

        path = self._state_path()
        if not path.is_file():
            return None
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if state.get("version") != 1 or state.get("complete") is not False:
                raise ValueError("not a resumable state")
        except (OSError, ValueError, AttributeError) as e:
            print(f"Ignoring {path}: {e}; starting fresh", flush=True)
            return None
        if state.get("start_url") != start_url or state.get("wayback_url") != self.config.wayback_url:
            print(f"Ignoring {path}: it belongs to a run of {state.get('wayback_url')}; starting fresh", flush=True)
            return None
        # Read every field before changing anything, so a damaged file is
        # ignored as a whole rather than half applied.
        try:
            timestamp = state["original_timestamp"]
            original_datetime = datetime.strptime(timestamp, "%Y%m%d%H%M%S")
            base_url, domain = str(state["base_url"]), str(state["domain"])
            visited = [self._state_key_in(k) for k in state["visited"]]
            corrupted_fonts = list(state["corrupted_fonts"])
            path_kinds = dict(state["path_kinds"])
            kind_by_path = {self._state_key_in(k): v for k, v in state["kind_by_path"].items()}
            # The rules a link on a page goes through, so an edited or older
            # state file cannot ask for more than a page can. The start URL is
            # the one of this command, and the crawl knows it as written.
            queue = [url if url == start_url else self._crawl_url(url, base_url) for url in list(state["queue"])]
            state["queue"] = [url for url in queue if url]
            state["failed_urls"] = list(state["failed_urls"])
            state["files_downloaded"] = int(state["files_downloaded"])
            state["files_skipped"] = int(state["files_skipped"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            print(f"Ignoring {path}: damaged ({e!r}); starting fresh", flush=True)
            return None
        if timestamp != self.original_timestamp:
            # The start page had been replaced by the nearest good capture.
            self.original_timestamp = timestamp
            self.original_datetime = original_datetime
        self.config.base_url = base_url
        self.config.domain = domain
        self.config.visited_urls.update(visited)
        self.corrupted_fonts.update(corrupted_fonts)
        self._path_kinds.update(path_kinds)
        self._kind_by_path.update(kind_by_path)
        return state

    def _print_summary(
        self, title: str, files_downloaded: int, failed_urls: list[str], files_skipped: int, note: str | None = None
    ):
        print(f"\n{'=' * 70}", flush=True)
        print(title, flush=True)
        print(f"{'=' * 70}", flush=True)
        print(f"Output directory: {self.config.output_dir}", flush=True)
        print(f"Files successfully downloaded: {files_downloaded}", flush=True)
        print(f"Files failed: {len(failed_urls)}", flush=True)
        print(f"Files skipped (duplicates): {files_skipped}", flush=True)
        if self.corrupted_fonts:
            print(f"Corrupted fonts detected and removed: {len(self.corrupted_fonts)}", flush=True)
        print(f"Total files processed: {files_downloaded + len(failed_urls)}", flush=True)
        if note:
            print(note, flush=True)
        if failed_urls:
            print("Failed URLs:", flush=True)
            for failed_url in failed_urls[: self.MAX_FAILED_URLS_SHOWN]:
                print(f"  {failed_url}", flush=True)
            if len(failed_urls) > self.MAX_FAILED_URLS_SHOWN:
                print(f"  ... and {len(failed_urls) - self.MAX_FAILED_URLS_SHOWN} more", flush=True)
        print(f"{'=' * 70}", end="\n\n", flush=True)

    def download(self):
        """Main download method."""
        from collections import deque

        # Create output directory
        Path(self.config.output_dir).mkdir(parents=True, exist_ok=True)
        # A run killed outright (SIGKILL, power loss) mid-write leaves its
        # temporary file behind; the target itself was never touched.
        for stale in Path(self.config.output_dir).rglob(".wayback-archive-*.part"):
            # Not a folder: 1.6.0 could store one under such a name.
            if stale.is_symlink() or not stale.is_dir():
                stale.unlink(missing_ok=True)

        # Start with the main page, or where an interrupted run of the same
        # URL stopped.
        start_url = self.config.base_url
        queue = deque([start_url])
        files_downloaded = 0
        failed_urls: list[str] = []
        # References to a file already fetched or queued.
        files_skipped = 0
        state = self._load_state(start_url)
        if state:
            queue = deque(state["queue"])
            files_downloaded = state["files_downloaded"]
            failed_urls = state["failed_urls"]
            files_skipped = state["files_skipped"]
            print(f"Resuming: {files_downloaded + len(failed_urls)} files done, {len(queue)} queued", flush=True)
        # Visited and queued URLs are keyed by the file they are stored as:
        # http/https and www twins, or ?v= cache-busters, are one file and are
        # fetched once, while each Google Fonts family set has its own file.
        queued_keys = set(self.config.visited_urls) | {self._tracking_key(u) for u in queue}
        state_path = self._state_path()

        def enqueue(link_url: str) -> None:
            nonlocal files_skipped
            key = self._tracking_key(link_url)
            if key not in self.config.visited_urls and key not in queued_keys:
                queued_keys.add(key)
                queue.append(link_url)
            else:
                files_skipped += 1

        # Requests in a row that Wayback throttled or did not answer. Past
        # MAX_CONSECUTIVE_REFUSALS the run stops rather than hammer it, and
        # those URLs go to the end of the queue for the next run.
        # None stands for a refused font probe, which queued its URL already.
        refused: list[tuple[str, str] | None] = []
        stop_reason = None
        max_files_note = None
        # The file being worked on, with the counts from before it, so an
        # interruption can put it back in the queue.
        in_flight = None
        last_saved = len(self.config.visited_urls)
        # The host before a redirected start page moves the crawl, so an
        # interruption on that page can put both back.
        start_host = (self.config.base_url, self.config.domain)

        print(f"\n{'=' * 70}", flush=True)
        print("Wayback-Archive Downloader", flush=True)
        print(f"{'=' * 70}", flush=True)
        print(f"Starting URL: {self.config.base_url}", flush=True)
        print(f"Output directory: {self.config.output_dir}", flush=True)
        if self.config.max_files:
            print(f"⚠️  TEST MODE: Limited to {self.config.max_files} files", flush=True)
        print(f"{'=' * 70}", end="\n\n", flush=True)

        try:
            while queue:
                in_flight = None
                if len(self.config.visited_urls) - last_saved >= self.STATE_SAVE_EVERY:
                    self._save_state(start_url, queue, files_downloaded, failed_urls, files_skipped)
                    last_saved = len(self.config.visited_urls)
                # Check if we've reached the file limit (for testing). Failed
                # attempts count too, or a limited run could make hundreds of
                # requests past the limit.
                if self.config.max_files and len(self.config.visited_urls) >= self.config.max_files:
                    print(f"\n{'=' * 70}", flush=True)
                    print(f"⚠️  Reached MAX_FILES limit ({self.config.max_files}) - stopping download", flush=True)
                    print(f"{'=' * 70}", flush=True)
                    max_files_note = f"Stopped at MAX_FILES; {len(queue)} queued URLs not fetched"
                    break

                queue_size = len(queue)
                url = queue.popleft()

                try:
                    local_path = self._get_local_path(url)
                    self._require_inside_output(local_path)
                    if self._is_own_file(local_path):
                        raise UnsafeOutputPathError("that name is kept for this tool's own files")
                except UnsafeOutputPathError as e:
                    # Archived content asked us to write outside OUTPUT_DIR. Skip
                    # this file and keep archiving the rest of the site.
                    self.config.visited_urls.add(url)
                    failed_urls.append(url)
                    print(f"         ⛔ Refused unsafe path for {url}: {e}", flush=True)
                    continue
                normalized_for_tracking = str(local_path)

                if normalized_for_tracking in self.config.visited_urls:
                    continue

                # Show status
                file_type = self._get_file_type_from_url(url)
                current_file_num = len(self.config.visited_urls) + 1
                limit_info = f" (limit: {self.config.max_files})" if self.config.max_files else ""
                print(f"[{current_file_num}{limit_info}] Downloading {file_type}: {url}", flush=True)
                if queue_size > 1:
                    print(f"         Queue: {queue_size - 1} files remaining", flush=True)

                self.config.visited_urls.add(normalized_for_tracking)
                in_flight = (url, normalized_for_tracking, files_downloaded, len(failed_urls))

                content = self.download_file(url)
                refusal = self._last_failure
                if not content:
                    # Try CDN fallback for critical jQuery files if Wayback fails:
                    # the version the URL names (x.y also as x.y.0), then 3.7.1.
                    # A ?ver= is often WordPress's version, not jQuery's.
                    if "jquery.min.js" in url.lower() and "cdn" not in url.lower():
                        match = re.search(
                            r"jquery[-./@]?v?(\d+\.\d+(?:\.\d+)?)|[?&]ver=(\d+\.\d+(?:\.\d+)?)", url, re.I
                        )
                        versions = []
                        if match:
                            named = match.group(1) or match.group(2)
                            versions = [named] + ([named + ".0"] if named.count(".") == 1 else [])
                        for version in dict.fromkeys(versions + ["3.7.1"]):
                            if version == "3.7.1" and "3.7.1" not in versions:
                                print(
                                    "         jQuery version unknown or not on code.jquery.com; substituting 3.7.1",
                                    flush=True,
                                )
                            content = self._fetch_from_live_cdn(f"https://code.jquery.com/jquery-{version}.min.js")
                            if content:
                                break

                    if not content:
                        failed_urls.append(url)
                        print("         ⚠️  Failed to download", flush=True)
                        # Only a file no fallback could save counts as refused.
                        if not refusal:
                            refused.clear()
                            continue
                        refused.append((url, normalized_for_tracking))
                        if len(refused) >= self.MAX_CONSECUTIVE_REFUSALS:
                            stop_reason = (
                                f"Stopped: the Wayback Machine refused {len(refused)} requests in a row "
                                f"(last: {refusal}); try again later"
                            )
                            # Refused is not missing: the next run retries them,
                            # after the rest. At the front, five captures that
                            # are damaged for good would stop every run there.
                            for refused_url, refused_key in [r for r in refused if r]:
                                self.config.visited_urls.discard(refused_key)
                                failed_urls.remove(refused_url)
                                queue.append(refused_url)
                            in_flight = None
                            break
                        continue
                # Any answer, or a fallback that saved the file, ends a streak.
                refused.clear()

                if self._is_html_instead_of_asset(content, url):
                    failed_urls.append(url)
                    print("         ⚠️  Failed: got an HTML page instead of the file", flush=True)
                    continue
                if url == start_url:
                    url = self._follow_start_redirect(url)
                charset = self._last_charset

                # Show file size
                size_kb = len(content) / 1024
                if size_kb < 1024:
                    print(f"         ✓ Downloaded ({size_kb:.1f} KB)", flush=True)
                else:
                    print(f"         ✓ Downloaded ({size_kb / 1024:.1f} MB)", flush=True)

                files_downloaded += 1

                # Determine file type with robust detection
                parsed = urlparse(url)
                try:
                    content_type, _ = mimetypes.guess_type(parsed.path)
                    # A server-side page is whatever its script sent (mimetypes
                    # calls .pl text/plain), so let the content decide.
                    if os.path.splitext(parsed.path.lower())[1] in self.PAGE_EXTENSIONS:
                        content_type = None

                    # Better content type detection from URL path
                    # Check for Google Fonts CSS files first (they don't have .css extension)
                    if self._is_google_fonts_css(url):
                        content_type = "text/css"
                    elif not content_type:
                        path_lower = parsed.path.lower()
                        # Check for specific extensions
                        if path_lower.endswith(".css") or "/.css" in path_lower:
                            content_type = "text/css"
                        elif path_lower.endswith((".js", ".mjs")) or "/.js" in path_lower:
                            content_type = "application/javascript"
                        elif any(path_lower.endswith(ext) for ext in [".woff", ".woff2", ".ttf", ".eot", ".otf"]):
                            content_type = "font/woff2"  # Font file
                        elif any(
                            path_lower.endswith(ext)
                            for ext in [".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp", ".tiff"]
                        ):
                            content_type = "image/jpeg"  # Default, will be refined from actual content
                        elif path_lower.endswith(".json"):
                            content_type = "application/json"
                        elif path_lower.endswith(".xml"):
                            content_type = "application/xml"
                        elif path_lower.endswith(".pdf"):
                            content_type = "application/pdf"
                        elif any(path_lower.endswith(ext) for ext in [".mp4", ".webm", ".ogv"]):
                            content_type = "video/mp4"
                        elif any(path_lower.endswith(ext) for ext in [".mp3", ".wav", ".ogg"]):
                            content_type = "audio/mpeg"

                    # Try to detect from actual content if still unknown
                    if not content_type and len(content) > 0:
                        content_stripped = content.lstrip()
                        if content_stripped.startswith((b"<!DOCTYPE", b"<!doctype", b"<html", b"<HTML")):
                            content_type = "text/html"
                        elif content_stripped.startswith((b"/*", b"@charset")) or b"@media" in content[:200]:
                            content_type = "text/css"
                        elif content_stripped.startswith(b"<?xml") or b"<svg" in content[:200]:
                            content_type = "image/svg+xml"
                        elif content.startswith(b"\x89PNG"):
                            content_type = "image/png"
                        elif content.startswith(b"\xff\xd8\xff"):
                            content_type = "image/jpeg"
                        elif content.startswith(b"GIF"):
                            content_type = "image/gif"
                        elif content.startswith(b"RIFF") and b"WEBP" in content[:12]:
                            content_type = "image/webp"
                except Exception as e:
                    print(f"Warning: Error detecting content type for {url}: {e}")
                    content_type = None

                try:
                    local_path.parent.mkdir(parents=True, exist_ok=True)
                except (OSError, RecursionError) as e:
                    # A name too long for the filesystem, one already taken by a
                    # file, or more missing folders than mkdir can nest calls,
                    # costs this file only, not the rest of the run.
                    files_downloaded -= 1
                    failed_urls.append(url)
                    print(f"         ⛔ Cannot store {url}: {e}", flush=True)
                    continue

                # A URL with no extension tells us nothing about its type, but the
                # element that referenced it does. Without this an extensionless
                # stylesheet sniffs as a page and gets rewritten as HTML - saved
                # under .css but wrapped in <body>, with its @import untouched.
                if not content_type:
                    referenced_kind = self._kind_by_path.get(str(local_path))
                    if referenced_kind == "stylesheet":
                        content_type = "text/css"
                    elif referenced_kind == "script":
                        content_type = "application/javascript"

                try:
                    # Check for Google Fonts CSS files first (they don't have .css extension)
                    is_google_fonts_css = self._is_google_fonts_css(url)

                    # Process based on content type - be more conservative about what we treat as HTML
                    # A script can answer with a PDF, JSON or CSV, so a server-side
                    # URL is a page only when its body is markup.
                    is_html = not is_google_fonts_css and (
                        content_type == "text/html"
                        or (
                            not content_type
                            and self._is_html_url(url, parsed)
                            and (
                                os.path.splitext(parsed.path.lower())[1] not in self.PAGE_EXTENSIONS
                                or self._looks_like_markup(content)
                            )
                        )
                    )

                    if is_html:
                        # Process HTML
                        try:
                            print("         Processing HTML and extracting links...", flush=True)
                            # Saved as UTF-8; bs4 rewrites the <meta charset> to match.
                            html = self._decode_text(content, charset, is_html=True)

                            processed_html, new_links = self._process_html(html, url)
                            if new_links:
                                print(f"         Found {len(new_links)} new links to download", flush=True)
                        except Exception as e:
                            print(f"Error processing HTML for {url}: {e}")
                            _print_traceback()
                            # The raw HTML is still saved, but its links are
                            # neither rewritten nor followed: the page failed.
                            files_downloaded -= 1
                            failed_urls.append(url)
                            try:
                                self._write_file(local_path, content)
                                self.config.downloaded_files[url] = str(local_path)
                            except Exception as save_error:
                                print(f"Error saving file {local_path}: {save_error}")
                            continue

                        # Save HTML
                        try:
                            self._write_file(local_path, processed_html, "utf-8")
                            self.config.downloaded_files[url] = str(local_path)
                        except Exception as e:
                            files_downloaded -= 1
                            failed_urls.append(url)
                            print(f"Error saving HTML to {local_path}: {e}")
                            continue

                        for link_url in new_links:
                            enqueue(link_url)

                    elif content_type == "text/css":
                        # Process CSS. It is saved as UTF-8, so its @charset has
                        # to say so or the browser decodes it the old way.
                        css = re.sub(
                            r'^\s*@charset\s+["\'][^"\']*["\']\s*;',
                            '@charset "utf-8";',
                            self._decode_text(content, charset),
                            count=1,
                            flags=re.IGNORECASE,
                        )
                        original_css = css

                        try:
                            print("         Processing CSS and extracting resources...", flush=True)
                            # Extract URLs from CSS (images, fonts, @import, etc.)
                            css_urls = self._extract_css_urls(css, url)
                            if css_urls:
                                print(f"         Found {len(css_urls)} resources in CSS", flush=True)
                            for css_url in css_urls:
                                # Handle fonts.gstatic.com URLs - these are external but available on Wayback Machine
                                # They need to be downloaded to avoid CORS issues
                                is_google_font = _host_matches(css_url, self.GOOGLE_FONT_HOSTS)
                                is_squarespace_cdn = self._is_squarespace_cdn(css_url)
                                if self._is_internal_url(css_url) or is_google_font or is_squarespace_cdn:
                                    queue_length = len(queue)
                                    enqueue(css_url)
                                    if is_google_font and len(queue) > queue_length:
                                        print(
                                            f"         📥 Queued Google Font file for download: {css_url[:80]}...",
                                            flush=True,
                                        )

                            # Check font URLs in CSS and detect corrupted ones proactively,
                            # while the CSS still names the real URLs. This ensures we
                            # catch corrupted fonts even if they haven't been downloaded yet
                            css = self._check_and_remove_corrupted_fonts_in_css(css, url)
                            if self._probe_refusal:
                                refused.append(None)

                            # Rewrite URLs in CSS to relative paths. A stylesheet's
                            # url() references resolve against the stylesheet's own
                            # location, so make that the current page for the
                            # rewrite - otherwise every link is computed from
                            # whichever HTML page happened to be processed last.
                            previous_page_url = getattr(self, "_current_page_url", None)
                            self._current_page_url = url
                            try:
                                css = self._rewrite_css_urls(css, url)
                            finally:
                                self._current_page_url = previous_page_url

                            # Remove references to already-detected corrupted fonts
                            css = self._remove_corrupted_fonts_from_css(css, url)

                            # Proactively remove .eot and .svg font format references
                            # These are often corrupted (HTML error pages) and modern browsers don't need them
                            # Browsers will use .woff2, .woff, and .ttf which are more reliable
                            css = self._remove_legacy_font_formats_from_css(css)

                            css = self._minify_css(css)
                        except Exception as e:
                            print(f"Warning: Error processing CSS for {url}: {e}")
                            # Use original content if processing fails
                            css = original_css

                        try:
                            self._write_file(local_path, css, "utf-8")
                            self.config.downloaded_files[url] = str(local_path)
                        except Exception as e:
                            files_downloaded -= 1
                            failed_urls.append(url)
                            print(f"Error saving CSS to {local_path}: {e}")
                            continue

                    elif content_type in ("application/javascript", "text/javascript"):
                        # Process JavaScript
                        js = self._decode_text(content, charset)

                        print("         Processing JavaScript and extracting URLs...", flush=True)
                        # Extract URLs from JavaScript (may contain fetch, XMLHttpRequest, etc.)
                        js_urls = self._extract_js_urls(js, url)
                        if js_urls:
                            print(f"         Found {len(js_urls)} URLs in JavaScript", flush=True)
                        for js_url in js_urls:
                            if self._is_internal_url(js_url):
                                enqueue(js_url)

                        js = self._minify_js(js)

                        self._write_file(local_path, js, "utf-8")

                        self.config.downloaded_files[url] = str(local_path)

                    elif content_type and content_type.startswith("image/"):
                        # Process images
                        format_map = {
                            "image/jpeg": "JPEG",
                            "image/png": "PNG",
                            "image/gif": "GIF",
                            "image/webp": "WEBP",
                        }
                        img_format = format_map.get(content_type)
                        # Anything else (.ico, .svg, .bmp) is written as it came.
                        optimized = self._optimize_image(content, img_format) if img_format else content

                        self._write_file(local_path, optimized)

                        self.config.downloaded_files[url] = str(local_path)

                    elif content_type and content_type.startswith("font/"):
                        # Save font files as-is
                        self._write_file(local_path, content)
                        self.config.downloaded_files[url] = str(local_path)

                    else:
                        # Save as-is
                        self._write_file(local_path, content)

                        self.config.downloaded_files[url] = str(local_path)
                except Exception as e:
                    # One file that cannot be processed or written fails alone.
                    files_downloaded -= 1
                    failed_urls.append(url)
                    print(f"Error processing {url}: {e}")
                    continue
            in_flight = None
        except BaseException as error:
            # Ctrl-C or an unexpected error: the file being worked on goes
            # back in the queue and the state is saved for the next run.
            if in_flight:
                url, key, files_downloaded, failed_count = in_flight
                del failed_urls[failed_count:]
                self.config.visited_urls.discard(key)
                queue.appendleft(url)
                if url == start_url:
                    self.config.base_url, self.config.domain = start_host
            try:
                self._save_state(start_url, queue, files_downloaded, failed_urls, files_skipped)
            except OSError as e:
                print(f"Could not save the resume state: {e}", flush=True)
            if isinstance(error, KeyboardInterrupt):
                self._print_summary("Download interrupted", files_downloaded, failed_urls, files_skipped)
            raise

        if stop_reason or max_files_note:
            self._save_state(start_url, queue, files_downloaded, failed_urls, files_skipped)
        else:
            state_path.unlink(missing_ok=True)

        if files_downloaded == 0 and not stop_reason:
            # The start page failed, so nothing else was found. Say so rather
            # than report an empty archive as complete.
            if self.config.downloaded_files:
                raise RuntimeError(
                    f"The start page of {self.config.base_url} was saved raw but could not be processed, "
                    "so no links were followed"
                )
            raise RuntimeError(f"Nothing was saved: no usable capture of {self.config.base_url} could be downloaded")

        title = "Download stopped early" if stop_reason else "Download Complete!"
        self._print_summary(title, files_downloaded, failed_urls, files_skipped, max_files_note)
        if stop_reason:
            raise RuntimeError(stop_reason)
