"""Stylesheets: rewriting url() and @import, and taking out broken fonts."""

import html
import os
import posixpath
import re
from urllib.parse import quote, unquote

from wayback_archive.address import urlparse
from wayback_archive.blocklist import Blocklist
from wayback_archive.fetch import Fetcher
from wayback_archive.urls import _host_matches


class StylesheetRewriter(Blocklist, Fetcher):
    """Rewrites CSS. It builds on Fetcher because it probes the fonts a stylesheet names."""

    # The probed fonts kept for the crawl, all together.
    MAX_KEPT_FONT_BYTES = 64 * 1024 * 1024

    def _will_fetch(self, url: str, kind: str | None = None) -> bool:
        """Use the same scope rules when writing a link and queuing its target."""
        if not self.config.external_assets:
            parsed = urlparse(url)
            host = self._site_host(self._strip_default_port(parsed.netloc, parsed.scheme))
            if host and host != self._site_host(self.config.domain or ""):
                return False
        if self.config.excluded(url):
            return False
        if self.config.single_page and kind == "navigation":
            return False
        if self._page_in_scope(url):
            return True
        if (kind or "").startswith("frame"):
            return True
        if kind in ("stylesheet", "script", "image", "media"):
            # Only extensionless references need a hint. An explicit HTML
            # suffix still names a page, including in an object or embed.
            return self._file_extension(urlparse(url).path) not in (".htm", ".html")
        return not self._is_html_url(url) or self._is_third_party(url) or self._is_google_fonts_css(url)

    def _is_fetched_from_css(self, url: str) -> bool:
        """True for a URL in a stylesheet that the crawl downloads."""
        return self._will_fetch(url, "media") and (
            self._is_internal_url(url) or _host_matches(url, self.GOOGLE_FONT_HOSTS) or self._is_external_asset(url)
        )

    # Stands for a reference until the file is written. Letters and digits only, so
    # that no minifier changes it, and random, so that no page can hold one.
    _MARK = "wba" + os.urandom(8).hex()
    _MARKED = re.compile(_MARK + r"([ac])(\d+)z")

    def _mark(self, url: str, written: str, link: str, in_css: bool = False) -> str:
        """A mark for text that becomes link once the file of url is saved, and is written until then."""
        assert self._marks is not None
        self._marks.append((url, written, link))
        return f"{self._MARK}{'c' if in_css else 'a'}{len(self._marks) - 1}z"

    def _cdn_link(self, url: str, link: str, fragment: str = "", *, in_css: bool = False) -> str:
        """CDN files can also be missing or beyond the limit. Link only saved ones."""
        if self._marks is not None and _host_matches(url, self.GOOGLE_FONT_HOSTS + self.SQUARESPACE_CDN_HOSTS):
            written = url + fragment
            return self._mark(url, self._css_token(written) if in_css else written, link, in_css)
        return link

    def _external_reference(
        self, url: str, kind: str, from_url: str, written: str, fragment: str = "", in_css: bool = False
    ) -> str | None:
        """What to write for a file of another host that goes into the copy, None for any other URL.

        Nobody knows yet whether the archive has the file, or whether the run
        gets to it. So the reference keeps its address, and _link_external_files
        changes it when the file is there.

        Args:
            url: The normalized URL.
            kind: "stylesheet", "image" or "asset".
            from_url: The page or stylesheet that holds the reference.
            written: The address to keep.
            fragment: Its "#...", for the link.
            in_css: The reference is in a stylesheet or a <style> block.
        """
        if not self._is_external_asset(url):
            return None
        self._note_reference_kind(url, "stylesheet" if kind == "stylesheet" else "image")
        link = super()._get_relative_link_path(url, kind, from_url) + fragment
        if in_css:
            written, link = self._css_token(written), self._css_token(link)
        return self._mark(url, written, link, in_css)

    def _get_relative_link_path(self, url: str, kind: str, from_url: str, in_css: bool = False) -> str:
        """As in OutputPaths, but a mark while the name can still change: an address
        without a file type, seen as a picture only, is named by what it answers."""
        link = super()._get_relative_link_path(url, kind, from_url)
        if (
            self._marks is None
            or _host_matches(url, self.GOOGLE_FONT_HOSTS + self.SQUARESPACE_CDN_HOSTS)  # _cdn_link marks these
            or self._file_extension(urlparse(url).path)
            or self._get_local_path(url).suffix != self.DEFAULT_EXTENSION
            or self._referenced_kind(url) not in (None, "image")
        ):
            return link
        return self._mark(url, link, link, in_css)

    def _is_saved(self, url: str) -> bool:
        """True when this crawl has written the file of url. isfile, not Path.is_file,
        which raises for a name that is too long."""
        file = self._tracking_key(url)
        return file in self.config.visited_urls and os.path.isfile(file)

    def _settle_marks(self, text: str) -> tuple[str, list[tuple[int, int, str, str, str]]]:
        """The text with the addresses in place of the marks, or the links to files that are
        saved already, and where each address is: [position, length, URL, link, address as
        written], counted in bytes of the saved file."""
        parts: list[str] = []
        places = []
        saved: dict[str, bool] = {}
        end = size = 0
        for mark in self._MARKED.finditer(text):
            url, written, link = (self._marks or [])[int(mark[2])]
            if mark[1] == "a":
                # The minifier can remove quotes around a mark. Escape all HTML spaces.
                written, link = (
                    re.sub(r"[ \t\r\n\f]", lambda m: f"&#{ord(m[0])};", html.escape(value)) for value in (written, link)
                )
            if url not in saved:
                saved[url] = self._is_saved(url)
            if saved[url]:
                written = link
            before, end = text[end : mark.start()], mark.end()
            quote = '"' if not written and before.endswith("=") else ""  # else the next attribute is the value
            before += quote
            size += len(before.encode("utf-8", "replace"))
            length = len(written.encode("utf-8", "replace"))
            if not saved[url]:
                places.append((size, length, url, link, written))
            parts += [before, written, quote]
            size += length + len(quote)
        return "".join([*parts, text[end:]]), places

    def _localize_css(self, css: str, base_url: str, from_url: str) -> tuple[str, list[str]]:
        """A stylesheet or <style> block made ready to save, and the URLs it names.

        The old font formats go first: nobody needs to ask for a font that is
        then taken out. The probe needs the original URLs, so it comes before
        the rewrite. The arguments are those of _rewrite_css_urls."""
        css = self._remove_legacy_font_formats_from_css(css)
        urls = self._extract_css_urls(css, base_url)
        css = self._check_and_remove_corrupted_fonts_in_css(css, base_url)
        css = self._rewrite_css_urls(css, base_url, from_url)
        return self._remove_corrupted_fonts_from_css(css, from_url), urls

    def _kept_probe_bytes(self) -> int:
        """The memory that the answers of the font probes take until the crawl uses them."""
        answers = (getattr(answer, "content", None) or b"" for answer in self._probed_answers.values())
        return sum(map(len, self._font_bodies.values())) + sum(map(len, answers))

    def _check_and_remove_corrupted_fonts_in_css(self, css: str, base_url: str) -> str:
        """Proactively check font URLs in CSS and detect corrupted ones.

        This checks font files referenced in CSS to see if they're HTML error pages,
        even before they're queued for download. A good one is kept for
        download_file, so it is asked for once.
        """
        if self._probe_refusal or "@font-face" not in css.lower():
            return css
        # Probe the absolute URLs the stylesheet names, before the rewrite
        # turns them into local paths that no longer say which host they are
        # on. Only the @font-face rules: an .svg elsewhere is an image.
        font_extensions = (".woff", ".woff2", ".ttf", ".eot", ".otf", ".svg")
        tried = 0
        if self.config.max_files:
            # A probed font counts as tried before the crawl gets to it.
            ahead = self._probed_fonts - self.config.visited_urls
            # So do the images that come before the fonts: a short trial should show them.
            tried = len(self.config.visited_urls) + len(ahead) + self._queued_assets
        rules = "\n".join(self._FONT_FACE_BLOCK.findall(self._strip_css_comments(css)))
        for font_url in self._extract_css_urls(rules, base_url):
            if not urlparse(font_url).path.lower().endswith(font_extensions) or not (
                self._is_internal_url(font_url) or _host_matches(font_url, self.GOOGLE_FONT_HOSTS)
            ):
                continue

            if not self._will_fetch(font_url, "media"):
                continue
            # Skip if already known corrupted or already probed this run
            key = self._tracking_key(font_url)
            if font_url in self.corrupted_fonts or key in self._probed_fonts:
                continue
            if key in self.config.visited_urls or key in self._font_bodies:
                continue  # fetched already, perhaps by the run this one resumes
            # A run that has tried its MAX_FILES asks for nothing more.
            if self.config.max_files and tried >= self.config.max_files:
                break
            # What is kept waits for the crawl, which asks for the other fonts itself.
            if self._kept_probe_bytes() >= self.MAX_KEPT_FONT_BYTES:
                break
            tried += 1
            self._probed_fonts.add(key)

            # Try to download and check if corrupted (with quick timeout).
            # _wayback_get applies the guards every Wayback fetch has; an
            # answer it rejects, like a bad capture, says nothing about the font.
            wayback_url = self._convert_to_wayback_url_with_timestamp(font_url)
            try:
                response = self._wayback_get(wayback_url, timeout=5)
                self._probe_refusal = self._refusal(response)
                if response.status_code == 200 and response.content and not self._bad_capture_reason(response):
                    font: bytes | None = response.content
                    if self._is_corrupted_font(response.content, font_url):
                        # Kept when broken too: download_file rejects it unasked.
                        font = self._fetch_from_live_cdn(font_url) or response.content
                        if font is response.content:
                            self.corrupted_fonts.add(font_url)
                            name = os.path.basename(font_url)
                            self._warn(f"Detected corrupted font in CSS: {name}")
                    elif getattr(response, "_incomplete_gzip", False) is True:
                        font = None  # download_file saves it and lists it as incomplete
                    if font and self._kept_probe_bytes() + len(font) <= self.MAX_KEPT_FONT_BYTES:
                        self._font_bodies[key] = font
                        if font is response.content:
                            self._font_sources[key] = response.url
                elif (
                    not self._probe_refusal
                    and self._kept_probe_bytes() + len(response.content or b"") <= self.MAX_KEPT_FONT_BYTES
                ):
                    self._probed_answers[wayback_url] = response
            except Exception as e:
                # If we can't check, skip - it will be checked when actually downloaded
                # Don't print errors here to avoid spam
                self._probe_refusal = self._refusal(e)
                if self._probe_refusal and "cut off" in (self._last_problem or ""):
                    self._probe_refusal = "cut"  # the name that download() has for it
                if not self._probe_refusal:
                    self._probed_answers[wayback_url] = e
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

    def _local_font_files(self) -> tuple[set[str], list[str]]:
        """The stored files of the corrupted fonts, and the URLs of those whose file cannot be named."""
        files, unnamed = set(), []
        for font_url in self.corrupted_fonts:
            try:
                files.add(posixpath.normpath(self._output_relative_url(self._get_local_path(font_url, "asset"))))
            except Exception:
                unnamed.append(font_url)
        return files, unnamed

    def _local_reference(self, reference: str) -> str | None:
        """A page-relative reference without its query; None for any other, which _font_ref_names judges."""
        ref = unquote(re.split(r"[?#]", reference.strip(), maxsplit=1)[0])
        if not ref or ref.startswith(("/", "//")) or self._HAS_SCHEME.match(ref):
            return None
        return ref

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

        local_files: tuple[set[str], list[str]] | None = None

        def is_corrupted(reference: str) -> bool:
            nonlocal local_files
            local = self._local_reference(reference) if from_dir is not None else None
            if from_dir is None or local is None:
                return any(self._font_ref_names(reference, font) for font in self.corrupted_fonts)
            if local_files is None:
                local_files = self._local_font_files()
            files, unnamed = local_files
            return posixpath.normpath(posixpath.join(from_dir, local)) in files or any(
                self._font_ref_names(reference, font) for font in unnamed
            )

        def drop_entry(match):
            return "" if is_corrupted(match.group(3)) else match.group(0)

        def clean_block(match):
            # Without its comments: one between two entries hides the comma that
            # goes with the entry.
            block = self._strip_css_comments(match.group(0))
            cleaned = self._FONT_SRC_ENTRY.sub(drop_entry, block)
            return self._clean_font_rule(match[0], cleaned) if cleaned != block else match.group(0)

        return self._FONT_FACE_BLOCK.sub(clean_block, css)

    def _clean_font_rule(self, original: str, block: str) -> str:
        # Never form an HTML end tag by joining the text around a removed source.
        cleaned = self._tidy_font_src(block)
        return original if "</style" in cleaned.lower() else cleaned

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
            block = self._strip_css_comments(match.group(0))
            entries = [m.group(3) for m in self._FONT_SRC_ENTRY.finditer(block)]
            if not any(is_legacy(e) for e in entries) or all(is_legacy(e) for e in entries):
                return match.group(0)
            block = self._FONT_SRC_ENTRY.sub(lambda m: "" if is_legacy(m.group(3)) else m.group(0), block)
            return self._clean_font_rule(match[0], block)

        return self._FONT_FACE_BLOCK.sub(clean_block, css)

    @staticmethod
    def _strip_css_comments(css: str) -> str:
        """The CSS without its comments: a commented-out rule loads nothing.

        CSS comments do not nest. Only the text up to the last "*/" is
        searched: past it, every "/*" would be followed to the end of the
        file in vain."""
        closed = css.rfind("*/") + 2 if "*/" in css else 0
        return re.sub(r"/\*.*?\*/", "", css[:closed], flags=re.DOTALL) + css[closed:]

    @staticmethod
    def _css_token(url: str) -> str:
        """A URL to write in url() or @import: a space, quote or bracket would end it early."""
        return re.sub(r"[\s\"'()\\<>]", lambda m: quote(m.group()), url)

    # A bracket, a string or the start of an image-set(). A string ends on its line.
    _IMAGE_SET_TOKEN = re.compile(r"""/\*(?s:.*?)(?:\*/|\Z)|image-set\(|[()]|"[^"\\\n]*"|'[^'\\\n]*'""", re.IGNORECASE)

    def _image_set_urls(self, css: str) -> str:
        """Write image-set("a.png" 1x) as image-set(url("a.png") 1x), which means the same."""
        if "image-set(" not in css.lower():
            return css
        inside: list[bool] = []  # for each open bracket: is it an image-set()?

        def wrap(match: re.Match[str]) -> str:
            token = match.group()
            if token.startswith("/*"):
                return token
            if token == ")":
                if inside:
                    inside.pop()
            elif token[-1] == "(":
                inside.append(len(token) > 1)
            elif inside and inside[-1] and len(token) > 2:
                return f"url({token})"
            return token

        return self._IMAGE_SET_TOKEN.sub(wrap, css)

    # The strings of a stylesheet. Comments, url() and @import come first, so that what
    # they hold is taken with them. Every branch ends somewhere, which keeps it linear.
    _CSS_STRING = re.compile(
        r"""/\*(?s:.*?)(?:\*/|\Z)|url\(\s*(?:"[^"\n]*"?|'[^'\n]*'?|[^)]*)|@import\s*(?:"[^"\n]*"?|'[^'\n]*'?)?"""
        r"""|(?P<string>"[^"\\\n]*(?:\\(?s:.)[^"\\\n]*)*"?|'[^'\\\n]*(?:\\(?s:.)[^'\\\n]*)*'?)""",
        re.IGNORECASE,
    )

    def _hide_css_strings(self, css: str) -> tuple[str, list[str]]:
        """The CSS with a number for each string that only looks like a
        reference: content:"url(x.png)" shows that text and loads nothing."""
        hidden: list[str] = []

        def hide(match: re.Match[str]) -> str:
            text = match.group("string")
            if not text or not re.search(r"url\s*\(|@import", text, re.IGNORECASE):
                return match.group()
            hidden.append(text)
            return f"\0{len(hidden) - 1}\0"

        return self._CSS_STRING.sub(hide, css.replace("\0", "\ufffd")), hidden

    @staticmethod
    def _show_css_strings(css: str, hidden: list[str]) -> str:
        """The CSS with the strings _hide_css_strings took out."""
        if not hidden:
            return css
        return re.sub("\0([0-9]{1,9})\0", lambda m: hidden[int(m[1])] if int(m[1]) < len(hidden) else m[0], css)

    # Quoted addresses end at their own quote. The unquoted form also
    # accepts a balanced pair in file names such as File_(2).png.
    _QUOTED = r""""[^"\\\n]*(?:\\.[^"\\\n]*)*"|'[^'\\\n]*(?:\\.[^'\\\n]*)*'"""
    _URL = re.compile(
        r"url\s*\(\s*(?:(" + _QUOTED + r""")\s*|((?=\S)[^"'()\\]*(?:(?:\\.|\([^"'()\\]*\))[^"'()\\]*)*))\)""",
        re.I,
    )
    _IMPORT = re.compile(r"@import\s*(?:(" + _QUOTED + r")|" + _URL.pattern + ")", re.I)
    _CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\n\f\r])?|(.))")

    @classmethod
    def _css_value(cls, match: re.Match[str]) -> str:
        """Decode CSS escapes before URL parsing treats backslashes as slashes."""

        def unescape(m: re.Match[str]) -> str:
            if not m[1]:
                return m[2]
            code = int(m[1], 16)
            return chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"

        value = next(part for part in match.groups() if part is not None)
        if value.startswith(('"', "'")):
            value = value[1:-1]
        return cls._CSS_ESCAPE.sub(unescape, value.strip())

    def _css_target(self, reference: str, base_url: str) -> str:
        """The URL a reference in a stylesheet names, for the queue and for the link alike."""
        reference = self._extract_original_url_from_path(reference) or reference
        # The root-relative paths of a Google Fonts stylesheet are on the font
        # host, not on its own.
        if (
            reference.startswith("/")
            and not reference.startswith("//")
            and _host_matches(base_url, self.GOOGLE_FONTS_CSS_HOSTS)
        ):
            reference = f"https://fonts.gstatic.com{reference}"
        return self._normalize_url(reference, base_url)

    def _extract_css_urls(self, css: str, base_url: str) -> list[str]:
        """Extract URLs from CSS content."""
        urls: dict[str, None] = {}  # in order, each once
        css, _ = self._hide_css_strings(self._image_set_urls(self._strip_css_comments(css)))

        for match in self._IMPORT.finditer(css):
            target = self._css_target(self._css_value(match), base_url)
            # Now, not when the link is written: the crawl would take a
            # stylesheet with no extension for a page.
            if self._is_internal_url(target) or self._is_external_asset(target):
                self._note_reference_kind(target, "stylesheet")
            urls[target] = None

        for match in self._URL.finditer(css):
            css_url = self._css_value(match)
            # Skip data URIs and special protocols. %23 is the "#" of an id
            # inside a data: URI.
            if css_url and not css_url.startswith(("data:", "javascript:", "vbscript:", "#", "%23")):
                urls[self._css_target(css_url, base_url)] = None

        # CSS resources without a suffix would otherwise look like links to
        # another page, including when the queue is restored from disk.
        if self.config.single_page or self.config.stay_in_path:
            for url in urls:
                if self._is_fetched_from_css(url) and not self._file_extension(urlparse(url).path):
                    self._note_reference_kind(url, "image")
        return list(urls)

    def _rewrite_css_urls(self, css: str, base_url: str, from_url: str) -> str:
        """Rewrite URLs in CSS to relative paths.

        Args:
            css: A stylesheet, a <style> block or a style attribute.
            base_url: What its relative references resolve against.
            from_url: The stylesheet or page it is stored in, which the links
                start from. A page with <base href> has another base_url.
        """

        def kind_of(match) -> str:
            """@import names a stylesheet; a bare url() names an asset, and
            the two want different extensions when the URL carries none."""
            before = match.start()
            while before and match.string[before - 1].isspace():
                before -= 1
            return "stylesheet" if match.string.endswith("@import", 0, before) else "asset"

        def other_host(match, reference: str, normalized: str, form: str = "url({})") -> str | None:
            """The reference to a file of another host, with its whole address: a
            stylesheet of that host names its files by their path alone. None: as it was."""
            if self._marks is None or not self._other_host(normalized):
                return None
            fragment = urlparse(reference).fragment
            fragment = "#" + fragment if fragment else ""
            whole = self._HAS_SCHEME.match(reference) is not None
            written = reference if whole else normalized + fragment
            kind = "stylesheet" if "@import" in form else kind_of(match)
            mark = self._external_reference(normalized, kind, from_url, written, fragment, in_css=True)
            if whole and not mark:
                return None
            return form.format(mark or self._css_token(written))

        def follow_stored_name(match, reference):
            """A relative url() can stay when its file keeps its name."""
            normalized = self._normalize_url(reference, base_url)
            if not (self._is_internal_url(normalized) or self._is_squarespace_cdn(normalized)):
                return other_host(match, reference, normalized) or match.group(0)
            if not self._will_fetch(normalized, "media"):
                fragment = "#" + urlparse(reference).fragment if "#" in reference else ""
                return f"url({self._css_token(normalized + fragment)})"
            stored = self._get_relative_link_path(normalized, kind_of(match), from_url, in_css=True)
            parsed = urlparse(reference)
            if unquote(urlparse(stored).path) == posixpath.normpath(unquote(parsed.path)):
                return match.group(0)
            fragment = "#" + parsed.fragment if parsed.fragment else ""
            link = self._cdn_link(normalized, self._css_token(stored + fragment), fragment, in_css=True)
            return f"url({link})"

        def replace_css_url(match):
            """Rewrite a single CSS url() match to a relative local path."""
            value = self._css_value(match)
            if not value or value.startswith(("#", "%23")):
                return match.group()
            if not value.lower().startswith(("http://", "https://", "/")):
                if (
                    self._HAS_SCHEME.match(value)
                    or not self.config.make_internal_links_relative
                    or re.search(r"[{}<>]", value)
                ):
                    return match.group()
                return follow_stored_name(match, value)
            original = self._extract_original_url_from_path(value)
            normalized = self._css_target(value, base_url)
            # Normalizing drops the fragment (sprite.svg#icon, filter.svg#f);
            # the reference keeps it.
            fragment = urlparse(original or value).fragment
            fragment = "#" + fragment if fragment else ""

            # Handle fonts.gstatic.com URLs - these need to be converted to local paths
            # to avoid CORS issues when loading from localhost
            is_google_font = _host_matches(normalized, self.GOOGLE_FONT_HOSTS)
            is_squarespace_cdn = self._is_squarespace_cdn(normalized)
            if self._is_internal_url(normalized) or is_google_font or is_squarespace_cdn:
                if self.config.make_internal_links_relative and self._will_fetch(normalized, "media"):
                    # _get_local_path knows where Google Fonts files are
                    # stored (css-<hash>.css for a stylesheet), so the link
                    # goes through it like any other.
                    stored = self._get_relative_link_path(normalized, kind_of(match), from_url, in_css=True)
                    link = self._cdn_link(normalized, self._css_token(stored + fragment), fragment, in_css=True)
                    return f"url({link})"
                return f"url({self._css_token(normalized + fragment)})"

            # Another site's file: its own address, not the Wayback one
            return other_host(match, original or value, normalized) or (
                f"url({self._css_token(original)})" if original else match.group(0)
            )

        def replace_bare_import(match):
            """Rewrite @import "path" - the form with no url() wrapper."""
            if not match[1]:
                return match.group()  # @import url(...) is handled with the other url() references.
            url_part = self._css_value(match)
            if url_part.startswith(("data:", "javascript:", "#")):
                return match.group(0)

            original = self._extract_original_url_from_path(url_part)
            normalized = self._css_target(url_part, base_url)
            if not (
                self._is_internal_url(normalized)
                or self._is_squarespace_cdn(normalized)
                or self._is_google_fonts_css(normalized)
            ):
                return other_host(match, original or url_part, normalized, '@import "{}"') or (
                    f'@import "{self._css_token(original)}"' if original else match.group(0)
                )

            if self.config.make_internal_links_relative and self._will_fetch(normalized, "stylesheet"):
                stored = self._get_relative_link_path(normalized, "stylesheet", from_url)
                normalized = self._cdn_link(normalized, self._css_token(stored), in_css=True)
            return f'@import "{self._css_token(normalized)}"'

        css, strings = self._hide_css_strings(self._image_set_urls(css))

        css = self._IMPORT.sub(replace_bare_import, css)
        css = self._URL.sub(replace_css_url, css)
        return self._show_css_strings(css, strings)
