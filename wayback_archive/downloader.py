"""Core downloader module for Wayback-Archive.

The names it imports and does not use were part of this module before it was split.
Scripts and tests import them from here, or replace them here.
"""

import builtins  # noqa: F401
import codecs  # noqa: F401
import hashlib
import mimetypes
import os
import posixpath
import re
import sys  # noqa: F401
import time
import traceback  # noqa: F401
import unicodedata  # noqa: F401
from array import array
from collections.abc import Callable
from datetime import datetime, timedelta  # noqa: F401
from itertools import chain, islice  # noqa: F401
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit  # noqa: F401

import requests  # noqa: F401
from bs4 import BeautifulSoup, Comment, Tag  # noqa: F401
from bs4.dammit import EncodingDetector  # noqa: F401
from requests.adapters import HTTPAdapter  # noqa: F401
from urllib3.exceptions import InvalidHeader, MaxRetryError  # noqa: F401
from urllib3.util.retry import Retry  # noqa: F401

from wayback_archive.address import (
    _DOT_SEGMENT,  # noqa: F401
    _remove_dot_segments,  # noqa: F401
    urlparse,
)
from wayback_archive.base import (
    SettingsError,
    _ArchiveSession,  # noqa: F401
    _PoliteRetry,  # noqa: F401
)
from wayback_archive.config import Config  # noqa: F401
from wayback_archive.fetch import _RejectedResponse  # noqa: F401
from wayback_archive.page import (
    PageRewriter,
    _attr_text,  # noqa: F401
)
from wayback_archive.paths import (
    _IGNORABLE,  # noqa: F401
    UnsafeOutputPathError,
    _fold_name,  # noqa: F401
)
from wayback_archive.result import DownloadResult
from wayback_archive.storage import _check_storage, _StorageUnavailable
from wayback_archive.summary import Summary, _count, _day, _size
from wayback_archive.terminal import (
    _print_traceback,
    _visible,  # noqa: F401
    print,
)
from wayback_archive.urls import (
    _host_matches,
)


