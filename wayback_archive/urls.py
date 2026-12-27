"""What a URL is: its original address, its normal form, whose host it is on."""

import os
import re
import urllib.parse
from urllib.parse import ParseResult, quote, unquote, urljoin, urlsplit

import idna

from wayback_archive.base import DownloaderBase


def urlparse(url: str) -> ParseResult:
    """urllib's, but a malformed address (http://[your-site]/) is one of no
    host and an unknown scheme instead of an exception: a page can hold any text as a link."""
    try:
        return urllib.parse.urlparse(url)
    except ValueError:
        return urllib.parse.urlparse("invalid:")


def _is_malformed(url: str) -> bool:
    return urlparse(url).scheme == "invalid"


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
    parsed = urlparse(url)
    hostname = parsed.hostname
    netloc = parsed.netloc
    if not netloc.isascii() or any(c in "\\@%" or c.isspace() or not c.isprintable() for c in netloc):
        return False
    host = (hostname or "").lower().removesuffix(".")
    return bool(host) and any(host == h or host.endswith("." + h) for h in hosts)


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


# Not tab, CR and LF: urlparse drops those, as a browser does.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _browser_spelling(url: str) -> str:
    """A reference as a browser reads it: no space around it, "/" for every
    "\\" before the query, control characters escaped."""
    url = _CONTROL.sub(lambda m: quote(m.group()), url.strip())
    path = re.split(r"[?#]", url, maxsplit=1)[0]
    return path.replace("\\", "/") + url[len(path) :]


