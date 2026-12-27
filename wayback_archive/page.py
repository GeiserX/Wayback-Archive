"""One HTML page: cleaning it, rewriting its references, collecting its links."""

import posixpath
import re
from urllib.parse import quote, unquote, urljoin

from bs4 import BeautifulSoup, Comment, Tag
from bs4.dammit import EntitySubstitution
from bs4.element import NavigableString, PageElement
from bs4.formatter import HTMLFormatter

from wayback_archive.address import _is_malformed, urlparse
from wayback_archive.content import FileContent
from wayback_archive.css import StylesheetRewriter
from wayback_archive.urls import _host_matches


def _drop(elements: list[PageElement]) -> None:
    """Remove siblings in one pass per parent. extract() normally searches
    the parent list and shifts its tail once per element."""
    parents: dict[int, Tag] = {}
    for element in elements:
        if element.parent is not None:
            parents[id(element.parent)] = element.parent
            # Let bs4 reconnect the document and sibling links. We handle
            # the parent list below, so it must not also remove the child.
            element.parent = None
            element.extract()
    for parent in parents.values():
        parent.contents[:] = [child for child in parent.contents if child.parent is parent]


class _PageTag(Tag):
    """The serializer compares parents on its stack. Structural equality can
    recurse through hundreds of identical nested links before it finds a difference."""

    def __eq__(self, other: object) -> bool:
        return self is other


def _attr_text(tag: Tag, name: str) -> str:
    """A single-valued attribute (href, src, style...) as a string, "" when absent.

    bs4 types every attribute as a string or a list because class and rel can
    hold several values; the attributes read through here hold one.
    """
    value = tag.get(name)
    if value is None:
        return ""
    return value if isinstance(value, str) else " ".join(value)