class WaybackDownloader(PageRewriter, Summary):
    """Main downloader class for Wayback Machine archives."""

    def _get_file_type_from_url(self, url: str) -> str:
        """Get a human-readable file type from URL."""
        parsed = urlparse(url)
        path = parsed.path.lower()

        # Check for Google Fonts CSS files (they don't have .css extension)
        if self._is_google_fonts_css(url):
            return "CSS"
        if not self._file_extension(path):
            named = {"stylesheet": "CSS", "script": "JavaScript", "image": "Image"}
            if kind := named.get(self._referenced_kind(url) or ""):
                return kind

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

    def _output_file(self, url: str) -> Path:
        """Where to write url. UnsafeOutputPathError when that is no place for an archived file."""
        path = self._get_local_path(url)
        self._require_inside_output(path)
        if self._is_own_file(path):
            raise UnsafeOutputPathError("that name is kept for this tool's own files")
        return path

    MAX_CONSECUTIVE_REFUSALS = 5
    # What a reason can say more exactly than _last_failure.
    SLOW_OR_CUT = (("in time", "timeout"), ("cut off", "cut off"))
    # _last_failure in words.
    REFUSALS = {
        "connection": "the connection to the Wayback Machine failed",
        "throttled": "the Wayback Machine asks for fewer requests",
        "unavailable": "the Wayback Machine did not answer",
    }

    def _follow_start_redirect(self, url: str, crawled: str | None = None) -> str:
        """When the start capture redirected to another host, crawl that host.

        Otherwise every link on the page looks external and the archive is
        one broken page. Returns the URL asked for, on that host: it names the
        file the page is stored as, wherever on the host the page is.

        crawled is the host that the files saved by an earlier run are from.
        """
        final = self._extract_original_url_from_path(self._last_final_url or "")
        reached = urlparse(final or url)
        now = self._site_host(self._strip_default_port(reached.netloc.lower(), reached.scheme))
        if crawled and now != self._site_host(crawled):
            raise RuntimeError(
                f"The start page now comes from {now}, and the files in {self.config.output_dir} are from {crawled}. "
                "Make a new copy in a new folder with -o"
            )
        if not final:
            return url
        parsed = urlparse(final)
        folder, asked = (unquote(urlparse(u).path).rpartition("/")[0] + "/" for u in (final, url))
        host = self._strip_default_port(parsed.netloc.lower(), parsed.scheme)
        if not host or self._site_host(host) == self._site_host(self.config.domain or ""):
            # --stay-in-path follows /blog to /blog/, but not out to the whole site.
            if not asked.startswith(folder):
                self._scope_url = final
            return url
        self._scope_url = final
        self._warn(f"The capture of {url} redirects to {final}; archiving {host} instead")
        self.config.base_url = final
        self.config.domain = host
        named = urlparse(url)._replace(scheme=parsed.scheme, netloc=host).geturl()
        if urlparse(named)[2:5] != (parsed.path or "/", parsed.params, parsed.query):
            # The page keeps the name index.html. The home page of the new host is another
            # page, and _own_name now gives it another name.
            self._names[self._name_key(self._tracking_key(named))] = "start page"
        return named

    # Every date was looked at, so another one is no advice.
    ONLY_ERRORS = "the Wayback Machine has no good capture of it from any date. Try another page of the site"

    @staticmethod
    def _no_copy(url: str) -> str:
        return (
            "the Wayback Machine has no usable copy of it. Check the spelling. "
            f"If https://web.archive.org/web/*/{url} lists captures, they are error pages or redirects: "
            "try another page of the site"
        )

    def _start_problem(self, url: str, refusal: str | None) -> str:
        """Why the start page could not be saved, and what to do about it."""
        reason = self._failure_reasons.get(url) or self._failure_reasons.get(self._start_url) or ""
        if refusal:
            detail = re.search(r"HTTP 5\d\d|TLS connection failed", reason)
            cause = next((cause for words, cause in self.SLOW_OR_CUT if words in reason), refusal)
            problem = self.INDEX_PROBLEMS[cause]
            return problem + (f" ({detail[0]})" if detail else "")
        if self._index_silent:
            return f"{reason}. Run the same command again later"
        if archived := re.match(r"no usable capture \((archived HTTP \d+|Cloudflare .*)\)", reason):
            if self._index_problem:  # the index refused to look for another one
                return f"the archived page is itself an error page ({archived[1]}), and {self._index_problem}"
            problem = f"the archived page is itself an error page ({archived[1]}), and "
            if reason.endswith("at any date"):
                return problem + self.ONLY_ERRORS
            return (
                f"{problem}the nearest other capture is not usable either. "
                f"Try another page, or another date from https://web.archive.org/web/*/{url}"
            )
        if not reason or reason.startswith("no usable capture"):
            return self._no_copy(url)
        return reason

    STATE_SAVE_EVERY = 25

    def _jquery_from_cdn(self, url: str) -> bytes | None:
        """jQuery from code.jquery.com, for a core library Wayback does not have: the version
        the URL names (x.y also as x.y.0), then 3.7.1. A ?ver= is often WordPress's version, not jQuery's."""
        if not self.config.external_assets:
            return None
        content = None
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        if re.fullmatch(r"jquery(?:-\d+(?:\.\d+)+)?(?:\.min)?\.js", name, re.I):
            match = re.search(r"jquery[-./@]?v?(\d+\.\d+(?:\.\d+)?)|[?&]ver=(\d+\.\d+(?:\.\d+)?)", url, re.I)
            versions: list[str] = []
            if match:
                named = match.group(1) or match.group(2)
                versions = [named] + ([named + ".0"] if named.count(".") == 1 else [])
            for version in dict.fromkeys(versions + ["3.7.1"]):
                other = version not in versions
                if other and not versions:
                    self._progress("         jQuery version unknown or not on code.jquery.com; substituting 3.7.1")
                content = self._fetch_from_live_cdn(f"https://code.jquery.com/jquery-{version}.min.js")
                if content:
                    if other and versions:
                        self._warn(f"jQuery {versions[0]} is not on code.jquery.com; saved version 3.7.1 in its place")
                    break
        return content

    # Python's own table, the same everywhere. The shared one also reads the
    # system's files, and some of those call .css or .js plain text.
    _MIME_TYPES = mimetypes.MimeTypes()

    def _content_type(self, url: str, content: bytes, local_path: Path) -> str | None:
        """What a file is: by its URL, then how it was referenced, then its first bytes. None: unknown."""
        parsed = urlparse(url)
        # Only the name: guess_type would parse a whole path as a URL. With "_" in
        # front as in its stored name, or /.css would have no type.
        content_type, encoding = self._MIME_TYPES.guess_type("./_" + unquote(posixpath.basename(parsed.path)))
        # manual.html.gz is no page, unless the answer was already decompressed.
        if encoding and content.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ")):
            return "application/octet-stream"
        # A server-side page is whatever its script sent, so let the content
        # decide. So is a wiki page about a file (File:Cat.jpg).
        if not self._file_extension(parsed.path):
            content_type = None
        # Google Fonts CSS files have no .css extension
        if self._is_google_fonts_css(url):
            content_type = "text/css"

        # A URL with no extension tells us nothing about its type, but the
        # element that referenced it does. Asked before the guesses: many a
        # script opens with /* or holds "<svg" in a string.
        if not content_type and not self._opens_as(content, b"html"):
            content_type = {"stylesheet": "text/css", "script": "application/javascript"}.get(
                self._kind_by_path.get(str(local_path), "")
            )

        # Try to detect from actual content if still unknown
        if not content_type and len(content) > 0:
            content_stripped = content.lstrip()
            if self._opens_as(content, b"html"):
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
        return content_type

    def _note_unwritable(self, url: str, local_path: Path, error: BaseException) -> None:
        """Have the next run ask again for a file that a repaired folder can take."""
        # Windows says "access denied" for a name that a folder has. No repair helps there.
        if isinstance(error, PermissionError) and str(local_path) != self._start_page and not local_path.is_dir():
            self._unserved[url] = str(local_path)

    def _save(self, url: str, local_path: Path, data: bytes | str, encoding: str | None = None) -> None:
        try:
            self._write_file(local_path, data, encoding)
        except OSError as error:
            self._failure_reasons[url] = f"write failed ({error})"
            self._note_unwritable(url, local_path, error)
            raise
        self.config.downloaded_files[url] = str(local_path)

    def _store(
        self, url: str, content: bytes, charset: str | None, local_path: Path, enqueue: Callable[..., bool]
    ) -> bool:
        """Process one downloaded file, write it and queue what it names.

        False when the file failed and that was printed; what it raises is the caller's to print.
        """
        content_type = self._content_type(url, content, local_path)
        parsed = urlparse(url)
        # Check for Google Fonts CSS files first (they don't have .css extension)
        is_google_fonts_css = self._is_google_fonts_css(url)

        # Process based on content type - be more conservative about what we treat as HTML
        # A URL of a page can answer with a PDF, an icon, JSON or CSV, so it
        # is a page only when its body is markup.
        is_html = not is_google_fonts_css and (
            content_type == "text/html"
            or (
                not content_type
                and self._is_html_url(url, parsed)
                and self._can_be_page(self._last_content_type)
                and self._looks_like_markup(content)
            )
        )
        if is_html and self._other_host(url):
            self._failure_reasons[url] = "HTML instead of an asset"
            self._warn("Failed: got an HTML page instead of the file")
            return False
        self._marks = [] if self.config.make_internal_links_relative else None
        if is_html:
            return self._store_page(url, content, charset, local_path, enqueue)
        if content_type == "text/css":
            return self._store_stylesheet(url, content, charset, local_path, enqueue)
        if content_type in ("application/javascript", "text/javascript"):
            return self._store_script(url, content, charset, local_path, enqueue)
        if content_type and content_type.startswith("image/"):
            format_map = {
                "image/jpeg": "JPEG",
                "image/png": "PNG",
                "image/gif": "GIF",
                "image/webp": "WEBP",
            }
            img_format = format_map.get(content_type)
            if content_type == "image/svg+xml":
                content = self._strip_wayback_svg_head(content)
            # Anything else (.ico, .svg, .bmp) is written as it came.
            if img_format:
                content = self._optimize_image(content, img_format)
        self._save(url, local_path, content)
        return True

    # A page of this many tags needs about 1 GB of memory. Real ones stay far below.
    MAX_TAGS = 1_000_000

    def _store_page(
        self, url: str, content: bytes, charset: str | None, local_path: Path, enqueue: Callable[..., bool]
    ) -> bool:
        """Rewrite a page, save it and queue its links. One that cannot be processed is saved as it came and counts as failed."""
        try:
            self._progress("         Processing HTML and extracting links...")
            # Saved as UTF-8; bs4 rewrites the <meta charset> to match.
            self._links_removed = 0
            html = self._decode_text(content, charset, is_html=True, guess=self._last_guess)
            if html.count("<") > self.MAX_TAGS:
                self._save(url, local_path, content)
                self._failure_reasons[url] = "too many tags to process, saved as it came"
                self._warn(f"Failed: {self._failure_reasons[url]}")
                return False

            processed_html, new_links = self._process_html(html, url)
        except _StorageUnavailable:
            raise
        except Exception as e:
            self._complain(f"Error processing HTML for {url}: {e}")
            _print_traceback()
            # The raw HTML is still saved, but its links are
            # neither rewritten nor followed: the page failed.
            try:
                self._save(url, local_path, content)
            except _StorageUnavailable:
                raise
            except Exception as save_error:
                self._complain(f"Error saving file {local_path}: {save_error}")
            return False

        # Save HTML
        try:
            processed_html, places = self._settle_marks(processed_html)
            self._save(url, local_path, processed_html, "utf-8")
            self._note_external_links(local_path, processed_html, places)
            self._defer_font_cleanup(url, processed_html)
        except _StorageUnavailable:
            raise
        except Exception as e:
            self._complain(f"Error saving HTML to {local_path}: {e}")
            return False

        self._pages[str(local_path)] = self._links_removed
        if queued := sum([enqueue(link_url) for link_url in new_links]):
            self._progress(f"         Found {_count(queued, 'new link')} to download")
        return True

    def _store_stylesheet(
        self, url: str, content: bytes, charset: str | None, local_path: Path, enqueue: Callable[..., bool]
    ) -> bool:
        """Queue what a stylesheet names, rewrite it and save it. One that cannot be processed is saved as it came."""
        # It is saved as UTF-8, so its @charset has
        # to say so or the browser decodes it the old way.
        css = re.sub(
            r'^\s*@charset\s+["\'][^"\']*["\']\s*;',
            '@charset "utf-8";',
            self._strip_wayback_wrapper(
                self._decode_text(content, charset, hint=self._charset_hints.get(str(local_path)))
            ),
            count=1,
            flags=re.IGNORECASE,
        )
        original_css = css
        # Where its relative references start; asked now, a font probe changes the answer.
        base_url = self._answering_url(url)

        try:
            self._progress("         Processing CSS and extracting resources...")
            # Its references resolve against its own address, and its links
            # start from its own folder.
            css, css_urls = self._localize_css(css, base_url, from_url=url)
            if css_urls:
                self._progress(f"         Found {_count(len(css_urls), 'resource')} in CSS")
            for css_url in css_urls:
                # Files on fonts.gstatic.com are external, but stored here to avoid CORS issues.
                if self._is_fetched_from_css(css_url) and enqueue(css_url):
                    if _host_matches(css_url, self.GOOGLE_FONT_HOSTS):
                        self._progress(f"         📥 Queued Google Font file for download: {css_url[:80]}...")

            css = self._minify_css(css)
        except Exception as e:
            self._complain(f"Warning: Error processing CSS for {url}: {e}")
            # Use original content if processing fails
            css = original_css

        try:
            css, places = self._settle_marks(css)
            self._save(url, local_path, css, "utf-8")
            self._note_external_links(local_path, css, places)
            self._defer_font_cleanup(url, css)
        except _StorageUnavailable:
            raise
        except Exception as e:
            self._complain(f"Error saving CSS to {local_path}: {e}")
            return False
        return True

    def _note_external_links(self, path: Path, text: str, places: list[tuple[int, int, str, str, str]]) -> None:
        self._external_links.pop(str(path), None)
        if places:
            digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
            numbers = array("Q")
            for position, length, url, link, written in places:
                number = self._external_refs.setdefault((url, link, written), len(self._external_refs))
                numbers.extend((position, length, number))
            self._external_links[str(path)] = digest, numbers

    def _link_to_stored_name(self, url: str, link: str) -> str:
        """A link that was written before the answer to url settled the name of its file."""
        path = re.match(r"[^?#]*", link)
        if path is None or not path.group().endswith(self.DEFAULT_EXTENSION):
            return link  # named for good, or not an address but another part of the tag
        name = self._encode_link_path(self._get_local_path(url).name)
        return posixpath.join(posixpath.dirname(path.group()), name) + link[path.end() :]

    def _before_linking(
        self, data: bytes, digest: str, places: "array[int]", links: list[bytes], written: list[bytes]
    ) -> bytes | None:
        """A file as the progress knows it, from what a run made of it that was killed before it
        saved its progress: some addresses are links by now. None when anything else differs."""
        parts = []
        end = moved = size = 0
        for position, length, number in zip(*[iter(places)] * 3, strict=True):
            at, address = position + moved, written[number]
            found = next((t for t in sorted((address, links[number]), key=len)[::-1] if data.startswith(t, at)), None)
            size += len(address)
            # The addresses of an edited progress file can be of any size.
            if found is None or len(address) != length or at < end or size > 10 * len(data) + 100_000:
                return None
            parts += [data[end:at], address]
            end = at + len(found)
            moved += len(found) - length
        before = b"".join([*parts, data[end:]])
        return before if hashlib.sha256(before).hexdigest() == digest else None

    def _link_external_files(self) -> None:
        """Point the saved pages and stylesheets at the files of other hosts, and the
        pictures named by their answer, that are saved by now. The others keep their
        address, and a resumed run links those it gets. A file that somebody edited
        stays as it is."""
        written = [address.encode("utf-8", "replace") for _, _, address in self._external_refs]
        named = [
            self._link_to_stored_name(url, link).encode("utf-8", "replace") for url, link, _ in self._external_refs
        ]
        # The link of each file that is saved, None for the others.
        links = [
            link if self._is_saved(url) else None for link, (url, _, _) in zip(named, self._external_refs, strict=True)
        ]
        for name, (digest, places) in list(self._external_links.items()):
            path = Path(name)
            try:
                if all(links[number] is None for number in places[2::3]) or not self._may_rewrite(path):
                    continue
                if path.stat().st_size > self.MAX_BODY_BYTES:
                    continue
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    before = self._before_linking(data, digest, places, named, written)
                    if before is None:
                        continue
                    data = before
                parts, waiting = [], array("Q")
                end = size = 0
                for position, length, number in zip(*[iter(places)] * 3, strict=True):
                    # A link is about as long as its address. Only an edited progress file asks for more.
                    if size + position - end > 10 * len(data) + 100_000:
                        raise ValueError("the progress file does not fit it")
                    text = links[number]
                    if text is None:
                        text = data[position : position + length]
                        waiting.extend((size + position - end, length, number))
                    parts += [data[end:position], text]
                    size += position - end + len(text)
                    end = position + length
                if size > 10 * len(data) + 100_000:
                    continue
                data = b"".join([*parts, data[end:]])
                self._write_file(path, data)
                changed = hashlib.sha256(data).hexdigest()
                self._external_links[name] = changed, waiting
                if not waiting:
                    del self._external_links[name]
                for url, known in self._deferred_stylesheets.items():
                    if known == digest and self._tracking_key(url) == name:
                        self._deferred_stylesheets[url] = changed
            except _StorageUnavailable:
                raise
            except (OSError, ValueError) as error:
                print(f"Could not link {path} to files of other hosts: {error}", flush=True)

    def _defer_font_cleanup(self, url: str, text: str) -> None:
        """A limit or a refusal can stop the font probes before we know which entries
        to remove from a stylesheet, or from the <style> blocks of a page."""
        if "@font-face" in text.lower():
            self._deferred_stylesheets[url] = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()

    def _finish_font_cleanup(self) -> None:
        """Recheck only unchanged stylesheets and pages written by a limited run."""
        if not self.corrupted_fonts:
            return
        for url, digest in self._deferred_stylesheets.items():
            try:
                path = self._get_local_path(url)
                if not self._may_rewrite(path) or path.stat().st_size > self.MAX_BODY_BYTES:
                    continue
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    continue
                css = data.decode("utf-8")
                clean = self._remove_corrupted_fonts_from_css(css, url)
                if clean != css:
                    self._write_file(path, clean, "utf-8")
            except _StorageUnavailable:
                raise
            except (OSError, ValueError) as error:
                print(f"Could not finish removing broken fonts from {url}: {error}", flush=True)

    def _store_script(
        self, url: str, content: bytes, charset: str | None, local_path: Path, enqueue: Callable[..., bool]
    ) -> bool:
        """Queue the URLs a script names and save it."""
        js = self._strip_wayback_wrapper(
            self._decode_text(content, charset, hint=self._charset_hints.get(str(local_path)))
        )

        self._progress("         Processing JavaScript and extracting URLs...")
        # Extract URLs from JavaScript (may contain fetch, XMLHttpRequest, etc.)
        # A browser resolves them against the page, not the script.
        js_urls = self._extract_js_urls(js, self.config.base_url or url)
        if js_urls:
            self._progress(f"         Found {_count(len(js_urls), 'URL')} in JavaScript")
        for js_url in js_urls:
            enqueue(js_url)

        served = re.search(r"/web/(\d{14})", str(self._last_final_url or ""))
        js = self._restore_script_addresses(js, {self.original_timestamp, served and served[1]})
        js = self._minify_js(js)

        self._save(url, local_path, js, "utf-8")
        return True

    def download(self) -> DownloadResult:
        """Save the site, or go on with it. Nothing is asked for when the folder holds a complete copy of it."""
        for note in self.config.notes:
            print(note, flush=True)
        if self.config.excluded(self.config.base_url or ""):
            raise SettingsError("The start URL matches an exclusion. Check --exclude or EXCLUDE.")
        folder = Path(self.config.output_dir)
        made = [path for path in (folder, *folder.parents) if not path.exists()]
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with self._folder_lock():
                state = self._open_folder()
                if state and state["complete"]:
                    return self._complete_copy(state)
                return self._crawl(state)
        finally:
            # A run that saved nothing leaves no folder that was not there.
            for path in made:
                try:
                    path.rmdir()
                except OSError:
                    break

    def _complete_copy(self, state: dict) -> DownloadResult:
        """Say that the folder has what this command asks for."""
        start_page = self._saved_start_page()
        print(
            f"The copy of {self._start_url} in {self.config.output_dir} is "
            + f"{self._finished_title(len(state['failed'])) or 'complete'}. "
            + (f"It was captured on {captured}. " if (captured := self._captured()) else "")
            + "Nothing was downloaded. Use --fresh to download it again.",
            flush=True,
        )
        for line in [
            *self._incomplete_lines(),
            *self._empty_lines(),
            *([self._ended_line()] if self.config.quiet else []),
            self._open_line(),
        ]:
            print(line, flush=True)
        self._keep_failed_list(state["failed"], again=True)
        return DownloadResult(state["files_downloaded"], state["failed"], 0, self._start_date(), start_page)

    def _require_writable(self) -> None:
        """Find out before the first request that nothing can be saved."""
        probe = Path(self.config.output_dir) / f".wayback-archive-{os.getpid()}.part"
        try:
            probe.touch()
            probe.unlink()
        except OSError as error:
            raise OSError(error.errno, "Cannot write to the output folder", self.config.output_dir) from error

    def _crawl(self, state: dict | None) -> DownloadResult:
        """The crawl loop, from the start page or from where state stopped."""
        from collections import deque

        self._require_writable()
        # A run killed outright (SIGKILL, power loss) mid-write leaves its
        # temporary file behind; the target itself was never touched.
        for stale in Path(self.config.output_dir).rglob(".wayback-archive-*.part"):
            # Not a folder: 1.6.0 could store one under such a name.
            if stale.is_symlink() or not stale.is_dir():
                stale.unlink(missing_ok=True)

        # Start with the main page, or where an interrupted run of the same
        # URL stopped.
        if not state:  # who uses this from Python may have set another start since
            self._start_url = self._scope_url = self.config.base_url or ""
        start_url = self._start_url
        pending = [start_url]
        files_downloaded = before = 0  # before: by the runs that this one goes on from
        failed_urls: list[str] = []
        if state:
            pending = state["queue"]
            files_downloaded = state["files_downloaded"]
            failed_urls = state["failed_urls"]
            before = files_downloaded
            self._progress(
                f"Resuming: {_count(files_downloaded + len(failed_urls), 'file')} done, {len(pending)} queued"
            )
        if self._lookup_start:
            if not state:
                self._choosing_start = True
                self._progress(f"Looking up the capture of {start_url}")
                try:
                    stamp = self._nearest_good_timestamp(start_url, latest=self.config.timestamp is None)
                except (KeyboardInterrupt, SystemExit):
                    print("Stopped before anything was saved", flush=True)
                    raise
                self._choosing_start = False
                if not stamp:
                    raise RuntimeError(
                        f"Nothing was saved from {start_url}: {self._index_problem or self._no_copy(start_url)}"
                    )
                self.original_timestamp = stamp
                self.original_datetime = datetime.strptime(stamp, "%Y%m%d%H%M%S")
            self._progress(f"Using capture https://web.archive.org/web/{self.original_timestamp}/{start_url}")
        # Visited and queued URLs are keyed by the file they are stored as:
        # http/https and www twins, or ?v= cache-busters, are one file and are
        # fetched once, while each Google Fonts family set has its own file.
        # Keep discovery order within each group. A stylesheet can name
        # another stylesheet, so choose again after every file, even on resume.
        # The images a page names come before what its stylesheets name, as the page is read first.
        # The start page comes first, also when a resumed run has lost it.
        start, styles, scripts, assets, pages, retry = (deque[str]() for _ in range(6))
        queues = (start, styles, scripts, assets, pages, retry)

        def group(url: str, key: str) -> deque[str]:
            kind = self._kind_by_path.get(key)
            path = urlparse(url).path.lower()
            if kind == "stylesheet" or path.endswith(".css") or self._is_google_fonts_css(url):
                return styles
            if kind == "script" or path.endswith((".js", ".mjs")):
                return scripts
            if kind == "image" or self._file_extension(path) in self.ASSET_EXTENSIONS or self._is_third_party(url):
                return assets
            return pages

        def allowed(url: str, key: str) -> bool:
            return self._will_fetch(url, self._kind_by_path.get(key))

        queued_keys = set(self.config.visited_urls)
        retry_last = set(state.get("retry_last", [])) if state else set()
        for url in pending:
            key = self._tracking_key(url)
            if url != start_url and not allowed(url, key):
                continue
            queued_keys.add(key)
            (start if url == start_url else retry if url in retry_last else group(url, key)).append(url)
        # The progress of an earlier run stays until this one has a page to write.
        state_path = self._state_path()
        keep_old_state = state is None and os.path.lexists(state_path)

        def enqueue(link_url: str) -> bool:
            key = self._tracking_key(link_url)
            if not allowed(link_url, key):
                return False
            if key not in self.config.visited_urls and key not in queued_keys:
                queued_keys.add(key)
                group(link_url, key).append(link_url)
                return True
            return False

        # Requests in a row that Wayback throttled or did not answer. Past
        # MAX_CONSECUTIVE_REFUSALS the run stops rather than hammer it.
        # Every refused file goes to the end of the queue for the next run.
        refused = 0
        causes: set[str] = set()  # of the refusals in this row
        refused_start: str | None = None  # why the start page was refused
        # Files with a bad capture that the index gave no answer for: they wait for
        # the next run too, but do not stop this one.
        no_index: set[str] = set()
        # The files that the archive did not serve, by what the summary calls that.
        denied: dict[str, set[str]] = {}

        def requeue_refused():
            # At the end: a permanently damaged capture must not block the rest on resume.
            failed_urls[:] = [url for url in failed_urls if url not in self._unserved]
            self.config.visited_urls.difference_update(self._unserved.values())
            retry.extend(self._unserved)
            self._unserved.clear()

        def waiting_notes(advice: str) -> list[str]:
            """What the queues still hold, and how to get it: THEM in the advice is the files."""
            waiting = list(chain(*queues))
            if not waiting:
                return []
            them = "it" if len(waiting) == 1 else "them"
            advice = advice.replace("THEM", them)
            notes = [f"Waiting: {_count(len(waiting), 'file')}. Links to {them} do not open yet. {advice}"]
            if parts := sum(url != start_url and group(url, self._tracking_key(url)) is not pages for url in waiting):
                notes.append(f"  Files that saved pages need: {parts}. The pages can look incomplete")
            return notes

        stop_reason = None
        limited = False
        # The file being worked on, with the counts from before it, so an
        # interruption can put it back in the queue.
        in_flight = None
        started = time.monotonic()
        first_file = last_saved = len(self.config.visited_urls)
        # The host before a redirected start page moves the crawl, so an
        # interruption on that page can put both back. So does another capture its date.
        start_host = (self.config.base_url, self.config.domain, self._scope_url)
        start_date = (self.original_timestamp, self.original_datetime)
        # The same for its file and the name of that, when a resumed run asks for the page again.
        start_file: tuple[str, str] | None = None

        def start_failed() -> None:
            """Stay on the host and the date of the crawl, with the name kept for the start page."""
            self.config.base_url, self.config.domain, self._scope_url = start_host
            self.original_timestamp, self.original_datetime = start_date
            if start_file:
                self._start_page = start_file[0]
                self._names[self._name_key(start_file[0])] = start_file[1]

        self._progress(f"\n{'=' * 70}")
        self._progress("Wayback-Archive Downloader")
        self._progress(f"{'=' * 70}")
        self._progress(f"Starting URL: {self.config.base_url}")
        self._progress(f"Output directory: {self.config.output_dir}")
        if day := _day(self.original_timestamp):
            self._progress(f"Capture date: {day}")
        if self.config.max_files:
            self._progress(f"File limit: {self.config.max_files}")
        if self.config.from_environment:
            self._progress(f"Set in the environment or .env: {', '.join(self.config.from_environment)}")
        self._progress(f"{'=' * 70}", end="\n\n")

        try:
            while any(queues):
                in_flight = None
                # Less often in a large crawl: every time the whole file is written.
                if len(self.config.visited_urls) - last_saved >= max(self.STATE_SAVE_EVERY, last_saved // 20):
                    self._save_state(start_url, chain(*queues), files_downloaded, failed_urls, retry)
                    last_saved = len(self.config.visited_urls)
                # Check if we've reached the file limit (for testing). Failed
                # attempts count too, or a limited run could make hundreds of
                # requests past the limit.
                limit, visited, font = self.config.max_files, self.config.visited_urls, None
                full = bool(limit) and len(visited) + len(self._probed_fonts) >= (limit or 0)
                if full:
                    # A font that was checked counts from then on, and still gets its place in the copy.
                    checked = self._probed_fonts - visited
                    full = len(visited) + len(checked) >= (limit or 0)
                    font = next((url for url in assets if self._tracking_key(url) in checked), None)
                if full and not font:
                    limited = True
                    break

                if full and font:
                    assets.remove(font)
                    assets.appendleft(font)
                queue_size = sum(map(len, queues))
                queue = assets if full else next(q for q in queues if q)
                url = queue[0]
                # Record the head before removing it. Roll back any links
                # discovered by this file if it has to be processed again.
                sizes = tuple(map(len, queues))
                visited_key = None
                in_flight = (url, files_downloaded, len(failed_urls), sizes, self._dates)
                queue.popleft()
                if url == start_url and state:
                    # Asked for as the first run did: a redirect moves the crawl again.
                    known = str(self._start_file())
                    if (key := self._name_key(known)) in self._names:
                        start_file = known, self._names.pop(key)
                    self._start_page = None
                    self.config.base_url = self._scope_url = start_url
                    self.config.domain = urlparse(start_url).netloc

                try:
                    local_path = self._output_file(url)
                except UnsafeOutputPathError as e:
                    # Archived content asked us to write outside OUTPUT_DIR. Skip
                    # this file and keep archiving the rest of the site.
                    visited_key = url
                    self.config.visited_urls.add(url)
                    failed_urls.append(url)
                    self._failure_reasons[url] = f"unsafe path ({e})"
                    self._warn(f"Refused unsafe path for {url}: {e}", "⛔")
                    continue
                normalized_for_tracking = str(local_path)

                if normalized_for_tracking in self.config.visited_urls:
                    continue

                # Only count work done in this invocation, even on resume.
                completed = len(self.config.visited_urls) - first_file
                elapsed = time.monotonic() - started
                if completed and elapsed > 0:
                    self._progress(f"         Elapsed: {elapsed:.1f} s, {completed / elapsed:.2f} files/s")
                self._current_url, self._named_current = url, False
                # Show status
                file_type = self._get_file_type_from_url(url)
                current_file_num = len(self.config.visited_urls) + 1
                limit_info = f" (limit: {self.config.max_files})" if self.config.max_files else ""
                self._progress(f"[{current_file_num}{limit_info}] Downloading {file_type}: {url}")
                if queue_size > 1:
                    self._progress(f"         Queue: {_count(queue_size - 1, 'file')} remaining")

                visited_key = normalized_for_tracking
                self.config.visited_urls.add(normalized_for_tracking)

                content = self.download_file(url)
                refusal = self._last_failure
                if url == start_url:
                    refused_start = refusal
                if not content:
                    # A refused file may well be in the archive: the next run asks again.
                    if not refusal and not self._index_silent:
                        content = self._jquery_from_cdn(url) or content

                    if content is None or (not content and url == start_url):
                        if url == start_url:
                            start_failed()
                        failed_urls.append(url)
                        reason = self._last_problem or self.REFUSALS.get(refusal or "", "no usable capture")
                        cut = "cut off" in reason
                        if self._last_problem and refusal and refusal not in reason and not cut:
                            reason += f" ({refusal})"
                        if self._is_third_party(url):
                            reason += "; the copy keeps its address"
                        self._failure_reasons[url] = reason
                        self._warn(f"Failed to download: {reason}")
                        # Only a file no fallback could save counts as refused.
                        if not refusal:
                            refused = 0
                            if self._index_silent:
                                no_index.add(url)
                                self._unserved[url] = normalized_for_tracking
                            continue
                        self._unserved[url] = normalized_for_tracking
                        note = "Refused or not answered by the Wayback Machine"
                        if refusal == "connection":
                            note = "Answers that were cut off" if cut else "No connection to the Wayback Machine"
                        denied.setdefault(note, set()).add(url)
                        if not refused:
                            causes.clear()
                        causes.add("cut" if cut else refusal)
                        refused += 1
                        if refused >= self.MAX_CONSECUTIVE_REFUSALS:
                            stop_reason = (
                                f"Stopped: {refused} requests to the Wayback Machine failed in a row, for different "
                                f"reasons. Check your network connection and run {self._same_command()} later to continue"
                                if len(causes) > 1
                                else f"Stopped: the Wayback Machine cut its answers off {refused} times in a row. "
                                f"Run {self._same_command()} later to continue"
                                if cut
                                else f"Stopped: the connection to the Wayback Machine failed {refused} times in a "
                                f"row. Check your network connection and run {self._same_command()} to continue"
                                if refusal == "connection"
                                else f"Stopped: the Wayback Machine refused {refused} requests in a row, because it "
                                + ("asks for fewer requests" if refusal == "throttled" else "is down or too slow")
                                + f". Run {self._same_command()} later to continue"
                            )
                            break
                        continue
                # Any answer, or a fallback that saved the file, ends a streak.
                refused = 0

                if self._is_html_instead_of_asset(content, url):
                    if url == start_url:
                        start_failed()
                    failed_urls.append(url)
                    self._failure_reasons[url] = "HTML instead of an asset"
                    self._warn("Failed: got an HTML page instead of the file")
                    continue
                if url == start_url:
                    if state is None:
                        # From here on the files on disk are those of this run, so its progress
                        # replaces any other. A run killed before the next save goes on from it.
                        self.config.visited_urls.discard(visited_key)
                        try:
                            self._save_state(start_url, [start_url], 0, [])
                        except _StorageUnavailable:
                            raise
                        except Exception as error:
                            print(f"Could not save the progress: {error}", flush=True)
                        keep_old_state = False
                    self._start_page = visited_key
                    # The queue of an earlier run is of its host, whether or not a file is left.
                    earlier = state is not None and (files_downloaded or any(queues))
                    url = self._follow_start_redirect(url, start_host[1] if earlier else None)
                    if start_url in failed_urls:  # in earlier runs
                        failed_urls[:] = [failed for failed in failed_urls if failed != start_url]
                        self._failure_reasons.pop(start_url, None)
                    self.config.visited_urls.add(visited_key)
                if self.config.make_internal_links_relative:
                    # Only then do the pages wait with their links for the name.
                    picture = self._picture_type(content)
                    if picture and local_path.suffix == self.DEFAULT_EXTENSION:
                        local_path = self._get_local_path(url, picture)
                        self.config.visited_urls.discard(visited_key)
                        if self._start_page == visited_key:
                            self._start_page = str(local_path)
                        visited_key = str(local_path)
                        self.config.visited_urls.add(visited_key)
                charset = self._last_charset
                incomplete = self._last_incomplete

                self._progress(f"         ✓ Downloaded ({_size(len(content))})")
                served = re.search(r"/web/(\d{14})", str(self._last_final_url or ""))

                try:
                    local_path.parent.mkdir(parents=True, exist_ok=True)
                except (OSError, RecursionError) as e:
                    _check_storage(e)
                    # A name too long for the filesystem, one already taken by a
                    # file, or more missing folders than mkdir can nest calls,
                    # costs this file only, not the rest of the run.
                    failed_urls.append(url)
                    self._failure_reasons[url] = f"cannot store ({e})"
                    self._note_unwritable(url, local_path, e)
                    self._warn(f"Cannot store {url}: {e}", "⛔")
                    continue

                self._probe_refusal = None
                self._page_empty = not content.strip()
                self._queued_assets = len(styles) + len(scripts) + len(assets)
                try:
                    saved = self._store(url, content, charset, local_path, enqueue)
                except _StorageUnavailable:
                    raise
                except Exception as e:
                    # One file that cannot be processed or written fails alone.
                    self._complain(f"Error processing {url}: {e}")
                    saved = False
                if self._probe_refusal:
                    # One of the stylesheet's fonts was refused. It is in the queue already.
                    causes = {self._probe_refusal}
                    refused += 1
                if saved:
                    self._incomplete_files.discard(url)
                    if incomplete:
                        self._incomplete_files.add(url)
                    files_downloaded += 1
                    if visited_key == self._start_page:
                        self._empty_start = self._page_empty
                    if served:
                        self._note_saved_date(served[1], visited_key == self._start_page)
                else:
                    failed_urls.append(url)
                    self._failure_reasons.setdefault(url, "processing failed")
            in_flight = None
            self._current_url = ""
            self._link_external_files()
            if not any(queues) and not self._unserved:
                self._finish_font_cleanup()
        except BaseException as error:
            self._current_url = ""
            # Ctrl-C or an unexpected error: the file being worked on goes
            # back in the queue and the state is saved for the next run.
            if in_flight:
                url, files_downloaded, failed_count, sizes, self._dates = in_flight
                self._unserved.pop(url, None)
                del failed_urls[failed_count:]
                if visited_key is not None:
                    self.config.visited_urls.discard(visited_key)
                    self._pages.pop(visited_key, None)
                if not queue or queue[0] != url:
                    queue.appendleft(url)
                for bucket, size in zip(queues, sizes, strict=True):
                    while len(bucket) > size:
                        bucket.pop()
                if url == start_url:
                    self._names.pop(self._name_key(self._start_page or ""), None)
                    self._start_page = None
                    start_failed()
            requeue_refused()
            try:
                self._link_external_files()
            except (Exception, KeyboardInterrupt):
                pass  # the resumed run does it; the state has to be saved
            try:
                if not keep_old_state:
                    self._save_state(start_url, chain(*queues), files_downloaded, failed_urls, retry)
            except OSError as e:
                print(f"Could not save the resume state: {e}", flush=True)
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                notes = waiting_notes(f"Run {self._same_command()} to continue")
                self._print_summary("Interrupted", files_downloaded, failed_urls, notes, before)
            raise

        # Without its start page a copy is of no use, whatever else it has.
        lost_start = files_downloaded > 0 and not self._saved_start_page()
        if lost_start and start_url not in start:
            self._unserved[start_url] = str(self._start_file())
        unserved = len(self._unserved)
        unwritable = [
            reason
            for url in self._unserved
            if (reason := self._failure_reasons.get(url, "")).startswith(("write failed", "cannot store"))
        ]
        unfinished = bool(stop_reason or limited or unserved)
        if unfinished:
            requeue_refused()
            if not keep_old_state:
                self._save_state(start_url, chain(*queues), files_downloaded, failed_urls, retry)
        elif files_downloaded:
            self._save_complete(files_downloaded, failed_urls)
        elif not keep_old_state and not self.config.downloaded_files:
            state_path.unlink(missing_ok=True)

        if files_downloaded == 0 and not stop_reason:
            # The start page failed, so nothing else was found. Say so rather
            # than report an empty archive as complete.
            if self.config.downloaded_files:
                raise RuntimeError(
                    f"The start page of {self.config.base_url} was saved raw but could not be processed, "
                    "so no links were followed"
                )
            url = self.config.base_url or start_url
            raise RuntimeError(f"Nothing was saved from {url}: {self._start_problem(url, refused_start)}")

        if stop_reason:
            title, advice = "Stopped early", f"Run {self._same_command()} later to continue"
        elif limited:
            title = f"Stopped at the file limit ({self.config.max_files})"
            again = self._same_command()
            if "MAX_FILES" in self.config.from_environment:
                advice = f"To continue, raise or remove MAX_FILES in the environment or .env, and run {again}"
            else:
                advice = "To continue, run the same command with a higher --max-files, or without it"
                advice += again.replace("the same command again", "").replace("the same command", ", and")
        elif unserved:
            title, advice = (
                f"Not complete yet: {_count(unserved, 'file')} left",
                f"Run {self._same_command()} to get THEM",
            )
        else:
            finished = self._finished_title(len(failed_urls))
            title, advice = f"F{finished[1:]}" if finished else self._complete_title(), ""
        notes = waiting_notes(advice)
        if not stop_reason:
            notes += [f"  {note}: {len(files)}" for note, files in denied.items()]
        if no_index and not stop_reason:
            notes.append(f"  Not found yet, because the index of the Wayback Machine did not answer: {len(no_index)}")
        if unwritable:
            notes.append(f"  Not written: {len(unwritable)}, {unwritable[0]}. Repair the folder first")
        self._print_summary(title, files_downloaded, failed_urls, notes, before, error=bool(stop_reason or lost_start))
        if stop_reason:
            raise RuntimeError(stop_reason)
        if lost_start:
            reason = self._failure_reasons.get(start_url, "the run ended before it was asked for")
            raise RuntimeError(
                f"The copy has no start page. {start_url} was not saved: {reason}. "
                f"The other files stay. Run {self._same_command()} to ask for it again, or choose a new folder with -o"
            )
        failed = {url: self._failure_reasons.get(url, "") for url in failed_urls}
        queued = sum(map(len, queues))
        return DownloadResult(files_downloaded, failed, queued, self._start_date(), self._saved_start_page())
