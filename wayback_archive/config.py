"""Configuration management for Wayback-Archive."""

import math
import os
import re
from datetime import datetime
from typing import Any
from urllib.parse import unquote

from requests.utils import requote_uri

# A Wayback Machine address: the timestamp and the archived URL.
WAYBACK_URL = re.compile(r"https?://(?:web\.)?archive\.org(?::(?:80|443))?/web/(\d+)(?:[a-z]+_?)?/(.+)", re.IGNORECASE)
# The longest pause between two requests that is no typing mistake, in seconds.
MAX_REQUEST_DELAY = 3600

_TRUE = ("true", "1", "yes", "on")
_FALSE = ("false", "0", "no", "off")


def get_bool_env(key: str, default: bool = False) -> bool:
    """Get boolean environment variable."""
    value = os.getenv(key, "").lower()
    return value in ("true", "1", "yes", "on") if value else default


def get_str_env(key: str, default: str | None = None) -> str | None:
    """Get string environment variable."""
    return os.getenv(key, default)


class Config:
    """Configuration class for Wayback-Archive.

    Every option comes from, in order: an explicit override
    (Config(optimize_html=False), which is how the command-line flags and
    the Python API set it), the environment variable, then the default.
    An invalid value is collected in self.errors and reported by validate().
    """

    # The on/off options, set from BOOL_OPTIONS in __init__.
    fresh: bool
    quiet: bool
    single_page: bool
    stay_in_path: bool
    optimize_html: bool
    optimize_images: bool
    minify_js: bool
    minify_css: bool
    remove_trackers: bool
    remove_ads: bool
    remove_clickable_contacts: bool
    remove_external_iframes: bool
    remove_external_links_keep_anchors: bool
    remove_external_links_remove_anchors: bool
    external_assets: bool
    make_internal_links_relative: bool
    make_non_www: bool
    make_www: bool

    # (attribute, environment variable, default) of every on/off option.
    BOOL_OPTIONS = (
        ("fresh", "FRESH", False),
        ("quiet", "QUIET", False),
        ("single_page", "SINGLE_PAGE", False),
        ("stay_in_path", "STAY_IN_PATH", False),
        ("optimize_html", "OPTIMIZE_HTML", False),  # opt-in: minifying drops spaces that render between inline elements
        ("optimize_images", "OPTIMIZE_IMAGES", False),
        ("minify_js", "MINIFY_JS", False),
        ("minify_css", "MINIFY_CSS", False),
        ("remove_trackers", "REMOVE_TRACKERS", True),
        ("remove_ads", "REMOVE_ADS", True),
        ("remove_clickable_contacts", "REMOVE_CLICKABLE_CONTACTS", True),
        ("remove_external_iframes", "REMOVE_EXTERNAL_IFRAMES", False),
        ("remove_external_links_keep_anchors", "REMOVE_EXTERNAL_LINKS_KEEP_ANCHORS", True),
        ("remove_external_links_remove_anchors", "REMOVE_EXTERNAL_LINKS_REMOVE_ANCHORS", False),
        ("external_assets", "EXTERNAL_ASSETS", True),
        ("make_internal_links_relative", "MAKE_INTERNAL_LINKS_RELATIVE", True),
        ("make_non_www", "MAKE_NON_WWW", True),
        ("make_www", "MAKE_WWW", False),
    )
    # (attribute, environment variable, default) of the other options.
    VALUE_OPTIONS: tuple[tuple[str, str, Any], ...] = (
        ("wayback_url", "WAYBACK_URL", None),
        ("exclude", "EXCLUDE", ()),
        ("timestamp", "TIMESTAMP", None),
        ("output_dir", "OUTPUT_DIR", "./output"),
        ("max_files", "MAX_FILES", None),
        ("request_delay", "REQUEST_DELAY", 0.5),
    )
    # Every environment variable Config reads.
    ENV_VARS = tuple(env for _, env, _ in BOOL_OPTIONS + VALUE_OPTIONS)

    def __init__(self, **overrides):
        known = {name for name, _, _ in self.BOOL_OPTIONS + self.VALUE_OPTIONS}
        unknown = sorted(set(overrides) - known)
        if unknown:
            raise TypeError(f"unknown option(s): {', '.join(unknown)}")
        self.errors: list[str] = []
        self.notes: list[str] = []  # printed when the run starts
        explicit = set()
        # The variables that count in this run, without those that every run shows.
        self.from_environment: list[str] = []

        for name, env, default in self.BOOL_OPTIONS:
            value, label = self._raw(overrides, name, env)
            if value is None:
                setattr(self, name, default)
                continue
            explicit.add(name)
            if isinstance(value, bool):
                setattr(self, name, value)
                continue
            text = str(value).strip().lower()
            if text in _TRUE:
                setattr(self, name, True)
            elif text in _FALSE:
                setattr(self, name, False)
            else:
                setattr(self, name, default)
                self.errors.append(f"{label} must be one of true/false/1/0/yes/no/on/off, got {value!r}")

        if self.make_www:
            if self.make_non_www and "make_non_www" in explicit:
                self.errors.append("MAKE_WWW and MAKE_NON_WWW cannot both be true")
            # Asking for www means never stripping it; with the MAKE_NON_WWW
            # default still on, every host was flipped both ways.
            self.make_non_www = False

        defaults = {name: default for name, _, default in self.VALUE_OPTIONS}

        # Required
        value, label = self._raw(overrides, "wayback_url", "WAYBACK_URL")
        # Said before an error about the address, when nobody typed it in the command.
        self.url_source = "WAYBACK_URL: " if label == "WAYBACK_URL" else ""
        self.wayback_url: str | None = defaults["wayback_url"] if value is None else str(value)

        value, label = self._raw(overrides, "timestamp", "TIMESTAMP")
        self.timestamp: str | None = defaults["timestamp"] if value is None else str(value).strip()
        if self.timestamp and label == "TIMESTAMP" and WAYBACK_URL.match((self.wayback_url or "").strip()):
            # Many scripts have a TIMESTAMP of their own.
            self.timestamp = None
            self.from_environment.remove("TIMESTAMP")
            self.notes.append("Note: TIMESTAMP is ignored, because the Wayback URL already includes a date")
        if self.timestamp:
            try:
                self.capture_date(self.timestamp)
            except ValueError:
                self.errors.append(f"{label} must be a date such as 2005, 200512 or 20051231, got {value!r}")

        value, label = self._raw(overrides, "exclude", "EXCLUDE")
        if isinstance(value, str):
            value = value.splitlines()
        self.exclude: list[str] = []
        self._patterns: list[re.Pattern[str]] = []
        if value is not None:
            if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
                self.errors.append(f"{label} must be a regular expression or a list of them")
            else:
                self.exclude = [item for item in value if item]
                try:
                    self._patterns = [re.compile(item) for item in self.exclude]
                except (re.error, OverflowError, RecursionError) as error:
                    self.errors.append(f"invalid regular expression in {label}: {error}")

        # Output
        value, _ = self._raw(overrides, "output_dir", "OUTPUT_DIR")
        self.output_dir: str = defaults["output_dir"] if value is None else os.path.expanduser(str(value))

        # Download limit (for testing): how many files to try. Unset or
        # empty means unlimited; anything but a positive integer is an error.
        value, label = self._raw(overrides, "max_files", "MAX_FILES")
        self.max_files: int | None = defaults["max_files"]
        if value is not None:
            text = str(value).strip()
            if not isinstance(value, bool) and (number := self.positive_int(text)):
                self.max_files = number
            else:
                self.errors.append(f"{label} must be a positive whole number, got {value!r:.80}")

        # Seconds to wait between requests to the Wayback Machine.
        value, label = self._raw(overrides, "request_delay", "REQUEST_DELAY")
        self.request_delay: float = defaults["request_delay"]
        if value is not None:
            try:
                delay = float(str(value).strip())
            except ValueError:
                delay = -1.0
            if isinstance(value, bool) or not math.isfinite(delay) or delay < 0:
                self.errors.append(f"{label} must be a number of seconds, 0 or more, got {value!r}")
            elif delay > MAX_REQUEST_DELAY:
                self.errors.append(f"{label} must be at most {MAX_REQUEST_DELAY} seconds, got {value!r}")
            else:
                self.request_delay = delay

        # Internal state
        self.base_url: str | None = None
        self.domain: str | None = None
        self.visited_urls: set = set()
        self.downloaded_files: dict = {}  # URL -> local path mapping

    def excluded(self, url: str) -> bool:
        """True when a pattern matches the URL in any way of writing it: with or without the
        www. of the site, and with its special characters escaped or as they are."""
        if not self._patterns:
            return False
        addresses = {url}
        scheme, separator, rest = url.partition("://")
        site = (self.domain or "").lower().removeprefix("www.")
        port = {"http": "(?::80)?", "https": "(?::443)?"}.get(scheme.lower(), "")
        if site and re.match(re.escape(site) + port + r"(?:[/?#]|$)", rest.lower().removeprefix("www.")):
            bare = rest[4:] if rest.lower().startswith("www.") else rest
            addresses |= {scheme + separator + bare, scheme + separator + "www." + bare}
        spellings = set(addresses)
        for address in addresses:
            quoted = requote_uri(address)
            # "~" needs no escape, but old pages have it as %7E.
            spellings |= {unquote(address), quoted, quoted.replace("~", "%7E")}
        return any(pattern.search(spelling) for pattern in self._patterns for spelling in spellings)

    @staticmethod
    def positive_int(text: str) -> int | None:
        """The number, None for anything else. Python refuses to read thousands of digits."""
        return int(text) or None if text.isascii() and text.isdigit() and len(text) < 19 else None

    @staticmethod
    def capture_date(timestamp: str) -> datetime:
        """A partial timestamp means the beginning of that year, month, day, hour or minute."""
        if len(timestamp) not in range(4, 15, 2) or not timestamp.isascii() or not timestamp.isdigit():
            raise ValueError(timestamp)
        return datetime.strptime(timestamp + "00000101000000"[len(timestamp) :], "%Y%m%d%H%M%S")

    def _raw(self, overrides: dict, name: str, env: str):
        """The value an option was given and what to call it in an error: the
        override when there is one, else the environment variable. None or a
        blank string means not given, so the default applies."""
        for value, label in ((overrides.get(name), name), (os.getenv(env), env)):
            if value is not None and str(value).strip():
                if label == env and env not in ("WAYBACK_URL", "OUTPUT_DIR"):
                    self.from_environment.append(env)
                return value, label
        return None, env

    def validate(self) -> tuple[bool, str | None]:
        """Validate configuration."""
        if not self.wayback_url:
            return False, "a domain or URL is required: pass it as the first argument or set WAYBACK_URL"
        if self.errors:
            return False, self.errors[0]
        return True, None

    def __repr__(self) -> str:
        """String representation of config."""
        return f"Config(wayback_url={self.wayback_url}, output_dir={self.output_dir})"
