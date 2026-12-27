"""The state of one run, and the Wayback URL it starts from."""

import calendar
import os
import random
import re
import time
import urllib.parse
from array import array
from collections.abc import Callable
from datetime import datetime, timezone
from time import sleep as _sleep
from urllib.parse import unquote

import idna
import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InvalidHeader, MaxRetryError, ReadTimeoutError, ResponseError
from urllib3.util.retry import Retry

from wayback_archive import __version__
from wayback_archive.address import _remove_dot_segments, urlparse
from wayback_archive.config import WAYBACK_URL, Config
from wayback_archive.terminal import print


def _utc_now() -> datetime:
    """Now, in the time that the archive counts in."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class SettingsError(RuntimeError):
    """The command cannot run as it is. Nothing was asked for and nothing was changed."""


class _PoliteRetry(Retry):
    """Share the run's request clock with urllib3's automatic retries."""

    RETRY_AFTER_MAX = 120
    RETRY_AFTER_STATUS_CODES = frozenset({429, 503})

    def __init__(self, *, pace: Callable[..., None], **kwargs):
        super().__init__(**kwargs)
        self._pace = pace

    def new(self, **kwargs):
        return super().new(pace=self._pace, **kwargs)

    def get_retry_after(self, response):
        try:
            retry_after = super().get_retry_after(response)
        except (InvalidHeader, ValueError, OverflowError):
            retry_after = None
        if retry_after is None:
            status = getattr(response, "status", None) or response.status_code
            return 60 if status == 429 else None
        return min(retry_after, self.RETRY_AFTER_MAX)

    def sleep(self, response=None):
        wait = self.get_retry_after(response) if response is not None else None
        last = self.history[-1]
        if last.status:
            cause = f"The Wayback Machine is busy (HTTP {last.status})"
        else:
            cause = "No answer in time" if isinstance(last.error, ReadTimeoutError) else "Connection lost"
        # Retry-After can be 0, or a date that a fast clock has already passed.
        self._pace(last.url or "", max(wait or 0, self.get_backoff_time()), cause)

    def increment(self, method=None, url=None, response=None, error=None, _pool=None, _stacktrace=None):
        # A 429 or 5xx with memento-datetime is an archived capture, not
        # Wayback refusing; MaxRetryError makes urllib3 hand it back without
        # retrying.
        if response is not None and response.headers.get("memento-datetime"):
            raise MaxRetryError(_pool, url, ResponseError("archived capture"))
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


class DownloaderBase:
    """Every attribute a run keeps, set in one place; the layers above add behaviour."""

    def __init__(self, config: Config):
        """Initialize downloader with configuration."""
        self.config = config
        self._parse_wayback_url()
        self._start_url = self.config.base_url or ""
        # Where --stay-in-path starts, and the file of the start page: known for
        # sure once the start page has answered, perhaps from another address.
        self._scope_url = self._start_url
        self._start_page: str | None = None
        self.session = _ArchiveSession()
        self.session.headers.update(
            {"User-Agent": f"wayback-archive/{__version__} (+https://github.com/GeiserX/Wayback-Archive)"}
        )
        self._next_cdx = 0.0
        self._cooldown = 0.0
        # Wayback throttles with 429 and is often briefly down (502, 503,
        # 504, a read timeout): wait and retry, 0, 2, 4, 8 and 16 s apart
        # plus jitter. An archived error capture (it has memento-datetime)
        # is never retried, since Wayback replays those as such.
        self._retry = _PoliteRetry(
            pace=self._pace,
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
        polite = HTTPAdapter(max_retries=self._retry)
        for host in self.WAYBACK_HOSTS:
            # A redirect can lead to any of these.
            self.session.mount(f"https://{host}/", polite)
            self.session.mount(f"http://{host}/", polite)
        # Why the last download_file call failed when Wayback refused it:
        # "throttled" (429), "unavailable" (5xx or a read timeout after the
        # retries) or "connection" (no answer); None otherwise.
        self._last_failure: str | None = None
        self._last_problem: str | None = None
        self._failure_reasons: dict[str, str] = {}
        # Files the next run has to ask for again, with their visited key: refused ones.
        self._unserved: dict[str, str] = {}
        # The same for the last stylesheet whose fonts were probed.
        self._probe_refusal: str | None = None
        # Track corrupted font files (HTML error pages instead of actual fonts)
        self.corrupted_fonts: set[str] = set()
        # Font URLs already probed this run, so each is fetched at most once
        # however many stylesheets name it.
        self._probed_fonts: set[str] = set()
        # How many stylesheets, scripts and images the crawl asks for before any font found now.
        self._queued_assets = 0
        # The good ones, by the file each is stored as, until download_file takes them.
        self._font_bodies: dict[str, bytes] = {}
        self._font_sources: dict[str, str] = {}  # where they came from
        # What the archive answered for the others, by Wayback URL: never captured, an
        # archived error, an answer that was rejected. download_file starts from it.
        self._probed_answers: dict = {}
        # How each stored path was first referenced, so the extension a URL
        # gets is decided once and every later lookup agrees with it.
        self._path_kinds: dict[str, str] = {}
        # The same answer keyed by the file finally written, so the download
        # loop can tell a stylesheet from a page when the URL cannot.
        self._kind_by_path: dict[str, str] = {}
        # References to files of other hosts in the file being processed: (URL,
        # address as it was, link to the saved file). None: they stay as they are.
        self._marks: list[tuple[str, str, str]] | None = None
        # The same in the files written, by file: a hash of what was written, and for each
        # address that waits for its file its position, its length and its number in
        # _external_refs, one after the other. A shop names the same files on every page.
        self._external_links: dict[str, tuple[str, array[int]]] = {}
        self._external_refs: dict[tuple[str, str, str], int] = {}  # (URL, link, address as written): number
        # The address each stored file was first named for (see _own_name).
        self._names: dict[str, str] = {}
        # Looked up once instead of for every link: (output_dir, page, folder of
        # the page) for the page being rewritten.
        self._linking_dir: tuple[str, str, str] | None = None
        # Charset named by the last response download_file read.
        self._last_charset: str | None = None
        self._last_content_type = ""
        self._last_guess: str | None = None  # the archive's own guess at it
        self._last_incomplete = False
        self._incomplete_files: set[str] = set()
        self._deferred_stylesheets: dict[str, str] = {}
        # Charset the page being processed was read in, for the queries of its links; and
        # the one its scripts and stylesheets get from it, by the file they are stored as.
        self._page_charset = "utf-8"
        self._charset_hints: dict[str, str] = {}
        # The URL that response finally came from, after redirects.
        self._last_final_url: str | None = None
        # CDX lookups for bad captures: how many this run, and how many
        # failed in a row. CDX is slow and often down, so both are capped.
        self._cdx_lookups = 0
        self._cdx_failures = 0
        # The same number for files of other hosts, which must not use up that of the site.
        self._cdx_lookups_elsewhere = 0
        # The last file has no answer from CDX, so nobody knows if it has a good capture.
        self._index_silent = False
        self._index_problem: str | None = None  # why the last lookup failed
        self._choosing_start = False  # the lookup is for the start page: its problem ends the run
        self._progress_saved = False  # by this run, so the next one can go on from it
        # For the summary. The pages saved, each with how many links to other sites it lost,
        # the other sites that scripts and frames of the pages still come from, the capture dates
        # of the start page, the oldest file and the newest one, and if the start page shows nothing.
        self._pages: dict[str, int] = {}
        self._links_removed = 0  # in the page being processed
        self._script_hosts: set[str] = set()
        self._frame_hosts: set[str] = set()
        self._dates: tuple[str, str, str] | None = None
        self._empty_start = False
        self._page_empty = False  # the page being processed
        # The file being worked on, and if a quiet run has named it yet.
        self._current_url = ""
        self._named_current = False

    def _same_command(self) -> str:
        """How to go on. --fresh would start again, once there is progress of this run."""
        if not (self.config.fresh and self._progress_saved):
            return "the same command again"
        if "FRESH" in self.config.from_environment:
            return "the same command with --no-fresh"
        if os.getenv("FRESH"):  # it counts as soon as the flag is gone
            return "the same command with --no-fresh in place of --fresh"
        return "the same command without --fresh"

    def _progress(self, message: str, end: str = "\n") -> None:
        if not self.config.quiet:
            print(message, end=end, flush=True)

    def _complain(self, message: str) -> None:
        """Print a problem. A quiet run has no line that says which file it is about, so that comes first."""
        if self.config.quiet and self._current_url and not self._named_current:
            self._named_current = True
            print(self._current_url, flush=True)
        print(message, flush=True)

    def _warn(self, message: str, mark: str = "⚠️ ") -> None:
        self._complain(f"         {mark} {message}")

    def _pace(self, url: str, wait: float = 0.0, retry_after: str = "") -> None:
        """Wait before each request. CDX has a separate floor of 2.5 seconds.
        retry_after says what went wrong, when this request is a retry."""
        cdx = urlparse(url).path.startswith("/cdx/")
        deadline = max(self._cooldown, self._next_cdx if cdx else 0.0)
        delay = max(wait, deadline - time.monotonic(), self.config.request_delay * random.uniform(0.8, 1.2))
        if retry_after:
            self._progress(f"         {retry_after}: waiting {max(delay, 1):.0f} s before retrying")
        elif deadline - time.monotonic() >= 5:
            self._progress(f"         Waiting {delay:.0f} seconds")
        if delay > 0:
            _sleep(delay)
        if cdx:
            self._next_cdx = time.monotonic() + 2.5

    def _page_in_scope(self, url: str) -> bool:
        if self.config.single_page:
            return False
        if self.config.stay_in_path:
            # /%7Ejoe/ is /~joe/, and a space is %20.
            folder = unquote(urlparse(self._scope_url).path).rpartition("/")[0] + "/"
            return (unquote(urlparse(url).path) or "/").startswith(folder)
        return True

    @classmethod
    def _read_address(cls, address: str) -> tuple[str, str | None]:
        """The page a start address names, and the date when it is a Wayback URL.

        /web/TIMESTAMP[modifier_]/URL, where the modifier is a replay mode such as if_
        or id_ and archive.org is an alias of web.archive.org; or the address of a site.
        ValueError when it is neither.
        """
        address = address.strip()
        match = WAYBACK_URL.match(address)
        if match:
            timestamp, url = match.groups()
            timestamp = timestamp[:14]  # a date has no more
            # Wayback accepts "HTTPS://Host" and "https:/host" (a browser or a
            # proxy collapsed the double slash); read both as the site URL.
            scheme = re.match(r"(https?):/+", url, re.IGNORECASE)
            url = f"{scheme[1].lower()}://{url[scheme.end() :]}" if scheme else "http://" + url
            parsed = urllib.parse.urlparse(url)  # raises ValueError for a malformed one
            host = parsed.netloc.lower()
            if not host.isascii():
                name, colon, port = host.partition(":")
                host = (cls._ascii_host(name) or name) + colon + port
        else:
            timestamp = None
            try:
                # An address in the query has a "://" too.
                has_scheme = re.match(r"[a-z][a-z0-9+.-]*://", address, re.IGNORECASE)
                parsed = urlparse(address if has_scheme else "https://" + address)
                name = cls._ascii_host((parsed.hostname or "").rstrip(".")) or ""
                if (
                    parsed.scheme not in ("http", "https")
                    or parsed.username is not None
                    or "." not in name
                    or name in cls.WAYBACK_HOSTS
                    or parsed.port == 0
                    or any(ord(c) < 32 for c in address)
                ):
                    raise ValueError
                host = name + (f":{parsed.port}" if parsed.port else "")
            except ValueError:
                raise ValueError(
                    f"{address!r:.200} is not a web address. Give one such as example.com, "
                    "https://example.com/page or https://web.archive.org/web/2005/http://example.com/"
                ) from None
            parsed = parsed._replace(path=parsed.path or "/", fragment="")
        # An explicit default port names the same site; keeping it made
        # every port-less link on the site look external. Host names are
        # case-insensitive, the path is not.
        netloc = cls._strip_default_port(host, parsed.scheme)
        # A ".." would climb out of /web/<timestamp>/ to another page of the archive.
        return _remove_dot_segments(parsed._replace(netloc=netloc).geturl()), timestamp

    @staticmethod
    def _ascii_host(name: str) -> str | None:
        """A host name as it goes on the wire, None when no host can have it."""
        if not name.isascii():
            try:
                name = idna.encode(name, uts46=True).decode("ascii")
            except idna.IDNAError:
                try:
                    name = name.encode("idna").decode("ascii")  # the older rules have emoji
                except UnicodeError:
                    return None
        # More than the rules for a new name allow: old sites have "_" and "--" anywhere.
        labels = name.lower().split(".")
        return ".".join(labels) if all(re.fullmatch(r"[a-z0-9_-]{1,63}", label) for label in labels) else None

    def _parse_wayback_url(self):
        """Find out from the start address which page to begin with, and at which date."""
        try:
            url, timestamp = self._read_address(self.config.wayback_url or "")
        except ValueError as error:
            raise ValueError(f"{self.config.url_source}{error}") from None
        self._asked_date = timestamp or self.config.timestamp or ""
        self._lookup_start = timestamp is None
        self.config.base_url = url
        self.config.domain = urlparse(url).netloc
        if timestamp is None:
            # download() looks a capture up, after checking for an unfinished run.
            self.original_timestamp = ""
            self.original_datetime = Config.capture_date(self.config.timestamp) if self.config.timestamp else _utc_now()
            return
        if self.config.timestamp:
            raise ValueError("This Wayback address already has a date in it. Leave out --timestamp.")
        # Store original timestamp for timeframe fallback
        self.original_timestamp = timestamp
        # Parse timestamp to datetime for timeframe calculations. A short
        # timestamp (a year, a year and month) is valid Wayback input, and the
        # archive serves the capture closest to the end of that period.
        try:
            self.original_datetime = self._in_archive_time(self._period_end(timestamp))
        except ValueError:
            # Not a date (/web/2/, /web/99999999999999/): Wayback serves
            # the latest capture, so search around now.
            self.original_datetime = _utc_now()

    @staticmethod
    def _period_end(timestamp: str) -> datetime:
        """The last second of a year, month, day, hour or minute. ValueError when it is no date."""
        if len(timestamp) not in range(4, 15, 2):
            raise ValueError(timestamp)
        padded = timestamp + "99991231235959"[len(timestamp) :]
        if len(timestamp) < 8:
            padded = f"{padded[:6]}{calendar.monthrange(int(padded[:4]), int(padded[4:6]))[1]}235959"
        return datetime.strptime(padded, "%Y%m%d%H%M%S")

    @staticmethod
    def _in_archive_time(when: datetime) -> datetime:
        """The nearest date that can have captures, so that days can be added to it."""
        return min(_utc_now(), max(datetime(1996, 1, 1), when))

    @staticmethod
    def _site_host(netloc: str) -> str:
        """Compare site names in ASCII, retaining any port. Never used to authorize a live request."""
        host, sep, port = netloc.lower().removeprefix("www.").partition(":")
        if not host.isascii():
            try:
                host = idna.encode(host, uts46=True).decode("ascii")
            except idna.IDNAError:
                pass
        return host + sep + port

    @staticmethod
    def _strip_default_port(netloc: str, scheme: str) -> str:
        """Drop :80 from an http netloc and :443 from an https one."""
        default = {"http": ":80", "https": ":443"}.get((scheme or "").lower())
        if default and netloc.endswith(default):
            return netloc[: -len(default)]
        return netloc

    # Hosts a Wayback request may go through and end on.
    WAYBACK_HOSTS = ("web.archive.org", "archive.org")