class PageRewriter(StylesheetRewriter, FileContent):
    """Rewrites one HTML page (_process_html)."""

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

    def _page_link(self, url: str, kind: str, page_url: str, fragment: str = "") -> str:
        """Keep the original site address if the crawl skips this reference."""
        if not self._will_fetch(url, kind):
            return url + fragment
        if not self.config.make_internal_links_relative:
            self._note_reference_kind(url, kind)
            return url + fragment
        local = self._get_relative_link_path(url, kind, page_url) + fragment
        return self._cdn_link(url, local, fragment)

    def _rewrite_srcset(self, srcset: str, page_url: str, base_url: str, links_to_follow: list[str]) -> str:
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
                written = self._unwrap_wayback(original_srcset)
                mark = self._external_reference(
                    normalized_srcset, "image", page_url, written, self._fragment_of(written)
                )
                if mark:
                    links_to_follow.append(normalized_srcset)
                    srcset_parts.append(f"{mark}{descriptor}")
                    continue
                # Another site's image: its own address, not the Wayback one
                srcset_parts.append(f"{written}{descriptor}" if original else item)
                continue

            # Queue for download
            links_to_follow.append(url_part)

            local = self._page_link(normalized_srcset, "image", page_url, self._fragment_of(url_part))
            srcset_parts.append(f"{local}{descriptor}")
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
            "data-src",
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
    # Where a page keeps the address of a picture that a script shows later.
    _LAZY_SRC_ATTRS = ("data-src", "data-lazy-src", "data-original")
    _SRCSET_ATTRS = ("srcset", "imagesrcset", "data-srcset", "data-lazy-srcset")
    _LAZY_IMAGE_ATTRS = ("data-src", "data-bg", "data-background", "data-lazy-src", "data-original")
    # What a pass of its own writes; the last pass must not resolve it again.
    _SETTLED_ATTRS = frozenset(
        {
            ("a", "href"),
            ("area", "href"),
            ("link", "href"),
            ("img", "src"),
            ("script", "src"),
            ("frame", "src"),
            ("iframe", "src"),
            ("use", "href"),
            ("use", "xlink:href"),
            *((name, "background") for name in ("body", "table", "td", "tr", "th")),
        }
    )
    # In the class of the element around a group of icon links: SP Page Builder,
    # WordPress blocks, Elementor and others, Squarespace.
    ICON_GROUP_CLASSES = ("icons-group", "social-links", "social-icons", "sqs-svg-icon--list")
    _MAIL_IN_PATH = re.compile(r"https?://[^/]+/([\w.%+-]+@[a-z0-9.-]+\.[a-z]{2,})", re.IGNORECASE | re.ASCII)
    # A data-* value that is a file or a path. data-background="dark" is neither.
    _FILE_REFERENCE = re.compile(r"(?:\.{0,2}/|https?:)|[^?#]*\.[a-z][a-z0-9]{1,4}(?:[?#]|$)", re.IGNORECASE)
    # Text that only Wayback's own inline scripts contain. Plain "__wm" or
    # "wombat" also matched site variables, and "web.archive.org" any site
    # script that links to the archive.
    WAYBACK_INLINE_SCRIPT = re.compile(r"\b(?:__wm\.|_wm\.wombat|archive_analytics\b)|/_static/js/wombat\.js")
    # The files Wayback adds to a page, when only their path is given. Not every file
    # in these folders: a site made with Sphinx has a /_static/css/ of its own.
    _WAYBACK_STATIC_FILE = re.compile(
        r"/_static/(?:js/(?:bundle-playback|wombat|playback\.bundle|ruffle/ruffle)\.js"
        r"|css/(?:banner-styles|iconochive)\.css|ruffle/(?:[^/]+/)?ruffle\.js)"
    )
    # Text of the comments Wayback adds around its toolbar and at the end of
    # the page, compared lowercased.
    WAYBACK_COMMENT_MARKERS = (
        "wayback",
        "web.archive.org",
        "file archived on",
        "playback timings",
        "internet archive",
    )
    # A Wayback-form http(s) address inside free text, such as a comment.
    _WAYBACK_URL_IN_TEXT = re.compile(r"(?:(?:https?:)?//web\.archive\.org)?/web/\d+(?:[a-z]+_)?/https?://[^\"'\s<>]+")

    def _is_url_attr(self, element, attr_name: str) -> bool:
        """True when this attribute of this element names something to load or follow."""
        if attr_name in self.URL_ATTRS:
            return True
        if element.name == "meta" and attr_name == "content":
            meta_name = element.get("property") or element.get("name") or element.get("itemprop") or ""
            return str(meta_name).lower() in self.URL_META_NAMES
        # The film of an <object>, where <embed> has src
        if element.name == "param" and attr_name == "value":
            return _attr_text(element, "name").strip().lower() in ("movie", "src")
        return False

    def _names_something_to_load(self, element, attr_name: str, value: str) -> bool:
        """True when the last pass has to resolve this value, however it is written."""
        if (element.name, attr_name) in self._SETTLED_ATTRS or not self._is_url_attr(element, attr_name):
            return False
        if not value or "{" in value or value.startswith("#") or value.lower().startswith(self.NON_FETCHABLE_PREFIXES):
            return False
        return self._is_address(attr_name, value)

    def _is_address(self, attr_name: str, value: str) -> bool:
        """False for text in an attribute that can hold an address or words:
        data-background="dark", cite="Smith 2020"."""
        if not attr_name.startswith("data-") and attr_name not in ("cite", "longdesc"):
            return True
        return bool(self._SINGLE_URL.fullmatch(value) and self._FILE_REFERENCE.match(value))

    @staticmethod
    def _fragment_of(url: str) -> str:
        """Its "#..." part, which _normalize_url drops and a reference in the copy keeps."""
        fragment = urlparse(url).fragment
        return "#" + fragment if fragment else ""

    def _rewrite_conditional_comment_url(
        self, match, text: str, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> str:
        """The link to write for a Wayback-form address inside an IE conditional comment."""
        original = self._extract_original_url_from_path(match.group(0))
        if not original:
            return match.group(0)
        normalized = self._normalize_url(original, base_url)
        if not self._is_internal_url(normalized):
            return original
        # The tag the address sits in says what it is (the extension may not).
        # No real tag is longer than 64 KB, and looking further back for each
        # address of a huge comment would add up.
        opened = text.rfind("<", max(0, match.start() - 65536), match.start())
        tag = re.compile(r"<\s*([a-zA-Z]+)").match(text, opened, match.start()) if opened >= 0 else None
        kind = {"script": "script", "link": "stylesheet", "img": "image"}.get(
            tag.group(1).lower() if tag else "", "asset"
        )
        if not self._will_fetch(normalized, kind):
            return original
        links_to_follow.append(normalized)
        if kind == "stylesheet" or not self.config.make_internal_links_relative:
            self._note_reference_kind(normalized, kind)
        if not self.config.make_internal_links_relative:
            return normalized
        return self._get_relative_link_path(normalized, kind, page_url)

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
                or value.startswith(("//", "#"))
                or self._HAS_SCHEME.match(value)
                or not self._SINGLE_URL.fullmatch(value)
                or self._extract_original_url_from_path(value)
            ):
                return value
            return urljoin(base_url, value)

        def resolve_css(css: str) -> str:
            def replace(match: re.Match[str]) -> str:
                value = self._css_value(match)
                resolved = resolve(value)
                if resolved == value:
                    return match.group()
                # Keep literal parentheses in the request. The final pass
                # encodes them when it writes the local link.
                safe = re.sub(r'[<>"\\\r\n\f]', lambda m: quote(m[0]), resolved)
                return f'url("{safe}")'

            css, strings = self._hide_css_strings(css)
            css = self._URL.sub(replace, css)
            return self._show_css_strings(css, strings)

        for element in soup.find_all(True):
            for attr_name, value in list(element.attrs.items()):
                if not isinstance(value, str):
                    continue
                if attr_name in self._SRCSET_ATTRS:
                    element[attr_name] = ", ".join(
                        f"{resolve(url)} {descriptor}".rstrip() for url, descriptor in self._split_srcset(value)
                    )
                elif attr_name.startswith("data-") and value.strip().lower().startswith("url("):
                    element[attr_name] = resolve_css(value)
                elif self._is_url_attr(element, attr_name) and self._is_address(attr_name, value.strip()):
                    element[attr_name] = resolve(value)
            style = element.get("style")
            if isinstance(style, str):
                element["style"] = resolve_css(style)
        for style_tag in soup.find_all("style"):
            if style_tag.string:
                style_tag.string = resolve_css(style_tag.string)

    def _answering_url(self, url: str) -> str:
        """The URL download_file got the answer for url from. A capture can
        redirect, and /docs then has the relative links of /docs/."""
        final = self._extract_original_url_from_path(self._last_final_url or "")
        if not final or len(final) > self.MAX_BASE_LENGTH:
            return url
        if not self._is_internal_url(final) or not self._is_internal_url(url):
            return final
        # http and https, with www or not and with a port or not are one site here.
        asked, came = urlparse(url), urlparse(final)
        if (unquote(asked.path) or "/", asked.query) == (unquote(came.path) or "/", came.query):
            return url
        return asked._replace(path=came.path, params=came.params, query=came.query).geturl()

    # The longest <base href> a page's links are resolved against.
    MAX_BASE_LENGTH = 2048

    WAYBACK_RUFFLE_SETTINGS = (
        'window.RufflePlayer=window.RufflePlayer||{};window.RufflePlayer.config={"autoplay": "on", "showSwfDownload"'
    )

    def _is_wayback_file(self, url: str) -> bool:
        """True for a file of the Wayback Machine itself: on archive.org, but no capture."""
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host:
            return self._WAYBACK_STATIC_FILE.fullmatch(parsed.path) is not None
        return (host == "archive.org" or host.endswith(".archive.org")) and not parsed.path.startswith("/web/")

    def _remove_wayback_additions(self, soup: BeautifulSoup) -> None:
        """Take out what Wayback added: toolbar, scripts, styles, og:url."""
        removed: list[PageElement] = []
        for element in soup.find_all(["iframe", "div", "script", "link"], id=True):
            if element.attrs and _attr_text(element, "id").lower().startswith(("wm-ipp", "wm-bipp", "wm-toolbar")):
                removed.append(element)

        _drop(removed)
        removed.clear()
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
            # nothing: matching it deleted the site's scripts. The site may
            # have a ruffle.js or a /static/js/ of its own.
            if self._is_wayback_file(src):
                # Ruffle's settings are in a script of their own, next to it.
                if "/ruffle" not in src:
                    removed.append(script)
                    continue
                for neighbour in (script.find_previous_sibling(), script.find_next_sibling()):
                    if (
                        neighbour is not None
                        and neighbour.name == "script"
                        and (neighbour.string or "").startswith(self.WAYBACK_RUFFLE_SETTINGS)
                    ):
                        removed.append(neighbour)
                removed.append(script)

        # Remove wayback machine link tags by href (but keep internal links that need processing)
        for link in soup.find_all("link", href=True):
            href = _attr_text(link, "href")
            if self._is_wayback_file(href) and "static" in href:
                removed.append(link)
            # For /web/ paths, we'll process them below, don't remove here

        # Remove wayback-specific meta tags and scripts
        for meta in soup.find_all("meta"):
            meta_property = meta.get("property")
            meta_content = meta.get("content", "")
            if meta_property == "og:url" and meta_content and "web.archive.org" in str(meta_content):
                removed.append(meta)
            # A policy that allows the site's own host refuses the local files.
            elif _attr_text(meta, "http-equiv").strip().lower() == "content-security-policy":
                removed.append(meta)

        # Remove the inline scripts Wayback injects (__wm.init, __wm.wombat,
        # archive_analytics, its Ruffle loader). A site script that only
        # names web.archive.org or a "wombat" variable is the site's own.
        for script in soup.find_all("script"):
            if script.string:
                script_content = script.string
                if self.WAYBACK_INLINE_SCRIPT.search(script_content) or (
                    "RufflePlayer" in script_content and "archive.org" in script_content
                ):
                    removed.append(script)

        _drop(removed)

    # A page with one of these is not empty, whatever it shows.
    _CONTENT_TAGS = (
        "img image picture svg canvas video audio object embed applet frame iframe script input button select textarea hr"
    ).split()

    def _shows_nothing(self, soup: BeautifulSoup) -> bool:
        """True for a page with no text, picture, frame, media or script, and nothing that could bring one."""
        if soup.find(self._CONTENT_TAGS) or soup.find("link", rel=self._STYLESHEET_REL) or soup.find(background=True):
            return False
        if any("url(" in _attr_text(tag, "style").lower() for tag in soup.find_all(style=True)) or any(
            "url(" in (style.string or "").lower() for style in soup.find_all("style")
        ):
            return False
        if any(_attr_text(meta, "http-equiv").strip().lower() == "refresh" for meta in soup.find_all("meta")):
            return False
        return not any(
            type(text) is NavigableString and text.strip() and (text.parent is None or text.parent.name != "title")
            for text in soup.find_all(string=True)
        )

    def _add_static_stub(self, soup: BeautifulSoup) -> None:
        """Define window.Static when a Squarespace script needs it."""
        needs_static_stub = False
        for script in soup.find_all("script"):
            text = script.string or ""
            if re.search(r"\b(?:window\.)?Static\s*=(?!=)", text):
                return
            if (
                "Static.SQUARESPACE_CONTEXT" in text
                or "SQUARESPACE_ROLLUPS" in text
                or re.fullmatch(r"\s*Static\.\w+\s*;?\s*", text)
            ):
                needs_static_stub = True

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

    def _clean_comments(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """Drop Wayback's comments; point IE conditional comments back at the site."""
        # Remove the comments Wayback adds (toolbar markers, the archive
        # notice and playback timings). The site's own stay: IE conditional
        # comments load scripts and styles, Knockout reads <!-- ko --> as code.
        removed: list[PageElement] = []
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            if comment.strip().startswith("[if"):
                # An IE conditional comment is markup: Wayback rewrote the
                # addresses inside it like any other, so point them back.
                original_text = str(comment)

                def rewrite(m: re.Match[str], t: str = original_text) -> str:
                    return self._rewrite_conditional_comment_url(m, t, page_url, base_url, links_to_follow)

                text = self._WAYBACK_URL_IN_TEXT.sub(rewrite, original_text)
                if text != comment and "-->" not in text and "--!>" not in text:
                    comment.replace_with(Comment(text))
            elif any(marker in comment.lower() for marker in self.WAYBACK_COMMENT_MARKERS):
                removed.append(comment)
        _drop(removed)

    def _add_tracker_stand_ins(self, soup: BeautifulSoup) -> None:
        """Define what the site's own code still calls of a removed tracker, or that code stops there."""
        code = [script.string for script in soup.find_all("script") if script.string]
        for element in soup.find_all(True):
            code += [str(value) for name, value in element.attrs.items() if name.startswith("on")]
        called = {match.group(1) or match.group(2) for text in code for match in self._TRACKER_CALL.finditer(text)}
        # Calls in separate scripts are invisible until those files arrive.
        if soup.find("script", src=True):
            called.update(self.TRACKER_STAND_INS)
        parent = soup.head or soup.body
        if called and parent is not None:
            stand_ins = soup.new_tag("script")
            stand_ins.string = " ".join(
                f"window.{name} = window.{name} || {value};"
                for name, value in self.TRACKER_STAND_INS.items()
                if name in called
            )
            parent.insert(0, stand_ins)

    def _remove_unwanted(self, soup: BeautifulSoup) -> None:
        """Trackers, ads and external iframes, each when its option is on."""
        # Remove trackers and analytics
        if self.config.remove_trackers:
            trackers = [
                element
                for element in soup.find_all(["script", "iframe", "img"], src=True)
                if self._is_tracker(_attr_text(element, "src"), element.name == "script")
            ]
            trackers += [
                s
                for s in soup.find_all("script", src=False)
                if s.string
                and _attr_text(s, "type").strip().lower() in self.SCRIPT_TYPES
                and self._is_tracker_code(s.string)
            ]
            _drop(list(trackers))
            for link in soup.find_all(["a", "area"], ping=True):
                del link["ping"]
            if trackers:
                self._add_tracker_stand_ins(soup)

        removed: list[PageElement] = []
        # Remove ads
        if self.config.remove_ads:
            for element in soup.find_all(["script", "iframe", "img"], src=True):
                if self._is_ad(_attr_text(element, "src")):
                    removed.append(element)

        # Remove external iframes
        if self.config.remove_external_iframes:
            for iframe in soup.find_all("iframe", src=True):
                if not self._is_internal_url(self._unwrap_wayback(_attr_text(iframe, "src"))):
                    removed.append(iframe)

        _drop(removed)

    # An address Wayback put its prefix on inside a script, its slashes plain or
    # escaped as JSON may have them.
    _REPLAY_URL_IN_SCRIPT = re.compile(
        r"""(?:https?:)?(\\?/)\1web\.archive\.org\1web\1(\d{14})(?:[a-z]+_)?\1"""
        r"""(https?:\1\1(?:[^"'\s<>\\]+|\\/|\\u0026)*)"""
    )
    SCRIPT_TYPES = ("", "text/javascript", "application/javascript", "application/x-javascript", "module")
    # A literal local script written if the CDN copy of jQuery did not load.
    _JQUERY_FALLBACK = re.compile(
        r"""\s*window\.jQuery\s*\|\|\s*document\.write\(\s*(['"])<script\s+src=(["'])"""
        r"""(/(?!/)[\w./-]+\.js)\2>\s*<\\/script>\1\s*\)\s*;?\s*"""
    )
    _LOCATION_ASSIGNED = re.compile(r"\blocation(?:\.href)?\s{0,9}=\s{0,9}[\"']\Z")
    _URL_CONSTRUCTOR = re.compile(r"""\bnew\s+URL\s*\(\s*["']\Z""")
    _ADDED_STRING = re.compile(r"\+\s{0,9}[\"']\Z")
    # Wayback names the capture it serves in a script of its own.
    _SERVED_CAPTURE = re.compile(r"""__wm\.wombat\("[^"\s]*",\s*"(\d{14})\"""")

    def _rewrite_inline_scripts(
        self, soup: BeautifulSoup, page_url: str, base_url: str, captures: set[str], links_to_follow: list[str]
    ) -> None:
        """Addresses in inline scripts that Wayback prefixed: a file of the site,
        or the page a script redirects to, becomes its local path, any other gets
        its original address back."""

        def rewrite(match: re.Match[str]) -> str:
            slash, capture, written = match.groups()
            # Another capture than the page's own: a link the site itself had to the archive.
            if capture not in captures:
                return match.group()
            if not match.group().startswith("http") and self._ADDED_STRING.search(
                match.string, max(0, match.start() - 60), match.start()
            ):
                return written.partition(":")[2]  # location.protocol + "//host/"
            url = written.replace("\\/", "/").replace("\\u0026", "&")
            normalized = self._normalize_url(url, base_url)
            quote = match.string[match.start() - 1 : match.start()]
            is_whole_string = quote in ('"', "'") and match.string.startswith(quote, match.end())
            extension = posixpath.splitext(urlparse(url).path.lower())[1]
            if not (is_whole_string and self._is_internal_url(normalized)):
                return written
            if extension in self.ASSET_EXTENSIONS:
                kind = {".js": "script", ".mjs": "script", ".css": "stylesheet"}.get(extension, "asset")
            elif self._LOCATION_ASSIGNED.search(match.string, max(0, match.start() - 60), match.start()):
                kind = "page"
            else:
                return written
            if not self._will_fetch(normalized, kind):
                return written
            if self._URL_CONSTRUCTOR.search(match.string, max(0, match.start() - 60), match.start()) and re.match(
                r"\s*\)", match.string[match.end() + 1 : match.end() + 61]
            ):
                return written  # A one-argument URL constructor requires an absolute URL.
            links_to_follow.append(normalized)
            if self.config.make_internal_links_relative:
                normalized = self._get_relative_link_path(normalized, kind, page_url)
                if kind == "script" and not normalized.startswith(("./", "../")):
                    normalized = "./" + normalized
            return (normalized + self._fragment_of(url)).replace("/", slash)

        def unwrap(match: re.Match[str]) -> str:
            return match.group(3) if match.group(2) in captures else match.group()

        jquery_queued = False
        for script in soup.find_all("script"):
            if script.string and not jquery_queued and (fallback := self._JQUERY_FALLBACK.fullmatch(script.string)):
                url = self._normalize_url(fallback[3], base_url)
                if self._is_internal_url(url) and self._will_fetch(url, "script"):
                    # A second identical guard is false once the first script loads.
                    jquery_queued = True
                    links_to_follow.append(url)
                    if self.config.make_internal_links_relative:
                        local = self._get_relative_link_path(url, "script", page_url)
                        script.string = script.string[: fallback.start(3)] + local + script.string[fallback.end(3) :]
                continue
            if script.string and "web.archive.org" in script.string:
                # Metadata for search engines: nothing loads what it names.
                is_metadata = _attr_text(script, "type").strip().lower() == "application/ld+json"
                text = self._REPLAY_URL_IN_SCRIPT.sub(unwrap if is_metadata else rewrite, script.string)
                if text != script.string:
                    script.string = text

    def _queue_images_named_in_scripts(self, soup: BeautifulSoup, base_url: str, links_to_follow: list[str]) -> None:
        """Images that only inline scripts and on... attributes name."""
        code = [
            script.string
            for script in soup.find_all("script", src=False)
            if script.string and _attr_text(script, "type").strip().lower() in self.SCRIPT_TYPES
        ]
        for element in soup.find_all(True):
            code += [str(value) for name, value in element.attrs.items() if name.startswith("on")]
        for text in code:
            for name in self._image_names_in_js(text):
                url = self._normalize_url(name, base_url)
                if self._is_internal_url(url) or self._is_squarespace_cdn(url):
                    links_to_follow.append(self._extract_original_url_from_path(name) or name)

    def _rewrite_frames(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """<frame src> and internal <iframe src>."""
        frames = soup.find_all(["frame", "iframe"], src=True)
        if not frames:
            return
        # Keep the depth with the queued file so a resume observes the same limit.
        parent_kind = self._kind_by_path.get(self._tracking_key(page_url), "")
        depth = int(parent_kind[-1]) if re.fullmatch(r"frame[1-8]", parent_kind) else 0
        # Frame-based pages (using <frameset>/<frame>) won't render without their frame content
        for frame in frames:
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
                kind = "page" if self._page_in_scope(normalized_url) else f"frame{depth + 1}"
                if not self._will_fetch(normalized_url, kind) or (depth >= 8 and kind != "page"):
                    frame["src"] = normalized_url + self._fragment_of(src)
                    continue
                if kind != "page":
                    self._note_reference_kind(normalized_url, kind)
                    self._kind_by_path.setdefault(self._tracking_key(normalized_url), kind)
                if self.config.make_internal_links_relative:
                    local = self._get_relative_link_path(normalized_url, kind, page_url)
                else:
                    local = normalized_url
                frame["src"] = local + self._fragment_of(original_url)

                links_to_follow.append(original_url)
            else:
                frame["src"] = self._unwrap_wayback(_attr_text(frame, "src"))
                if normalized_url.startswith(("http://", "https://")) and (host := urlparse(normalized_url).hostname):
                    self._frame_hosts.add(host)

    def _rewrite_anchors(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """<a href>: floating buttons, contacts, external and internal links."""
        # Process links. The walk covers every element, to know which are, or are
        # inside, a floating-buttons container or an icon group: a walk up from
        # each link instead is quadratic on deeply nested pages.
        floating: set[int] = set()
        icon_group: set[int] = set()
        removed: list[PageElement] = []
        inside_removed: set[int] = set()
        for link in soup.find_all(True):
            if id(link.parent) in inside_removed:
                inside_removed.add(id(link))
                continue
            classes = _attr_text(link, "class").lower()
            if id(link.parent) in floating or "botonesflotantes" in classes or "sp-footeredu" in _attr_text(link, "id"):
                floating.add(id(link))
            # A theme may name its icons on the whole page (<body class="has-social-icons">).
            if id(link.parent) in icon_group or (
                link.name not in ("html", "body") and any(name in classes for name in self.ICON_GROUP_CLASSES)
            ):
                icon_group.add(id(link))
            if link.name not in ("a", "area"):
                continue
            href = _attr_text(link, "href").strip()
            if not href:
                continue
            # A same-page fragment or a script link names no other page.
            if href.startswith("#") or href.strip().lower().startswith(("javascript:", "data:", "blob:", "about:")):
                continue

            # In a floating button a contact or external link stays as it is.
            if id(link.parent) in floating:
                original = self._extract_original_url_from_path(href)
                if original:
                    # A page builder writes an e-mail address as https://site/name@site
                    mail = self._MAIL_IN_PATH.fullmatch(original)
                    href = link["href"] = f"mailto:{mail.group(1)}" if mail else original
                if self._is_contact_link(href) or not self._is_internal_url(self._normalize_url(href, base_url)):
                    continue

            # Extract wayback URL first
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

            if self.config.remove_clickable_contacts and self._is_contact_link(original_url) and not is_in_icon_group:
                if self.config.remove_external_links_remove_anchors and link.name == "a":
                    removed.append(link)
                    inside_removed.add(id(link))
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

                # Preserve links in icon groups - these are social media icons
                if is_in_icon_group:
                    # Preserve icon group links - just clean up the href (remove wayback prefix)
                    link["href"] = original_url
                    continue

                remove_link = self.config.remove_external_links_remove_anchors
                if remove_link or self.config.remove_external_links_keep_anchors:
                    self._links_removed += 1
                if remove_link and link.name == "a":
                    removed.append(link)
                    inside_removed.add(id(link))
                elif remove_link or self.config.remove_external_links_keep_anchors:
                    # Keep the element for menu layout and fragment targets.
                    del link["href"], link["target"], link["rel"], link["ping"], link["onclick"], link["tabindex"]
                    if link.get("role") == "link":
                        del link["role"]
                else:
                    link["href"] = original_url
                continue

            # Process internal links - normalize for final HTML output
            normalized_url = self._normalize_url(original_url, base_url)
            if not self._will_fetch(normalized_url, "navigation") and (
                self._tracking_key(normalized_url) != self._tracking_key(page_url)
            ):
                # Keep the label without pointing at a file the crawl will skip.
                del link["href"]
                continue
            # Normalizing drops the fragment; the link keeps it.
            fragment = "#" + parsed_original.fragment if parsed_original.fragment else ""
            if self.config.make_internal_links_relative:
                # Use _get_relative_link_path to ensure links match saved file paths
                relative_path = self._get_relative_link_path(normalized_url, "page", page_url)
                link["href"] = relative_path + fragment
            else:
                link["href"] = normalized_url + fragment

            # Add to links to follow - use original URL with query strings for downloading
            links_to_follow.append(original_url)

        _drop(removed)

    def _rewrite_meta_refresh(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """The target of a redirect page."""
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
                target = self._page_link(normalized_url, "page", page_url, fragment)
                links_to_follow.append(normalized_url)
            meta["content"] = f"{delay}; url={target}"

    def _rewrite_images(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """<img src>."""
        # Process images
        for img in soup.find_all("img", src=True):
            src = _attr_text(img, "src")
            if not src.strip() or src.strip().startswith("#"):
                continue  # it names the page, which is no picture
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
                img["src"] = self._page_link(normalized_url, "image", page_url, self._fragment_of(original_url))
                links_to_follow.append(original_url)
            else:
                img["src"] = self._external_image(normalized_url, original_src, page_url, links_to_follow)

    def _external_image(self, url: str, value: str, page_url: str, links_to_follow: list[str]) -> str:
        """The value of an attribute that shows an image of another site; the image is queued if it is saved."""
        written = self._unwrap_wayback(value)
        mark = self._external_reference(url, "image", page_url, written, self._fragment_of(written))
        if mark:
            links_to_follow.append(url)
        return mark or written

    def _rewrite_backgrounds(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """The legacy background= attribute."""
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
                elem["background"] = self._page_link(normalized_url, "image", page_url, self._fragment_of(original_url))
                links_to_follow.append(original_url)
            else:
                elem["background"] = self._external_image(
                    normalized_url, _attr_text(elem, "background"), page_url, links_to_follow
                )

    def _rewrite_srcsets(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """Every candidate of every srcset."""
        # Process srcset everywhere (img, picture > source, link
        # imagesrcset, lazy-load data-srcset): every candidate is rewritten
        # and downloaded, since the browser may pick any of them over src.
        for attr_name in self._SRCSET_ATTRS:
            for element in soup.find_all(None, {attr_name: True}):
                srcset = element.get(attr_name, "")
                if isinstance(srcset, str) and srcset.strip():
                    element[attr_name] = self._rewrite_srcset(srcset, page_url, base_url, links_to_follow)

    def _note_charset(self, tag: Tag, url: str) -> None:
        """Remember the charset a script or stylesheet gets from its tag or its page when it names none."""
        charset = _attr_text(tag, "charset").strip() or self._page_charset or "utf-8"
        if charset.lower() not in ("utf-8", "cp1252"):
            self._charset_hints.setdefault(self._tracking_key(url), charset)

    _STYLESHEET_REL = re.compile("^stylesheet$", re.IGNORECASE)

    def _rewrite_stylesheet_links(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """<link rel=stylesheet>, Google Fonts and Squarespace included."""
        # Process CSS links
        for link in soup.find_all("link", rel=self._STYLESHEET_REL, href=True):
            href = _attr_text(link, "href")
            if not href:
                continue
            original_url = self._unwrap_wayback(href)
            normalized_url = self._normalize_url(original_url, base_url)
            if not self._will_fetch(normalized_url, "stylesheet"):
                link["href"] = normalized_url
                continue
            if not self._is_internal_url(normalized_url):
                if _host_matches(normalized_url, self.GOOGLE_FONTS_CSS_HOSTS):
                    links_to_follow.append(normalized_url)
                    self._progress(f"         📥 Queued Google Fonts CSS for download: {normalized_url[:80]}...")
                    local = self._get_relative_link_path(normalized_url, "asset", page_url)
                    link["href"] = self._cdn_link(normalized_url, local)
                    continue

                # A stylesheet is part of the page, not a link to another
                # site: the external-link flags leave it. Drop the Wayback
                # prefix, which points nowhere offline.
                written = normalized_url if normalized_url.startswith(("http://", "https://")) else original_url
                mark = self._external_reference(normalized_url, "stylesheet", page_url, written)
                if mark:
                    links_to_follow.append(normalized_url)
                    self._note_charset(link, normalized_url)
                link["href"] = mark or written
                continue

            # Note what this is before the branch: with relative links off
            # nothing below records it, and the download loop would treat an
            # extensionless stylesheet as a page.
            self._note_reference_kind(normalized_url, "stylesheet")
            self._note_charset(link, normalized_url)

            link["href"] = self._page_link(normalized_url, "stylesheet", page_url)

            links_to_follow.append(original_url)

    def _rewrite_script_sources(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """<script src>."""
        # Process script tags
        for script in soup.find_all("script", src=True):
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
                self._note_charset(script, normalized_url)

                script["src"] = self._page_link(normalized_url, "script", page_url)

                links_to_follow.append(original_url)
            else:
                script["src"] = self._unwrap_wayback(_attr_text(script, "src"))
                if normalized_url.startswith(("http://", "https://")) and (host := urlparse(normalized_url).hostname):
                    self._script_hosts.add(host)

    def _rewrite_svg_uses(self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]) -> None:
        """SVG <use>."""
        # Process SVG use elements with xlink:href attributes
        for use_elem in soup.find_all("use"):
            xlink_href = use_elem.get("xlink:href") or use_elem.get("href")
            original_xlink = str(xlink_href) if xlink_href else ""
            if xlink_href:
                # Extract wayback URL if present
                original = self._extract_original_url_from_path(str(xlink_href))
                if original:
                    xlink_href = original
                # Remove the page's own address from xlink:href - just keep the fragment/anchor
                # Format: /web/20250818034506im_/https://qqnailspa.com/#email-icon -> #email-icon
                if not original_xlink.startswith("#"):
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
                            fragment = self._page_link(normalized_target, "image", page_url, fragment)
                            links_to_follow.append(normalized_target)
                        elif target and not self._is_internal_url(normalized_target):
                            # A sprite on another host keeps its address
                            fragment = target + fragment
                        use_elem["xlink:href"] = fragment
                        if use_elem.get("href"):
                            use_elem["href"] = fragment

    # The other kinds of <link> that load a file rather than name one.
    _LOADED_REL = re.compile(r"\b(?:icon|apple-touch-icon(?:-precomposed)?|preload|prefetch)\b", re.IGNORECASE)

    def _rewrite_other_links(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """Every <link> that is not a stylesheet: icons, preloads, canonical."""
        # Process other link tags (favicon, etc.) - but skip stylesheets as they're handled above
        for link in soup.find_all("link", href=True):
            # Skip stylesheets as they're already processed above
            if "stylesheet" in _attr_text(link, "rel").lower().split():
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
                # A preload says what it is; later pages rely on the name it gets.
                kind = {"style": "stylesheet", "script": "script", "image": "image"}.get(
                    _attr_text(link, "as").lower(), "asset"
                )
                if not self._LOADED_REL.search(_attr_text(link, "rel")):
                    if not self._will_fetch(normalized_url, "navigation"):
                        link["href"] = normalized_url + self._fragment_of(href)
                        continue
                elif kind == "asset" and (self.config.single_page or self.config.stay_in_path):
                    kind = "image" if "icon" in _attr_text(link, "rel").lower() else "media"
                link["href"] = self._page_link(normalized_url, kind, page_url, self._fragment_of(href))

                links_to_follow.append(normalized_url)
            elif _attr_text(link, "as").lower() == "style":
                written = self._unwrap_wayback(_attr_text(link, "href"))
                mark = self._external_reference(normalized_url, "stylesheet", page_url, written)
                if mark:
                    links_to_follow.append(normalized_url)
                link["href"] = mark or written
            elif self._LOADED_REL.search(_attr_text(link, "rel")) and _attr_text(link, "as").lower() in (
                "",
                "image",
                "font",
            ):
                link["href"] = self._external_image(normalized_url, _attr_text(link, "href"), page_url, links_to_follow)
            else:
                link["href"] = self._unwrap_wayback(_attr_text(link, "href"))

    def _queue_css_urls(self, css: str, base_url: str, links_to_follow: list[str]) -> None:
        """Queue what _rewrite_css_urls points at a local file."""
        for url in self._extract_css_urls(css, base_url):
            if self._is_fetched_from_css(url):
                links_to_follow.append(url)

    def _rewrite_style_attributes(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """style= attributes."""
        # Process inline styles (background-image, etc.)
        for element in soup.find_all(style=True):
            style = _attr_text(element, "style")
            self._queue_css_urls(style, base_url, links_to_follow)

            # Rewrite URLs in inline styles. This is the same job
            # _rewrite_css_urls already does for <style> blocks and .css files.
            # The hand-rolled version that used to live here only matched
            # Wayback-form URLs, so a plain url(http://site/bg.png) was
            # downloaded but never repointed at the local copy - the archived
            # page kept calling out to the live site.
            if "web.archive.org" in style or "/web/" in style or "url(" in style.lower():
                new_style = self._rewrite_css_urls(style, base_url, page_url)
                # Remove references to corrupted fonts from inline styles
                new_style = self._remove_corrupted_fonts_from_css(new_style, page_url)
                element["style"] = self._marks_in_attribute(new_style)

    def _marks_in_attribute(self, css: str) -> str:
        """CSS that goes into an attribute, where an address is escaped as HTML."""
        return css.replace(self._MARK + "c", self._MARK + "a")

    def _rewrite_style_blocks(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """<style> blocks."""
        # Process <style> tags in HTML (not just inline styles)
        for style_tag in soup.find_all("style"):
            if style_tag.string:
                css_content, style_urls = self._localize_css(style_tag.string, base_url, page_url)
                links_to_follow.extend(url for url in style_urls if self._is_fetched_from_css(url))
                style_tag.string = css_content

    def _rewrite_remaining_attributes(
        self, soup: BeautifulSoup, page_url: str, base_url: str, links_to_follow: list[str]
    ) -> None:
        """URLs left in data-* and any other attribute that loads or links."""

        def shows_image(element, attr_name: str, url: str) -> bool:
            """True for an attribute that shows an image, at once or by a lazy-loading script."""
            if attr_name == "poster":
                return True
            if element.name in ("img", "image", "input"):
                return attr_name not in ("longdesc", "cite", "data-href", "formaction")
            extension = self._file_extension(urlparse(url).path)
            return attr_name in self._LAZY_IMAGE_ATTRS and extension not in ("", ".css")

        # The two passes below rewrite URLs left in any attribute. Whatever
        # they point at locally has to be downloaded too, except navigation
        # (<a>, <form>, <base>, <link>), which the passes above handle.
        def show_without_script(img, attr_name, url):
            """Give a picture that only a script shows a src of its own, once its file is saved."""
            value, src = _attr_text(img, attr_name), _attr_text(img, "src").strip()
            mark = self._MARKED.fullmatch(value)
            if (
                self._marks is None
                or self._REMOTE_REFERENCE.match(value)  # it stays at its host
                or (src and not src.lower().startswith(("data:", "about:", "#")))
                or _attr_text(img, "srcset")
                or any(name.startswith(self._MARK) for name in img.attrs)
            ):
                return
            if img.has_attr("src"):
                img["src"] = self._mark(url, _attr_text(img, "src"), self._marks[int(mark[2])][2] if mark else value)
            else:
                # Until then it repeats the attribute, which changes nothing.
                img[self._mark(url, attr_name, "src")] = value
            del img["crossorigin"]

        def rewrite_attr_url(element, attr_name, attr_value):
            # Extract original URL if it's a wayback path
            original = self._extract_original_url_from_path(attr_value)
            if original:
                attr_value = original

            # Normalize and convert to relative path if internal or Squarespace CDN
            normalized = self._normalize_url(attr_value, base_url)
            is_sqcdn_norm = self._is_squarespace_cdn(normalized)
            if not (self._is_internal_url(normalized) or is_sqcdn_norm):
                if shows_image(element, attr_name, normalized):
                    element[attr_name] = self._external_image(normalized, attr_value, page_url, links_to_follow)
                    if element.name == "img" and attr_name in self._LAZY_SRC_ATTRS:
                        show_without_script(element, attr_name, normalized)
                    return
                # Another site's file: its own address, not the Wayback one
                if original:
                    element[attr_name] = attr_value
                return
            # Normalizing drops the fragment (#team, a sprite's #icon); the
            # attribute keeps it.
            fragment = self._fragment_of(attr_value)
            kind = "image" if attr_name == "poster" or element.name in ("img", "image", "input") else "asset"
            if element.name in ("video", "audio", "track", "source", "embed", "object", "param") and attr_name in (
                "src",
                "data",
                "value",
            ):
                kind = "media"
            element[attr_name] = self._page_link(normalized, kind, page_url, fragment)
            if element.name == "img" and attr_name in self._LAZY_SRC_ATTRS:
                show_without_script(element, attr_name, normalized)
            # A form cannot work in a copy: its target is rewritten and not fetched.
            if (
                element.name not in ("form", "base", "link")
                and (element.name, attr_name) not in (("a", "href"), ("area", "href"))
                and attr_name != "formaction"
            ):
                links_to_follow.append(attr_value)

        # The attributes that load or link, then any remaining domain reference
        # in the others, each once: a second look would resolve the local path
        # the first one wrote. The text of the page is never touched.
        # The page's host, not the <base> one: a base on another host would
        # otherwise stop this pass from seeing the site's own URLs.
        base_domain = urlparse(page_url).netloc.lower().removeprefix("www.")

        for element in soup.find_all(True):  # All elements
            for attr_name, attr_value in list(element.attrs.items()):
                if not isinstance(attr_value, str) or attr_name in self._SRCSET_ATTRS:
                    continue
                attr_value = attr_value.strip()
                # A lazy-loading script copies data-bg="url(...)" into the style.
                if attr_name.startswith("data-") and attr_value.lower().startswith("url("):
                    self._queue_css_urls(attr_value, base_url, links_to_follow)
                    element[attr_name] = self._marks_in_attribute(
                        self._rewrite_css_urls(attr_value, base_url, page_url)
                    )
                    continue
                if self._names_something_to_load(element, attr_name, attr_value):
                    rewrite_attr_url(element, attr_name, attr_value)
                    continue
                if (element.name, attr_name) in self._SETTLED_ATTRS or not self._is_single_url_attr(
                    attr_name, attr_value
                ):
                    continue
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
                    or (("xn--" in base_domain or not base_domain.isascii()) and self._is_internal_url(attr_value))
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

    # A reference with a scheme or a host. In a finished page any other names a saved file.
    _REMOTE_REFERENCE = re.compile(r"\s*(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)

    def _fit_tags_to_local_files(self, soup: BeautifulSoup) -> None:
        """Take off what a tag says about the original file and the saved one does not meet.

        From file:// a browser refuses every crossorigin request. integrity is
        the hash of the bytes before their links were rewritten, and scripts
        and stylesheets are saved as UTF-8 whatever charset they had.
        """
        # lxml nests consecutive <source> tags. Associate each with its
        # media element once, even if a page nests many videos.
        media: dict[int, list[Tag]] = {}
        for tag in soup.find_all(["audio", "video", "source"]):
            if tag.name != "source":
                media[id(tag)] = []
            elif id(tag.parent) in media:
                media[id(tag)] = media[id(tag.parent)]
                media[id(tag)].append(tag)
        for element in soup.find_all(["script", "link", "img", "audio", "video"]):
            sources = [element, *media.get(id(element), ())]

            references = [
                ref for tag in sources for name in ("src", "href", "srcset") if (ref := _attr_text(tag, name))
            ]
            if not references or any(self._REMOTE_REFERENCE.match(ref) for ref in references):
                continue
            waiting = self._MARKED.fullmatch(_attr_text(element, "href")) if element.name == "link" else None
            if waiting and self._marks:
                # True again if the file does not come: then the address stays.
                url = self._marks[int(waiting[2])][0]
                for name in ("crossorigin", "integrity"):
                    if element.has_attr(name):
                        element[self._mark(url, name, "data-" + name)] = _attr_text(element, name)
                        del element[name]
                if element.has_attr("charset"):
                    element["charset"] = self._mark(url, _attr_text(element, "charset"), "utf-8")
                continue
            del element["crossorigin"], element["integrity"]
            if element.name in ("script", "link") and element.has_attr("charset"):
                element["charset"] = "utf-8"

    @staticmethod
    def _declare_utf8(soup: BeautifulSoup) -> None:
        """Say that the page is UTF-8 when it names no charset; bs4 corrects one that is there."""
        for meta in soup.find_all("meta"):
            if meta.get("charset"):
                return
            content = _attr_text(meta, "content")
            if _attr_text(
                meta, "http-equiv"
            ).strip().lower() == "content-type" and "charset=" in content.lower().replace(" ", ""):
                # The one spelling that browsers read and bs4 does not.
                fixed = re.sub(r"charset\s+=[^;]*", "charset=utf-8", content, flags=re.I)
                if fixed != content:
                    meta["content"] = fixed
                return
        if soup.html is None:
            return
        if soup.head is None:
            soup.html.insert(0, soup.new_tag("head"))
        assert soup.head is not None
        soup.head.insert(0, soup.new_tag("meta", charset="utf-8"))

    # Browsers show the text of these as it stands, so an entity in it would show.
    _HTML_FORMATTER = HTMLFormatter(
        entity_substitution=EntitySubstitution.substitute_xml,
        cdata_containing_tags={"script", "style", "xmp", "noframes", "noembed", "plaintext"},
    )

    # minify-html calls itself for every level, and past some 10,000 of them the
    # process dies. Browsers stop nesting at 512.
    MAX_MINIFIED_DEPTH = 512

    @staticmethod
    def _is_nested_deeper_than(soup: BeautifulSoup, limit: int) -> bool:
        depth: dict[int, int] = {}
        for tag in soup.find_all(True):
            depth[id(tag)] = level = depth.get(id(tag.parent), 0) + 1
            # The tags in these are text for bs4, but not for every parser.
            if tag.name in ("xmp", "noframes", "noembed", "plaintext"):
                level += tag.get_text().count("<")
            if level > limit:
                return True
        return False

    def _process_html(self, html: str, base_url: str) -> tuple[str, list[str]]:
        """Process HTML content and extract links."""
        page_url = base_url  # what the links are relative to; a <base href> or a redirect changes base_url only
        # An XML declaration would name the old charset, and lxml makes a comment
        # of it. UTF-8 needs none.
        html = re.sub(r"\A\s*<\?xml\s[^>]*>", "", html)
        soup = BeautifulSoup(html, "lxml", element_classes={Tag: _PageTag})
        # A block in <head> makes lxml open an implicit body and discard
        # the explicit one's attributes. Read the opening tag as markup so
        # strings in scripts and comments cannot supply attributes.
        if soup.body is not None and not soup.body.attrs and re.search(r"<body\s+[^>\s]", html, re.I):
            explicit = BeautifulSoup(html, "html.parser").body
            if explicit is not None:
                soup.body.attrs.update(explicit.attrs)
        links_to_follow: list[str] = []

        # <base href> changes what relative references resolve against, so
        # resolve against it. The links written below are relative to the
        # page's own file, and a base left in the output would re-base them.
        # The first one counts. A redirect has the same effect.
        base_url = self._answering_url(page_url)
        if base_url != page_url and not self._is_internal_url(base_url):
            self._warn(f"The capture redirects to another site: {base_url}")
        document_url = base_url
        removed: list[PageElement] = []
        for number, base_tag in enumerate(soup.find_all("base", href=True)):
            # Every relative link grows by the length of the base, so a long one
            # multiplies the page in memory. No real address is that long.
            if number == 0 and len(_attr_text(base_tag, "href")) <= self.MAX_BASE_LENGTH:
                named = self._normalize_url(_attr_text(base_tag, "href"), base_url)
                base_url = base_url if _is_malformed(named) else named
            del base_tag["href"]
            if not base_tag.attrs:
                removed.append(base_tag)
        _drop(removed)
        # Read before the script that names it is removed.
        captures = {self.original_timestamp, *self._SERVED_CAPTURE.findall(html)}
        # First, while "/_static/js/wombat.js" is not yet an address on the site.
        self._remove_wayback_additions(soup)
        self._page_empty = self._shows_nothing(soup)
        if base_url != page_url:
            self._resolve_against_base(soup, base_url)
        if base_url != document_url and base_url != self._normalize_url(document_url, document_url):
            # A lone "#" is a button for some script, not a link.
            for link in soup.find_all(["a", "area"], href=re.compile(r"^\s*#[^\s]")):
                link["href"] = urljoin(base_url, _attr_text(link, "href").strip())

        # The order counts. The first pass to name an extensionless URL fixes its extension for the run
        # (_place_in_output), and a later pass sees what the earlier ones wrote.
        self._add_static_stub(soup)
        self._clean_comments(soup, page_url, base_url, links_to_follow)
        self._remove_unwanted(soup)
        # Last in the queue: of two addresses stored as one file, the page shows the one its tags name.
        named_in_scripts: list[str] = []
        self._queue_images_named_in_scripts(soup, base_url, named_in_scripts)
        self._rewrite_inline_scripts(soup, page_url, base_url, captures, named_in_scripts)
        self._rewrite_frames(soup, page_url, base_url, links_to_follow)
        self._rewrite_anchors(soup, page_url, base_url, links_to_follow)
        self._rewrite_meta_refresh(soup, page_url, base_url, links_to_follow)
        self._rewrite_images(soup, page_url, base_url, links_to_follow)
        self._rewrite_backgrounds(soup, page_url, base_url, links_to_follow)
        self._rewrite_srcsets(soup, page_url, base_url, links_to_follow)
        self._rewrite_stylesheet_links(soup, page_url, base_url, links_to_follow)
        self._rewrite_script_sources(soup, page_url, base_url, links_to_follow)
        self._rewrite_svg_uses(soup, page_url, base_url, links_to_follow)
        self._rewrite_other_links(soup, page_url, base_url, links_to_follow)
        self._rewrite_style_attributes(soup, page_url, base_url, links_to_follow)
        self._rewrite_style_blocks(soup, page_url, base_url, links_to_follow)
        self._rewrite_remaining_attributes(soup, page_url, base_url, links_to_follow)
        links_to_follow += named_in_scripts
        self._fit_tags_to_local_files(soup)
        self._declare_utf8(soup)

        # Get processed HTML
        processed_html = soup.decode(formatter=self._HTML_FORMATTER)
        if self.config.optimize_html and self._is_nested_deeper_than(soup, self.MAX_MINIFIED_DEPTH):
            self._warn("Page not minified: its tags are nested too deeply")
        else:
            processed_html = self._optimize_html(processed_html)

        # Every append above records the reference as written, which may be
        # relative to this page. Resolve them here, in one place, so the
        # queue only ever holds absolute URLs.
        crawl_urls = dict.fromkeys(self._crawl_url(link_url, base_url) for link_url in links_to_follow)

        return processed_html, [url for url in crawl_urls if url]