class UrlRules(DownloaderBase):
    """Questions about a URL that need no file and no request."""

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
    # Contact link patterns
    CONTACT_PATTERNS = [
        r"^mailto:",
        r"^tel:",
        r"^sms:",
        r"^whatsapp:",
        r"^callto:",
    ]
    # What counts as a file type at the end of a URL. Anything else is part of
    # the name of a page (/release/2.0, /wiki/Dr._Who) or of a script on the
    # server (/index.php, /list.do), whose archived file is the HTML it sent:
    # it is fetched as a page and stored with .html appended, so a static server
    # sends it as HTML and /index.php can sit next to an /index.php/ directory.
    # A list of our own: mimetypes knows no .rar or .dmg, knows .php and .py,
    # and reads the tables of the machine, so names would differ between two.
    FILE_EXTENSIONS = frozenset(
        "." + extension
        for extension in (
            # pages, stylesheets, scripts, and what they load
            "html htm css js mjs cjs map json jsonp json5 jsonld webmanifest manifest wasm htc less scss sass "
            "ts tsx jsx vue coffee vbs swf fla "
            # images
            "jpg jpeg jpe jfif png apng gif webp avif heic heif svg svgz ico cur bmp tif tiff tga psd ai eps xcf "
            "wbmp xbm xpm pcx jp2 jxl raw cr2 nef dng djvu "
            # fonts
            "woff woff2 ttf otf eot ttc pfb "
            # sound and video
            "mp2 mp3 mp4 m4a m4b m4p m4r m4s m4v m3u m3u8 mpd pls ogg oga ogv opus wav wave flac aac ac3 aif aiff au "
            "snd mid midi kar mod xm s3m wma wmv asf asx avi mov qt mpg mpeg mpe flv f4v 3gp 3g2 webm mkv vob divx "
            "ram ra rm rmvb smil dcr srt vtt sub "
            # documents
            "pdf ps doc docx docm dotx xls xlsx xlsm ppt pptx pps ppsx odt ods odp odg rtf epub mobi azw azw3 chm "
            "hlp pub vsd wpd tex bib txt text md markdown rst "
            # data
            "xml xsl xslt xsd dtd rss atom rdf owl csv tsv log ini cfg conf yml yaml toml sql sqlite db mdb dat bin "
            "bak ics vcf gpx kml kmz geojson torrent asc sig pem crt cer pgp gpg md5 sha1 sha256 sha512 part "
            # archives, disk images, installers
            "zip rar 7z tar gz tgz bz2 tbz tbz2 xz txz lz lzma z lzh arj cab ace sit sitx hqx cpio zst br iso img "
            "dmg toast nrg cue exe msi msix bat cmd sh deb rpm apk ipa pkg jar war xpi crx appimage class so "
            # models and source code
            "stl obj fbx gltf glb ply 3ds blend dwg dxf c h cc cpp hpp java cs go rs rb swift kt lua patch diff "
            "el lisp hs ml pas f90 asm vb bas tcl ipynb"
        ).split()
    )
    # A wiki page about a file: /wiki/File:Cat.jpg, Datei:Cat.jpg, File_talk:Cat.jpg.
    _WIKI_PAGE = re.compile(r"[^\W\d_]{2,}(?:[_ ][^\W\d_]+)*:")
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

        parsed = urlparse(_browser_spelling(url))

        # Also check the parsed scheme
        if parsed.scheme and parsed.scheme.lower() not in ("http", "https", ""):
            return False

        url_domain = self._site_host(self._strip_default_port(parsed.netloc, parsed.scheme))
        base_domain = self._site_host(self.config.domain or "")

        # Treat Squarespace CDN as internal so we rewrite and download those assets.
        if self._is_squarespace_cdn(url):
            return True

        return url_domain == base_domain or url_domain == ""

    def _is_squarespace_cdn(self, url: str) -> bool:
        """Check if URL is from Squarespace CDN (should be downloaded)."""
        return _host_matches(url, self.SQUARESPACE_CDN_HOSTS)

    # A host whose folder and whose request can only mean that host: a public name,
    # so no IP address, no login and no odd character.
    _PLAIN_HOST = re.compile(r"(?:[a-z0-9_][a-z0-9_-]*\.)+[a-z][a-z0-9-]*(?::\d{1,5})?")

    def _other_host(self, url: str) -> str | None:
        """The host of a URL of another site, as its folder is called; None for
        the archived site, for the Squarespace CDN and for no valid host."""
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return None
        host = self._strip_default_port(parsed.netloc.lower(), parsed.scheme)
        if not host.isascii():
            try:
                host = idna.encode(host, uts46=True).decode("ascii")
            except idna.IDNAError:
                return None
        if not self._PLAIN_HOST.fullmatch(host) or self._is_internal_url(url):
            return None
        return host

    def _is_third_party(self, url: str) -> bool:
        """True for a URL of another site that only the archive is asked for."""
        return self._other_host(url) is not None and not _host_matches(url, self.LIVE_FALLBACK_HOSTS)

    def _is_google_fonts_css(self, url: str) -> bool:
        """Check if URL is a Google Fonts stylesheet (css?family=, css2?family=, icon?family=)."""
        if not _host_matches(url, self.GOOGLE_FONTS_CSS_HOSTS):
            return False
        path = urlparse(url).path
        return "/css" in path or path == "/icon"

    @classmethod
    def _names_wiki_page(cls, path: str) -> bool:
        """True for the path of a wiki page about a file, which is HTML whatever its name ends in."""
        return cls._WIKI_PAGE.match(unquote(path.rpartition("/")[2])) is not None

    @classmethod
    def _file_extension(cls, path: str) -> str:
        """The file type a URL path ends in (".png"), "" when it names a page or a server script."""
        # With "_" in front "/.css" ends in .css too, as its stored name does.
        extension = os.path.splitext("_" + unquote(path.rpartition("/")[2]))[1].lower()
        return extension if extension in cls.FILE_EXTENSIONS and not cls._names_wiki_page(path) else ""

    @classmethod
    def _is_html_url(cls, url: str, parsed=None) -> bool:
        """Determine if a URL likely points to an HTML page based on its path."""
        if parsed is None:
            parsed = urlparse(url)
        return cls._file_extension(parsed.path) in ("", ".html", ".htm")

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
            path = path.strip()
            # Handle protocol-relative URLs: //web.archive.org/web/...
            if path.startswith("//"):
                path = "https:" + path

            # Pattern: /web/TIMESTAMP/https://original.com/path and replay variants
            # such as im_, cs_, js_, jm_, if_, and fw_. Anchored at the start
            # (after an optional url( wrapper or quote): a site's own path
            # such as /blog/web/2020/http://... is not a Wayback reference.
            wayback_url_pattern = self._WAYBACK_PREFIX + r"/web/\d+(?:[a-z]+_)?/(https?://[^\"<>]+)"
            match = re.match(wayback_url_pattern, path, re.IGNORECASE)
            if match:
                extracted = match.group(1)
                # In a wrapper the address ends at a space or a quote. On its own
                # the whole value is the address: "my photo.jpg", "Bob's", "Inc."
                wrapped = path[:1] in "\"'" or path[:4].lower() == "url("
                if wrapped:
                    extracted = re.split(r"[\s']", extracted, maxsplit=1)[0]
                # A ")" belongs to the URL when it closes a "(" inside it
                # (File_(2).png); an unmatched one closes a url(...) wrapper.
                unmatched = extracted.count(")") - extracted.count("(")
                bare = extracted.rstrip(".,;:'\"")
                if not wrapped and not (unmatched > 0 and bare.endswith(")")):
                    return extracted
                extracted = bare
                end = len(extracted)
                while unmatched > 0 and extracted[end - 1] == ")":
                    unmatched -= 1
                    end -= 1
                    while extracted[end - 1] in ".,;:'\"":
                        end -= 1
                return extracted[:end]

            # The same before any other scheme: mailto:, ftp:, and "te:", a mistyped "tel:".
            # A name with a dot before the ":" is a host with a port.
            wayback_protocol_pattern = (
                self._WAYBACK_PREFIX + r"/web/\d+(?:[a-z]+_?)?/(?!https?:)([a-z][a-z0-9+-]*:)(.+)"
            )
            match = re.match(wayback_protocol_pattern, path, re.IGNORECASE)
            if match:
                protocol, rest = match.groups()
                if protocol.lower() in ("mailto:", "tel:", "whatsapp:", "sms:", "callto:", "news:"):
                    rest = rest.split("?")[0].split("&")[0]  # Remove query params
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
        if original and not original.lower().startswith(("http://", "https://")):
            return original
        url = self._encode_query(_browser_spelling(original or url))
        if _is_malformed(url):
            return url
        # Handle relative URLs (but not wayback paths - those should have been extracted above)
        if not original and not url.startswith(("http://", "https://", "//")):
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
        url_domain = self._site_host(self._strip_default_port(parsed.netloc, parsed.scheme))
        base_domain = self._site_host(self._strip_default_port(parsed_base.netloc, parsed_base.scheme))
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
        site_domain = self._site_host(self.config.domain or "")
        if url_domain == site_domain:
            if self.config.make_www and not parsed.netloc.startswith("www."):
                parsed = parsed._replace(netloc="www." + parsed.netloc)
            elif not self.config.make_www and self.config.make_non_www and parsed.netloc.startswith("www."):
                parsed = parsed._replace(netloc=parsed.netloc[4:])

        # Drop the fragment, which never reaches the server. The query stays:
        # _get_local_path decides whether it names a different file.
        url_normalized = parsed._replace(fragment="").geturl()

        return _remove_dot_segments(url_normalized)

    def _encode_query(self, url: str) -> str:
        """Escape non-ASCII letters of the query in the page's own encoding, as
        a browser does: on a windows-1251 page ?q=д asks for ?q=%E4. The
        rest of a URL is UTF-8 on every page."""
        if url.isascii() or self._page_charset.startswith("utf"):
            return url
        rest, mark, fragment = url.partition("#")
        path, question, query = rest.partition("?")
        query = re.sub(
            r"[^\x00-\x7f]+",
            lambda m: quote(m.group().encode(self._page_charset, "xmlcharrefreplace")),
            query,
        )
        return path + question + query + mark + fragment

    def _unwrap_wayback(self, value: str) -> str:
        """
        The original address of a reference Wayback wrote in its own form.

        Used for references to another site that the archive does not
        download: /web/<ts>im_/https://cdn.other.com/x.png is a dead path
        offline and a Wayback request online, https://cdn.other.com/x.png is
        what the page had. Anything else comes back unchanged.
        """
        return self._extract_original_url_from_path(value) or value

    _HAS_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")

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
        url = self._encode_query(_browser_spelling(self._extract_original_url_from_path(url) or url))
        if _is_malformed(url):
            return None
        parsed = urlparse(urljoin(base_url, url))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None
        return _remove_dot_segments(parsed._replace(fragment="").geturl())
