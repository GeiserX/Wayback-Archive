"""Getting one file: Wayback requests, other captures, the live CDN list."""

import codecs
import io
import os
import re
import time
import zlib
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import requests
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError, ProxyError
from urllib3.exceptions import HTTPError as TransportError
from urllib3.exceptions import SSLError as TLSError

from wayback_archive.address import _remove_dot_segments, urlparse
from wayback_archive.paths import OutputPaths
from wayback_archive.summary import _day
from wayback_archive.terminal import print
from wayback_archive.urls import _host_matches


class _RejectedResponse(Exception):
    """A response that must not be used: it came from a host it should not
    have, or its body is larger than MAX_BODY_BYTES."""


class Fetcher(OutputPaths):
    """Requests for one file. Besides the body, download_file answers through
    _last_failure, _last_charset and _last_final_url.
    """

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
            and re.match(r"/web/\d+(?:[a-z]+_)?/", parsed.path)
        ):
            return url

        if timestamp is None:
            timestamp = self.original_timestamp

        # For HTML pages, use 'if_' prefix to get unwrapped content (no Wayback interface)
        if use_iframe:
            return f"https://web.archive.org/web/{timestamp}if_/{url}"

        # Determine asset type prefix (im_, cs_, js_)
        asset_prefix = ""

        # A URL with no extension gives the guesses below nothing to work
        # with, so Wayback serves its wrapped replay page instead of the raw
        # file. The element that referenced it knows better.
        # Compare the real extension: a substring test gave news.jsp js_.
        ext = self._file_extension(parsed.path)
        if not ext:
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

    CDX_URL = "https://web.archive.org/cdx/search/cdx"
    # For archived errors. The lookup after a 404 has no limit but the failures.
    CDX_MAX_LOOKUPS = 25
    CDX_MAX_CONSECUTIVE_FAILURES = 3
    INDEX_PROBLEMS: dict[str | None, str] = {
        "throttled": "the Wayback Machine asks for fewer requests (HTTP 429). Run the same command again in some minutes",
        "unavailable": "the Wayback Machine is unavailable at the moment. Run the same command again later",
        "timeout": "the Wayback Machine did not answer in time. Run the same command again later",
        "connection": "the Wayback Machine could not be reached. Check your network connection and run the same command again",
        "cut off": "the answer of the Wayback Machine was cut off. Run the same command again",
    }
    NO_ACCESS = "the Wayback Machine gives no access to this site. Trying again does not help"
    # Only the exact titles: Cloudflare injects challenge-platform scripts
    # into normal pages too.
    CHALLENGE_TITLES = (
        b"<title>Just a moment...</title>",
        b"<title>Attention Required! | Cloudflare</title>",
    )

    def _bad_capture_reason(self, response) -> str | None:
        """Why an archived answer is not the page, or None when it is.

        Wayback replays an archived 403, 404 or 5xx with that status and a
        memento-datetime header. Its own errors carry no such header, nor does
        the 404 for an address that it never captured.
        """
        status = response.status_code
        if status >= 400 and response.headers.get("memento-datetime"):
            return f"archived HTTP {status}"
        if status == 200 and any(title in response.content[:16384] for title in self.CHALLENGE_TITLES):
            return "Cloudflare challenge page"
        return None

    def _nearest_good_timestamp(self, url: str, bad_timestamp: str = "", *, latest: bool = False) -> str | None:
        """The timestamp of the capture of url with status 200 closest to the
        requested one, other than bad_timestamp, from one CDX query; None when
        there is none or, with _index_silent set, when CDX does not answer."""
        self._index_problem = None
        self._index_silent = self._cdx_failures >= self.CDX_MAX_CONSECUTIVE_FAILURES
        if self._index_silent:
            return None
        params: dict = {"url": url, "output": "json", "fl": "timestamp", "filter": "statuscode:200"}
        if self._file_extension(urlparse(url).path) in self.ASSET_EXTENSIONS:
            # An error page sent with status 200 is no copy of a picture or a font.
            params["filter"] = ["statuscode:200", "!mimetype:text/html"]
        if latest:
            params["limit"] = "-1"
        else:
            # An archived challenge can be the first row, despite its 200 status.
            near = self.original_datetime
            if self.config.timestamp and url == self.config.base_url:
                near = self.config.capture_date(self.config.timestamp)  # not the bad capture that was closest to it
            params.update(closest=near.strftime("%Y%m%d%H%M%S"), sort="closest", limit="5")
        try:
            response = self._wayback_get(self.CDX_URL, params=params, timeout=30)
            if 400 <= response.status_code < 500 and response.status_code != 429:
                # An answer that no retry changes: the site is excluded, or the address is not accepted.
                self._cdx_failures = 0
                answer = (
                    str(response.headers.get("x-archive-wayback-runtime-error")).encode() + response.content[:65536]
                )
                self._index_problem = (
                    self.NO_ACCESS
                    if b"blocked site" in answer.lower()
                    else f"the Wayback Machine refused the search for captures (HTTP {response.status_code})"
                )
                if not self._choosing_start:
                    self._warn(f"No other capture could be looked up: {self._index_problem}")
                return None
            if response.status_code != 200:
                raise requests.exceptions.HTTPError(response=response)
            rows = response.json()
            if not isinstance(rows, list):
                raise ValueError("invalid CDX response")
        except Exception as error:
            # Not a refusal of the file: the replay answered, and failed lookups
            # have a limit of their own.
            self._cdx_failures += 1
            self._index_silent = True
            refusal = "timeout" if self._timed_out(error) else self._refusal(error)
            if isinstance(error, requests.exceptions.ChunkedEncodingError):
                refusal = "cut off"
            self._index_problem = self.INDEX_PROBLEMS.get(
                refusal, "the Wayback Machine sent no readable answer. Run the same command again later"
            )
            if not self._choosing_start:
                problem = self._index_problem.replace("the same command again", self._same_command())
                self._warn(f"No other capture could be looked up: {problem}")
            if self._cdx_failures == self.CDX_MAX_CONSECUTIVE_FAILURES:
                self._warn("The index of the Wayback Machine is not answering; no more lookups in this run")
            return None
        self._cdx_failures = 0
        candidates = rows[1:]
        for row in reversed(candidates) if latest else candidates:
            if not isinstance(row, list) or not row or str(row[0]) == bad_timestamp:
                continue
            stamp = str(row[0])
            if bad_timestamp and re.fullmatch(r"[0-9]{4}", stamp):
                return stamp
            if re.fullmatch(r"[0-9]{14}", stamp):
                try:
                    datetime.strptime(stamp, "%Y%m%d%H%M%S")
                except ValueError:
                    continue
                return stamp
        if not self._choosing_start:  # there the error says it, with the address
            self._warn("No good capture found")
        return None

    def _fetch_nearest_good_capture(self, url: str, reason: str, is_html_page: bool, bad_response) -> bytes | None:
        """Replace a bad capture of url with the nearest good one, if any."""
        self._last_problem = f"no usable capture ({reason})"
        elsewhere = not self._is_internal_url(url)
        if elsewhere and not self._is_third_party(url):
            return None  # its host is asked for it instead
        if elsewhere or bad_response.status_code != 404:
            if (self._cdx_lookups_elsewhere if elsewhere else self._cdx_lookups) >= self.CDX_MAX_LOOKUPS:
                self._warn(
                    f"Already looked for {self.CDX_MAX_LOOKUPS} other captures in this run; not looking for this one"
                )
                return None
            if elsewhere:
                self._cdx_lookups_elsewhere += 1
            else:
                self._cdx_lookups += 1
        if self._cdx_failures < self.CDX_MAX_CONSECUTIVE_FAILURES:
            self._progress(f"         Capture is {reason}; looking for the nearest good one")
        # The capture Wayback served, which can differ from the one asked for.
        served = re.search(r"/web/(\d{14})", bad_response.url or "")
        bad_timestamp = served.group(1) if served else self.original_datetime.strftime("%Y%m%d%H%M%S")
        timestamp = self._nearest_good_timestamp(url, bad_timestamp)
        if self._index_silent:
            self._last_problem = f"{reason}; the capture index did not answer"
        if not timestamp:
            if not self._index_problem and not self._index_silent:
                self._last_problem = f"no usable capture ({reason}), at any date"
            return None
        self._last_problem = f"no usable capture ({reason})"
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
            self._last_problem = f"no usable capture ({reason})"
            self._warn(f"The capture at {timestamp} is not usable either")
            return None
        if served := re.search(r"/web/(\d{14})", response.url or ""):
            timestamp = served[1]  # a redirect can lead to another date
        if not self.config.quiet:
            print(f"         Not usable at this date ({reason}); using the capture of {_day(timestamp)}", flush=True)
        if url == self.config.base_url:
            # Assets resolve around the capture actually used.
            self.original_timestamp = timestamp
            self.original_datetime = self.config.capture_date(timestamp)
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

    def _reject_corrupted_font(self, content: bytes, url: str) -> bool:
        """True when a font came back as an HTML page: say so, and have its
        references removed from the stylesheets."""
        if not self._is_corrupted_font(content, url):
            return False
        if self._is_third_party(url):
            return True  # its rule keeps the real address
        self.corrupted_fonts.add(self._normalize_url(url, self.config.base_url or ""))
        self._warn("Font file is corrupted (HTML error page) - will be removed from CSS")
        return True

    def _can_fetch_live(self, url: str) -> bool:
        if not _host_matches(url, self.LIVE_FALLBACK_HOSTS):
            return False
        host = (urlparse(url).hostname or "").removesuffix(".").removeprefix("www.")
        site = (urlparse(self.config.base_url or "").hostname or "").removesuffix(".").removeprefix("www.")
        return host != site

    def download_file(self, url: str) -> bytes | None:
        """Download a file from the given URL with timeframe fallback.

        When the capture of that date is an error or missing, the index is asked
        once for the nearest good one. When the archive answered that it has no
        copy, and the URL is on a well-known CDN (LIVE_FALLBACK_HOSTS), tries
        that CDN live.
        """
        self._last_charset = self._last_guess = None
        self._last_content_type = ""
        self._last_incomplete = False
        self._last_failure = None
        self._last_problem = None
        self._index_silent = False
        self._last_final_url = None
        if self._font_bodies and (font := self._font_bodies.pop(self._tracking_key(url), None)):
            # The probe of its stylesheet fetched it, and tried the live CDN for a broken one.
            self._last_final_url = self._font_sources.pop(self._tracking_key(url), None)
            return None if self._reject_corrupted_font(font, url) else font
        live = self._can_fetch_live(url)
        content = self._download_capture(url, live)
        # Not after a refusal, nor while the index is silent: the archive may have the file, and the live one can be newer.
        if (
            live
            and self._last_failure is None
            and not self._index_silent
            and (
                content is None or self._is_html_instead_of_asset(content, url) or self._is_corrupted_font(content, url)
            )
        ):
            replacement = self._fetch_from_live_cdn(url)
            if replacement is not None:
                return replacement
        if content is not None and self._reject_corrupted_font(content, url):
            return None
        return content

    def _download_capture(self, url: str, live: bool) -> bytes | None:
        """Try the archive, with the nearest good capture when the one asked for is none."""
        parsed = urlparse(url)
        # A referenced stylesheet, script or image, or a Google Fonts stylesheet, is
        # never a page, whatever the URL looks like; asking for the iframe view
        # of one returns the Wayback wrapper rather than the file.
        is_html_page = (
            not live
            and not self._is_google_fonts_css(url)
            and self._referenced_kind(url) not in ("stylesheet", "script", "image")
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

                # Any body is the page, except the Wayback interface around nothing
                if content and not (
                    b"<title>wayback machine</title>" in content[:5000].lower() and b"<body" not in content.lower()
                ):
                    return content
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as e:
                self._last_failure = self._refusal(e)
                return None
            except requests.exceptions.HTTPError as error:
                if error.response is not None and error.response.status_code == 404:
                    return None  # never captured
            except _RejectedResponse as error:
                self._last_problem = str(error)
                return None
            except Exception:
                # If if_ version fails, fall through to regular download
                pass

        wayback_url = self._convert_to_wayback_url_with_timestamp(url)
        try:
            response = self._probed_answers.pop(wayback_url, None)
            if isinstance(response, Exception):
                raise response
            if response is None:
                response = self._wayback_get(wayback_url, timeout=15)
            elif response.status_code >= 400:
                self._note_http_problem(response)
            reason = self._bad_capture_reason(response)
            if reason:
                return self._fetch_nearest_good_capture(url, reason, is_html_page, response)
            response.raise_for_status()
            return self._body_of(response)
        except requests.exceptions.HTTPError as e:
            self._last_failure = self._refusal(e)
        except Exception as e:
            self._last_failure = self._refusal(e)
            if isinstance(e, (_RejectedResponse, requests.exceptions.TooManyRedirects)):
                self._last_problem = str(e)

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
            return "unavailable" if self._timed_out(outcome) else "connection"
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
    def _timed_out(error) -> bool:
        """True for no answer in time, also when the retries ended in it: then
        urllib3 hands it over wrapped in a ConnectionError."""
        from urllib3.exceptions import ReadTimeoutError

        reason = error.args[0] if error.args else None
        reason = getattr(reason, "reason", reason)
        return isinstance(error, requests.exceptions.ReadTimeout) or isinstance(reason, ReadTimeoutError)

    @staticmethod
    def _never_connected(error) -> bool:
        """True when the line was down (no name, no answer, a cut TLS handshake), so
        that the archive never saw the request. A wrong certificate stays wrong."""
        reason = error.args[0] if error.args else None
        reason = getattr(reason, "reason", reason)
        return isinstance(
            reason, (ConnectTimeoutError, NewConnectionError, ProxyError, TLSError)
        ) and "CERTIFICATE_VERIFY_FAILED" not in str(reason)

    # As many redirects as requests follows by default.
    MAX_REDIRECTS = 30
    # Seconds to wait before a connection that could not be opened is tried again.
    RECONNECT_WAITS = (1, 2, 4)
    # How often a file whose body was cut off is asked for again.
    BODY_RETRIES = 2
    # No single file is read past this size.
    MAX_BODY_BYTES = 512 * 1024 * 1024

    def _wayback_get(self, url: str, **kwargs):
        """GET from the Wayback Machine, paced, with the body read under the
        size cap. Redirects are followed here, one by one, so that a URL that
        is no capture is never asked: it raises _RejectedResponse instead.

        A body cut half-way is asked for again: the retries of the session end
        once the headers have come."""
        redirects = cuts = drops = 0
        pause = 0.0
        asked, new_cookie = {url}, False
        while redirects <= self.MAX_REDIRECTS:
            self._pace(url, pause, "No connection" if pause else "")
            pause = 0.0
            try:
                response = self.session.get(url, stream=True, allow_redirects=False, **kwargs)
            except requests.exceptions.RequestException as error:
                if isinstance(error, requests.exceptions.SSLError):
                    self._last_problem = "TLS connection failed"
                elif self._timed_out(error):
                    self._last_problem = "the Wayback Machine did not answer in time"
                if drops == len(self.RECONNECT_WAITS) or not self._never_connected(error):
                    raise
                pause = self.RECONNECT_WAITS[drops]
                drops += 1
                self._last_problem = None
                continue
            # Even after retries run out, respect the pause before the next file.
            if response.status_code in (429, 503) and not response.headers.get("memento-datetime"):
                wait = self._retry.get_retry_after(response)
                if wait:
                    self._cooldown = time.monotonic() + wait
            if response.status_code >= 400 and url != self.CDX_URL:
                self._note_http_problem(response)
            final = getattr(response, "url", None)
            if isinstance(final, str) and final:
                self._require_wayback(final, response)
            target = self._redirect_target(response)
            if target is None:
                try:
                    body = self._read_body(response)
                    if response.status_code == 403 and b"has been excluded from the Wayback Machine" in body:
                        self._last_problem = self.NO_ACCESS
                    if getattr(response, "_incomplete_gzip", False) is True and response.status_code == 200:
                        cuts += 1
                        if cuts <= self.BODY_RETRIES:
                            response.close()
                            continue
                    return response
                except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError):
                    response.close()
                    if response.status_code >= 400:
                        # An answer, however little of its error page came.
                        response._content, response._content_consumed = b"", True
                        return response
                    cuts += 1
                    if cuts > self.BODY_RETRIES:
                        self._last_problem = "the answer of the Wayback Machine was cut off"
                        raise
                    continue
            self._require_wayback(target, response)
            self._drop_body(response)
            if self.config.exclude and self.config.excluded(self._unwrap_wayback(target)):
                raise _RejectedResponse("redirect target excluded")
            asked.add(str(final))
            if target in asked:
                # A cookie can make the next answer at the same URL different, once.
                if new_cookie or not response.headers.get("Set-Cookie"):
                    raise requests.exceptions.TooManyRedirects("its captures redirect in a circle")
                new_cookie = True
            asked.add(target)
            url = target
            redirects += 1
            kwargs.pop("params", None)  # they belong to the first URL only
        raise requests.exceptions.TooManyRedirects(f"more than {self.MAX_REDIRECTS} redirects")

    def _note_http_problem(self, response) -> None:
        status = response.status_code
        self._last_problem = "no usable capture (HTTP 404)" if status == 404 else f"HTTP {status}"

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
            self._warn(f"Wayback redirected to a page that is no capture, ignored: {url[:80]}")
            raise _RejectedResponse(f"the archive redirects to a page that is no capture: {url}")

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
            self._warn("Wayback redirected to an address that is not valid UTF-8, ignored")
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

    @staticmethod
    def _gzip_chunks(response):
        """Read bounded chunks and check the end of every gzip member.

        iter_content can return a prefix as if the stream ended normally.
        """
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        empty = True
        kept = b""
        try:
            for data in response.raw.stream(65536, decode_content=False):
                empty = empty and not data
                data, kept = kept + data, b""
                while data:
                    if decoder.eof:
                        data = data.lstrip(b"\0")
                        if data in (b"", b"\x1f"):
                            kept = data  # the next member can start between two chunks
                            break
                        if not data.startswith(b"\x1f\x8b"):
                            # The file is complete. Browsers ignore what a server put after it.
                            response.close()
                            response._incomplete_gzip = False
                            return
                        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    yield decoder.decompress(data, 65536)
                    data = decoder.unused_data if decoder.eof else decoder.unconsumed_tail
        except zlib.error as error:
            response.close()
            raise requests.exceptions.ContentDecodingError("invalid gzip stream") from error
        except TransportError as error:
            response.close()
            raise requests.exceptions.ChunkedEncodingError(error) from error
        response._incomplete_gzip = not (decoder.eof or empty)

    def _read_body(self, response) -> bytes:
        """Read a streamed body, at most MAX_BODY_BYTES; later reads of
        response.content get the same bytes. Raises _RejectedResponse past the
        cap. Anything that is not a real requests.Response (a test double)
        gives its .content."""
        if not isinstance(response, requests.Response):
            return response.content
        if response._content_consumed:
            return response.content
        too_big = f"File is larger than {self.MAX_BODY_BYTES // (1024 * 1024)} MiB, skipped"
        length = response.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > self.MAX_BODY_BYTES:
            response.close()
            self._warn(too_big)
            raise _RejectedResponse("body too large")
        body = io.BytesIO()  # getvalue() shares its bytes, where bytes(bytearray) copies them
        encoding = response.headers.get("Content-Encoding", "").strip().lower()
        chunks = (
            self._gzip_chunks(response)
            if encoding in ("gzip", "x-gzip") and hasattr(response.raw, "stream")
            else response.iter_content(chunk_size=65536)
        )
        for chunk in chunks:
            body.write(chunk)
            if body.tell() > self.MAX_BODY_BYTES:
                response.close()
                self._warn(too_big)
                raise _RejectedResponse("body too large")
        response._content = body.getvalue()
        response._content_consumed = True
        return response._content

    @staticmethod
    def _is_a_part(response) -> bool:
        """True for the capture of an answer to a player that asked for a piece of the file."""
        headers = getattr(response, "headers", {})
        found = headers.get("Content-Range") or headers.get("x-archive-orig-content-range") or ""
        piece = re.match(r"\s*bytes\s+(\d{1,18})-(\d{1,18})/(\d{1,18})\b", str(found), re.IGNORECASE)
        if getattr(response, "status_code", None) != 206 or not piece:
            return False
        first, last, size = map(int, piece.groups())
        return first > 0 or last + 1 < size

    def _body_of(self, response) -> bytes:
        """The response body, remembering the charset its Content-Type named."""
        content_type = str(getattr(response, "headers", {}).get("Content-Type") or "")
        self._last_content_type = content_type.partition(";")[0].strip().lower()
        match = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", content_type, re.IGNORECASE)
        self._last_charset = match.group(1) if match else None
        self._last_guess = getattr(response, "headers", {}).get("x-archive-guessed-charset")
        self._last_final_url = getattr(response, "url", None)
        self._last_incomplete = getattr(response, "_incomplete_gzip", False) is True or self._is_a_part(response)
        content = response.content
        label = (self._last_charset or "").lower()
        if label.startswith("utf-16") and b"\0" in content[:4] and content[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            # Only the header says so. In the copy, and for every check of the content, the mark does.
            content = (codecs.BOM_UTF16_BE if label == "utf-16be" else codecs.BOM_UTF16_LE) + content
        return content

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
        ext = self._file_extension(urlparse(url).path)
        expects_asset = (
            ext in self.ASSET_EXTENSIONS
            or self._can_fetch_live(url)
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
        if self.config.excluded(url) or not self._can_fetch_live(url):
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
            self._progress(f"         🔄 Wayback failed, trying CDN: {url[:80]}...")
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

        if self._reject_corrupted_font(content, url) or self._is_html_instead_of_asset(content, url):
            return None

        self._progress("         ✓ Downloaded from CDN (live fallback)")
        return content
