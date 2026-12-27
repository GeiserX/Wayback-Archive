"""Which URLs are trackers or ads."""

import posixpath
import re

from wayback_archive.address import urlparse
from wayback_archive.urls import UrlRules, _host_matches


class Blocklist(UrlRules):
    """Trackers and ads, by host and exact file name."""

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
        "quantserve.com",
        "statcounter.com",
    )
    # A host whose own name starts with one of these labels
    # (stats.wp.com, analytics.example.net).
    TRACKER_HOST_LABELS = ("analytics", "stats", "tracking")
    TRACKER_FILES = ("gtag.js", "ga.js", "analytics.js", "urchin.js")
    # What only the snippet that sets up or loads a tracker holds. A call such
    # as _gaq.push(['_trackEvent', ...]) also sits in the site's own code.
    TRACKER_INLINE_MARKERS = (
        "gtag('config'",
        'gtag("config"',
        "googletagmanager.com/gtm.js",
        "googleanalyticsobject",
        "'_setaccount'",
        '"_setaccount"',
        "_gat._gettracker(",
        "quantserve.com/quant.js",
        "statcounter.com/counter/counter",
    )
    # The statements of a script that does nothing but report to a tracker.
    _TRACKER_STATEMENT = re.compile(
        r"(?:var\s+)?_u(?:acct|dn|hash|link|anchor|userv|timeout)\s*=[^;\n]*"
        r"|(?:var\s+)?(_gaq|_qevents)\s*=\s*\1\s*\|\|\s*\[\]"
        r"|(?:(?:_gaq|_qevents)\.push|urchinTracker)\s*\([^()]*\)"
    )
    # What the site's own code may still call once the tracker is gone.
    _GOOGLE_STAND_IN = (
        "function () { var o = arguments[arguments.length - 1]; "
        "var cb = o && (o.hitCallback || o.event_callback); "
        "if (typeof cb === 'function') setTimeout(cb, 0); }"
    )
    TRACKER_STAND_INS = {
        "dataLayer": "[]",
        "_gaq": "[]",
        "_qevents": "[]",
        "urchinTracker": "function () {}",
        "ga": _GOOGLE_STAND_IN,
        "gtag": _GOOGLE_STAND_IN,
        "fbq": "function () {}",
    }
    _TRACKER_CALL = re.compile(
        r"(?<![\w.$])(?:window\.)?(?:(dataLayer|_gaq|_qevents)\.push|(urchinTracker|ga|gtag|fbq))\s*\("
    )

    AD_HOSTS = (
        "advertising.com",
        "carbonads.com",
        "doubleclick.net",
        "googlesyndication.com",
        "googleadservices.com",
    )
    AD_HOST_LABELS = ("ads", "adserver", "googleads")

    def _third_party_parts(self, url: str) -> tuple[str, str] | None:
        """(host, path) of a URL on another host, None for the site's own."""
        url = self._extract_original_url_from_path(url) or url
        parsed = urlparse("https:" + url if url.startswith("//") else url)
        host = (parsed.hostname or "").lower()
        own_host = urlparse("//" + (self.config.domain or "")).hostname or ""  # without the port
        own_host = own_host.removeprefix("www.")
        if not host or host == own_host or host.endswith("." + own_host):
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

    def _is_tracker(self, url: str, is_script: bool = True) -> bool:
        """Check if URL is a tracker: a script, or the image or frame that stands in for one.

        stats.example.org may serve a chart as well, so only a script is judged by such a name.
        """
        parts = self._third_party_parts(url)
        if parts and _host_matches("https://" + parts[0], ("facebook.com",)) and parts[1].rstrip("/") == "/tr":
            return True
        if not is_script:
            return self._matches_blocklist(url, set(self.TRACKER_HOSTS).difference(self.AD_HOSTS), ())
        return self._matches_blocklist(url, self.TRACKER_HOSTS, self.TRACKER_HOST_LABELS, self.TRACKER_FILES)

    def _is_tracker_code(self, script: str) -> bool:
        """True when an inline script sets up a tracker or only reports to one."""
        lowered = script.lower()
        # Cookie banners are part of the site
        if "cookieyes" in lowered or "cookie consent" in lowered:
            return False
        if "connect.facebook.net/" in lowered and "/fbevents.js" in lowered:
            return True
        if re.search(r"""['"](?:https?:)?//(?:www\.|ssl\.)?google-analytics\.com/ga\.js""", lowered):
            return True
        if (
            ".store.yahoo.com/cgi-bin/referadd?" in lowered
            and "document.referrer" in lowered
            and "new image" in lowered
        ):
            return True
        if any(marker in lowered for marker in self.TRACKER_INLINE_MARKERS):
            return True
        rest, statements = self._TRACKER_STATEMENT.subn("", script)
        return statements > 0 and not re.sub(r"<!--[^\n]*|//[^\n]*|-->|[\s;]+", "", rest)

    # What a page needs to look right: "" is an address with no file type.
    EXTERNAL_ASSET_EXTENSIONS = frozenset(
        ["", ".css"]
        + ".jpg .jpeg .jpe .jfif .png .apng .gif .webp .avif .svg .svgz .ico .cur .bmp".split()
        + ".woff .woff2 .ttf .otf .eot .ttc".split()
    )

    def _is_external_asset(self, url: str) -> bool:
        """True for a stylesheet, image or font of another host that goes into
        the copy, when something loads it. Trackers and ads do not."""
        if self._marks is None or not self.config.external_assets or not self._other_host(url):
            return False
        parsed = urlparse(url)
        return (
            (parsed.path not in ("", "/") or bool(parsed.query))
            and self._file_extension(parsed.path) in self.EXTERNAL_ASSET_EXTENSIONS
            and not _host_matches(url, ("archive.org",))
            and not self._is_tracker(url, is_script=False)
            and not self._is_ad(url)
        )

    def _is_ad(self, url: str) -> bool:
        """Check if URL is an ad."""
        return self._matches_blocklist(url, self.AD_HOSTS, self.AD_HOST_LABELS)
