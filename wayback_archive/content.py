"""One file's content: decoding, minifying, image recompression, URLs in scripts."""

import codecs
import posixpath
import re

from bs4.dammit import EncodingDetector

from wayback_archive.address import urlparse
from wayback_archive.urls import UrlRules


class FileContent(UrlRules):
    """Work on bytes or text already downloaded."""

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

    # Where Wayback's own lines at the start of <head> end and the page's begin.
    _END_OF_WAYBACK_HEAD = b"<!-- End Wayback Rewrite JS Include -->"
    # What browsers read these labels as. Python's own codecs refuse a whole
    # page for one character outside the older, smaller set.
    _BROWSER_CHARSETS = {
        **dict.fromkeys(("gb2312", "gbk", "x-gbk", "csgb2312", "gb-2312", "gb-2312-80"), "gb18030"),
        **dict.fromkeys(("big5", "cn-big5", "x-x-big5"), "big5hkscs"),
        **dict.fromkeys(("shift-jis", "x-sjis"), "cp932"),
        **dict.fromkeys(("euc-jp", "x-euc-jp", "cseucpkdfmtjapanese"), "euc_jis_2004"),
        **dict.fromkeys(("euc-kr", "cseuckr", "csksc56011987", "iso-ir-149", "ksc-5601"), "cp949"),
        **dict.fromkeys(("ks-c-5601-1987", "ks-c-5601-1989", "windows-949"), "cp949"),
        **dict.fromkeys(("windows-874", "dos-874", "tis-620", "iso8859-11", "iso885911"), "cp874"),
        **dict.fromkeys(("iso8859-9", "iso88599"), "cp1254"),
        **dict.fromkeys(("iso-8859-8-i", "iso-8859-8-e", "csiso88598i", "logical", "visual"), "iso8859-8"),
        **dict.fromkeys(("koi", "koi8"), "koi8-r"),
        "koi8-ru": "koi8-u",
        **dict.fromkeys(("mac", "x-mac-roman", "csmacintosh"), "mac-roman"),
        **dict.fromkeys(("x-mac-cyrillic", "x-mac-ukrainian"), "mac-cyrillic"),
        **{f"x-cp{number}": f"cp{number}" for number in range(1250, 1259)},
    }

    @classmethod
    def _browser_charset(cls, label: str) -> str:
        return cls._BROWSER_CHARSETS.get(label.strip().lower().replace("_", "-"), label)

    def _browser_codec(self, label: str) -> str | None:
        """The Python codec for a charset label, as browsers read it; None for one they do not know."""
        try:
            name = codecs.lookup(self._browser_charset(label)).name
        except (LookupError, ValueError):
            return None
        # No browser knows these, and punycode takes quadratic time.
        if name in ("punycode", "idna"):
            return None
        # As browsers do: latin-1 and ascii labels mean windows-1252.
        if name in ("latin-1", "iso8859-1", "ascii"):
            return "cp1252"
        return self._browser_charset(name)

    @staticmethod
    def _decode_iso2022_jp(data: bytes) -> str:
        """ISO-2022-JP as browsers read it: with the signs and the narrow kana that
        Python's codec refuses. Written as EUC-JP, whose wider codec has them."""
        ascii_text, *switched = re.split(rb"\x1b(\$[@B]|\([BJI])", data)
        parts = [ascii_text]
        for mode, text in zip(switched[::2], switched[1::2], strict=True):
            if mode.startswith(b"$"):
                text = bytes(byte | 0x80 if 0x20 < byte < 0x7F else byte for byte in text)
            elif mode == b"(I":
                text = re.sub(rb"[!-_]", lambda kana: bytes((0x8E, kana.group()[0] | 0x80)), text)
            parts.append(text)
        return b"".join(parts).decode("euc_jis_2004", errors="replace")

    def _decode_text(
        self,
        content: bytes,
        charset: str | None = None,
        is_html: bool = False,
        hint: str | None = None,
        guess: str | None = None,
    ) -> str:
        """
        Decode a page, stylesheet or script without dropping characters.

        Tries, in order: a byte order mark, UTF-8, the charset the HTTP
        response named, the document's own declaration (<meta charset>,
        @charset), the hint, then windows-1252 (its five undefined bytes read
        as Latin-1). ISO-2022-JP goes before UTF-8, which would accept its
        bytes. Text with bytes that no charset accepts is read in the first
        one named, and loses only those. Valid UTF-8 is practically never Latin-1 text, and old
        servers labelled every response ISO-8859-1. Old European sites are
        mostly ISO-8859-1 and used to lose every accented letter. UTF-8 with a stray byte (a pasted
        windows-1252 quote) stays UTF-8 and loses only that byte.

        Args:
            content: The raw bytes.
            charset: The charset from the response's Content-Type, if any.
            is_html: Look for a <meta> declaration rather than @charset.
            hint: The charset the page that loads this file gives it.
            guess: What the archive took it for; used when nothing names a charset.
        """
        data, bom_encoding = EncodingDetector.strip_byte_order_mark(content)
        self._page_charset = "utf-8"  # a stylesheet or script has none: its links are UTF-8
        if is_html:
            # As far as bs4 looks: further down it can be an example or a script.
            window = max(2048, len(data) // 20)
            own = data.find(self._END_OF_WAYBACK_HEAD) + 1
            match = (own and self._DECLARED_CHARSET.search(data, own, own + window)) or self._DECLARED_CHARSET.search(
                data, 0, window
            )
            declared = (match.group(1) or match.group(2)).decode("ascii", "replace") if match else None
        else:
            match = re.match(rb"\s*@charset\s+[\"']([\w.:-]+)[\"']", data, re.IGNORECASE)
            declared = match.group(1).decode("ascii") if match else None

        # A UTF label without a byte order mark means UTF-8, which is tried anyway.
        named = [codec for label in (charset, declared, hint) if label and (codec := self._browser_codec(label))]
        named = [codec for codec in named if not codec.startswith("utf")]
        japanese_mail = [codec for codec in named if codec.startswith("iso2022_jp")]
        for name in (bom_encoding, *japanese_mail, "utf-8", *named):
            if not name:
                continue
            try:
                text = data.decode(name)
            except (UnicodeError, LookupError):  # LookupError: "hex" and others are no text encoding
                if name not in japanese_mail or b"\x1b$" not in data:
                    continue
                text = self._decode_iso2022_jp(data)
            if is_html:
                self._page_charset = name
            return text
        # At least as many valid multi-byte sequences as bad bytes: UTF-8
        # with a few stray bytes. Latin-1 text almost never forms one.
        text = data.decode("utf-8", errors="replace")
        bad = text.count("\ufffd")
        if sum(1 for c in text if c > "\x7f") - bad >= bad:
            return text
        for name in named:
            if name == "cp1252":
                break
            try:
                text = data.decode(name, errors="replace")
            except (UnicodeError, LookupError):
                continue
            if is_html:
                self._page_charset = name
            return text
        guessed = self._browser_codec(guess) if guess and not named else None
        if guessed and guessed != "cp1252" and not guessed.startswith("utf"):
            try:
                text = data.decode(guessed)
            except (UnicodeError, LookupError):
                pass
            else:
                if is_html:
                    self._page_charset = guessed
                return text
        # windows-1252 as browsers read it: the five bytes cp1252 leaves
        # undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D) keep their Latin-1 code
        # point instead of failing.
        if is_html:
            self._page_charset = "cp1252"
        return data.decode("latin-1").translate(self._CP1252_OVER_LATIN1)

    # Around a replayed script: a block with its own window, document and so on.
    _WRAPPER_START = re.compile(
        r"\Avar _____WB\$wombat\$assign\$function_____\s?=[^\n]*\{\n"
        r"(?:let \w+ = _____WB\$wombat\$assign\$function_____\(\"\w+\"\);\n)+"
    )
    # At the end of every replayed file.
    _ARCHIVE_NOTICE = re.compile(
        r"/\*\n {5}FILE ARCHIVED ON [^*]*\*/\s*(?:/\*\nplayback timings[^*]*\*/\s*)?\Z",
    )

    def _strip_wayback_svg_head(self, content: bytes) -> bytes:
        """An SVG drawing without the scripts replay can put between its XML
        declaration and <svg>, which make it no valid XML: browsers show nothing."""
        head, end, drawing = content.partition(self._END_OF_WAYBACK_HEAD)
        added = head.find(b"<script")
        if not end or added < 0 or b"<svg" in head:
            return content
        return head[:added] + drawing.lstrip()

    def _strip_wayback_wrapper(self, text: str) -> str:
        """A script or stylesheet without what replay put around it.

        The wrapper's block hides a top-level let, const or class of one
        script from the next one."""
        notice = text.rfind("/*\n     FILE ARCHIVED ON ")
        if notice < 0 or not self._ARCHIVE_NOTICE.match(text, notice):
            return text
        text = text[:notice].removesuffix("\n")
        start = self._WRAPPER_START.match(text)
        if start and text.endswith("\n}\n"):
            own = text[start.end() : -3]
            # Not when the script itself was rewritten to use the wrapper.
            if "_____WB$" not in own and "__WB_pmw" not in own:
                return own
        return text

    @staticmethod
    def _head_of(content: bytes, size: int) -> bytes:
        """The first bytes without a byte order mark, UTF-16 made readable."""
        head = content[:size]
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return head.decode("utf-16", "ignore").encode("utf-8", "ignore")
        return head.removeprefix(codecs.BOM_UTF8)

    def _opens_as(self, content: bytes, element: bytes) -> bool:
        """True when the document element is this one: only the XML declaration
        and comments may come before it, so an SVG or a feed that holds HTML
        further down is no HTML."""
        head = self._head_of(content, 65536)
        pos = 0
        while opener := re.compile(rb"\s*(<!--|<\?)").match(head, pos):
            closer = b"-->" if opener.group(1) == b"<!--" else b"?>"
            end = head.find(closer, opener.end())
            if end < 0:
                return False
            pos = end + len(closer)
        return re.compile(rb"\s*<(?:!doctype\s+)?" + element + rb"\b", re.IGNORECASE).match(head, pos) is not None

    def _picture_type(self, content: bytes) -> str | None:
        """The type of a picture by its bytes, None for anything else."""
        for start, picture in (
            (rb"\x89PNG\r\n\x1a\n", "png"),
            (rb"\xff\xd8\xff", "jpeg"),
            (rb"GIF8[79]a", "gif"),
            (rb"RIFF....WEBP", "webp"),
            (rb"....ftypavi[fs]", "avif"),
            (rb"BM.{4}\x00{4}", "bmp"),
            (rb"\x00\x00\x01\x00[^\x00]\x00", "x-icon"),
        ):
            if re.match(start, content, re.DOTALL):
                return f"image/{picture}"
        return "image/svg+xml" if self._opens_as(self._strip_wayback_svg_head(content), b"svg") else None

    # Old pages often start with text or a lone <p>, and leave <html> out.
    _PAGE_TAG = re.compile(
        rb"<(?:html|head|body|title|meta|frameset|center|font|table|div|span|p|br|hr|h[1-6]|a|b|i|img|ul|ol|pre)\b",
        re.I,
    )

    @staticmethod
    def _can_be_page(content_type: str) -> bool:
        """False when the server named another kind of file: a feed, a script, plain text."""
        return (
            not content_type.startswith(("text/", "application/", "image/", "audio/", "video/", "font/"))
            or re.search(r"html|php|octet-stream|unknown", content_type) is not None
        )

    def _looks_like_markup(self, content: bytes) -> bool:
        """True when a body reads as HTML: text that opens with a tag or has a
        page's tags near its start. JSON and PDF can hold some and are none."""
        head = self._head_of(content, 1024)
        if b"\x00" in head:
            return False
        start = head.lstrip()
        if re.match(rb'%PDF-|\{\s*["}]|\[\s*["{\[\]]', start):
            return False
        return start.startswith(b"<") or self._PAGE_TAG.search(head) is not None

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
            self._complain(f"Error optimizing HTML: {e}")
            return html

    def _minify_js(self, content: str) -> str:
        """Minify JavaScript."""
        if not self.config.minify_js:
            return content
        # rjsmin takes a regular expression after "=>" for a division and
        # shortens the spaces in it. "=> //" and "=> /*" are comments.
        if re.search(r"=>\s*/(?![/*])", content):
            return content
        # It takes quadratic time for classes without an end, and no real script has so many.
        if content.count("/[") > 10_000:
            return content

        try:
            import rjsmin

            return rjsmin.jsmin(content)
        except Exception as e:
            self._complain(f"Error minifying JS: {e}")
            return content

    def _minify_css(self, content: str) -> str:
        """Minify CSS."""
        if not self.config.minify_css:
            return content

        try:
            # rcssmin keeps the spaces calc() and @supports need; cssmin
            # turned calc(1px + -2px) into calc(1px+-2px), which is invalid.
            import rcssmin

            # It also takes the spaces out of url('my photo.png'), though not
            # out of a data: URL.
            content = re.sub(
                r"""url\(\s*(?:"(?!data:)[^"\n]*"|'(?!data:)[^'\n]*')""",
                lambda m: "url(" + m.group()[4:].strip().replace(" ", "%20").replace("\t", "%09"),
                content,
                flags=re.IGNORECASE,
            )
            return rcssmin.cssmin(content)
        except Exception as e:
            self._complain(f"Error minifying CSS: {e}")
            return content

    # What replay puts before an address in a script, its slashes plain or escaped as
    # JSON may have them, and the scheme it names where the script had only "//".
    _REPLAY_PREFIX = re.compile(
        r"(?P<scheme>https?:)?(?P<slash>\\?/)(?P=slash)web\.archive\.org(?P=slash)web(?P=slash)(?P<capture>\d{14})"
        r"(?:[a-z]+_)?(?P=slash)(?P<original>https?:)(?=(?P=slash){2})"
    )

    def _restore_script_addresses(self, js: str, captures: set[str | None]) -> str:
        """A script file with the addresses it had. Replay puts the time of its
        own capture in each; another time is a link the site itself had."""

        def restore(match: re.Match[str]) -> str:
            if match["capture"] not in captures:
                return match.group()
            return match["original"] if match["scheme"] else ""  # protocol + "//host/"

        return self._REPLAY_PREFIX.sub(restore, js)

    # Strings and regular expressions come with the comments, or a // in one would
    # look like a comment. No parser: where it is not sure, the text stays. An
    # expression without an end is taken too, or its start is tried again and again.
    _JS_COMMENT = re.compile(
        r"""(?P<comment>(?<![:\w"'`\\*])//[^\n]*|(?<![\w"'`\\*])/\*(?s:.*?)(?:\*/|\Z))"""
        r"""|"[^"\\\n]*(?:\\(?s:.)[^"\\\n]*)*"?|'[^'\\\n]*(?:\\(?s:.)[^'\\\n]*)*'?|`[^`\\]*(?:\\(?s:.)[^`\\]*)*`?"""
        r"""|(?:[(,=:\[!&|?{};+~^<>-]|\breturn)[^\S\n]{0,20}"""
        r"""/(?![/*])(?:[^/\\\[\n]|\\[^\n]|\[(?:[^\]\\\n]|\\[^\n]){0,200}\]){1,500}/?"""
    )

    def _without_js_comments(self, js: str) -> str:
        """The script without its comments, to look for what it loads."""
        return self._JS_COMMENT.sub(lambda m: " " if m.group("comment") else m.group(), js)

    def _extract_js_urls(self, js: str, base_url: str) -> list[str]:
        """Extract URLs from JavaScript content."""
        urls: dict[str, None] = {}  # in order, each once

        # More specific patterns to avoid false positives (like code snippets)
        patterns = [
            # Fetch/ajax calls. Not $.post: the archive has no answer to a POST.
            r'(?:fetch|axios\.get|axios\.post|\.load|\.ajax|(?:\$|jQuery)\.get(?:JSON)?)\s*\(\s*["\']([^"\']+)["\']',
            r'\.open\s*\(\s*["\'][Gg][Ee][Tt]["\']\s*,\s*["\']([^"\']+)["\']',  # XMLHttpRequest
            r'\.src\s*=\s*["\']([^"\']+)["\']',  # src assignments
            r'\.href\s*=\s*["\']([^"\']+)["\']',  # href assignments
            r'url\s*[:=]\s*["\'](https?://[^"\']+)["\']',  # URL properties
            r'["\'](https?://[^"\']+)(?=["\'])',  # Asset URLs: those with a known extension, see below
        ]
        concatenated = re.compile(r"[\"']?\s*\+")
        asset_extension = re.compile(r"\.(?:jpg|jpeg|png|gif|svg|webp|css|js|woff|woff2|ttf|eot|otf)")

        js = self._without_js_comments(js)
        for pattern in patterns:
            for match in re.finditer(pattern, js):
                js_url = match.group(1).strip()
                if match.group().startswith(".load"):
                    js_url = js_url.partition(" ")[0]  # .load("/part.html #main")
                # "/images/" + name is half an address; "/js/a.js" + "?v=2" is a file.
                if concatenated.match(js, match.end()) and (
                    js_url.endswith("=") or not posixpath.splitext(urlparse(js_url).path)[1]
                ):
                    continue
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

    # Every quote may open a string: an apostrophe in a comment shifts the pairs.
    # A bare ".png", as WordPress has it on every page, is no name.
    _QUOTED_WORD = re.compile(r"""["']([^"'\s<>{}\\]+)(?=["'])""")
    _IMAGE_NAME = re.compile(r"[^?#]*[^/?#]\.(?:gif|jpe?g|png|webp|svg|bmp)(?:[?#]|\Z)", re.IGNORECASE)

    def _image_names_in_js(self, js: str) -> list[str]:
        """The strings in a page's own code that name an image, as rollover
        menus and slide shows do. Other strings ("/logout") may be no file."""
        return [
            match.group(1)
            for match in self._QUOTED_WORD.finditer(js)
            # base + "home.gif" is half an address.
            if self._IMAGE_NAME.match(match.group(1))
            and not js[max(0, match.start() - 9) : match.start()].rstrip().endswith("+")
        ]

    def _optimize_image(self, content: bytes, format: str = "JPEG") -> bytes:
        """A smaller file of the same image, or the original when a new one could look different."""
        if not self.config.optimize_images:
            return content

        try:
            import warnings
            from io import BytesIO

            from PIL import Image
            from PIL.PngImagePlugin import PngInfo

            with warnings.catch_warnings():
                # Its error for twice that size is caught below.
                warnings.simplefilter("ignore", Image.DecompressionBombWarning)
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

            # Pillow does not scale the transparent colour to its 8 bits per sample.
            if format.upper() == "PNG" and "transparency" in img.info and content[24] != 8 and content[25] in (0, 2):
                return content
            # Its plain formula for CMYK gives other colours than the profile.
            if img.mode == "CMYK":
                return content
            # Outside its frame a GIF is transparent; the new file fills that with a colour.
            frame = getattr(img, "tile", None)
            if format.upper() == "GIF" and frame and tuple(frame[0][1]) != (0, 0, *img.size):
                return content

            # Colour profile and EXIF (orientation among it) shape how the
            # image looks, so they go into the new file.
            keep = {k: img.info[k] for k in ("icc_profile", "exif") if img.info.get(k)}

            # Convert only for JPEG; PNG, GIF and WEBP keep their mode and so
            # their transparency. The profile of another mode does not describe
            # the RGB result, so it is not carried over.
            if format.upper() == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
                keep.pop("icc_profile", None)
            if format.upper() == "JPEG" and (img.info.get("progressive") or img.info.get("progression")):
                keep["progressive"] = True
            # sRGB and a profile each overrule gAMA.
            if format.upper() == "PNG" and "gamma" in img.info and not {"srgb", "icc_profile"} & img.info.keys():
                keep["pnginfo"] = PngInfo()
                keep["pnginfo"].add(b"gAMA", round(img.info["gamma"] * 100000).to_bytes(4, "big"))

            output = BytesIO()
            img.save(output, format=format, optimize=True, quality=85, **keep)
            optimized = output.getvalue()
            return optimized if len(optimized) < len(content) else content
        except Exception as e:
            self._complain(f"Error optimizing image: {e} The original is kept.")
            return content
