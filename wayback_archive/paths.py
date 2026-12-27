"""Where a URL is stored under OUTPUT_DIR, and the links that point there."""

import hashlib
import os
import posixpath
import re
import sys
import unicodedata
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode

from wayback_archive.address import urlparse
from wayback_archive.urls import UrlRules, _host_matches


class UnsafeOutputPathError(ValueError):
    """Raised when a downloaded URL would be written outside OUTPUT_DIR."""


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


class OutputPaths(UrlRules):
    """URL to local file, and local file to relative link.

    Looking a path up can fix its extension for the whole run (_place_in_output).
    """

    # Extension to give a URL that carries none, chosen by how it was
    # referenced. A stylesheet or a script has to land on the right extension
    # or a web server sends the wrong Content-Type and the browser refuses
    # the file. Anything else is .html, until the answer turns out to be a picture.
    EXTENSION_FOR_KIND = {
        "stylesheet": ".css",
        "script": ".js",
    }
    DEFAULT_EXTENSION = ".html"
    # Browsers show no SVG that is called .html, and no viewer opens a PNG of that name.
    PICTURE_EXTENSIONS = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "image/avif": ".avif",
        "image/bmp": ".bmp",
        "image/x-icon": ".ico",
        "image/svg+xml": ".svg",
    }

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
        # A drive letter or UNC prefix would make the later join absolute on Windows. Neither
        # survives: _portable_name replaces the colon and _segments drops the empty names.
        limit = max_name_bytes or self.MAX_NAME_BYTES
        return "/".join(self._portable_name(segment, limit) for segment in self._segments(path))

    def _segments(self, path: str) -> list[str]:
        """The names in a path, its empty and dot segments resolved."""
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

            segments.append(segment)

        return segments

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
        name with a leading dot gets "_" before it (except .well-known; the
        dot stays, or .a.png and _a.png would be one file), and a name over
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
            name = "_" + name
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

    def _name_key(self, file: Path | str) -> str:
        """The key of a file in _names: Photo.jpg and photo.jpg are one file on many disks."""
        folder = str(Path(self.config.output_dir))
        root = 0 if folder == "." else len(folder)  # Path leaves "./" out
        # Each name alone: _fold_name reads the start only.
        return str(file)[:root] + os.sep.join(map(_fold_name, str(file)[root:].split(os.sep)))

    def _own_name(self, file: Path, address: str) -> Path:
        """The file for an address: this one, unless another address had it first.

        /story and /story.html, or /a%3Fb.png and /a_b.png, get the same name
        from the rules above, and /A.png has that of /a.png on many disks. The
        first one keeps it and the other gets a hash.
        """
        # 1.7.0 kept the first letter as it was with -o ".", and its pages have links to that name.
        folder, name = str(Path(self.config.output_dir)), str(file)
        if folder == "." and self._names.get(name[:1] + self._name_key(name[1:])) == address:
            return file
        stem, extension = posixpath.splitext(file.name)
        digest = hashlib.sha1(address.encode("utf-8", "surrogatepass"))
        while self._names.setdefault(self._name_key(file), address) != address:
            file = file.with_name(f"{stem}~{digest.hexdigest()[:8]}{extension}")
            digest.update(b"~")  # that name can be taken too: a site may have such a file
        return file

    def _place_in_output(
        self, path: str, kind: str | None, default_extension: str, address: str, wiki_page: bool = False
    ) -> Path:
        """
        Resolve a URL-derived path inside output_dir, naming it by its kind.

        A path that ends in no file type gets an extension chosen by how the
        URL was first referenced, and that choice is remembered: the download
        loop resolves the same URL again with no context, and both answers
        have to name the same file.

        Args:
            path: Relative path derived from the URL.
            kind: How the URL was referenced, or None where not known.
            default_extension: Used when the kind says nothing - ".html" for
                site paths, "" for CDN paths that are stored verbatim.
            address: What tells this URL from others, however it is written.
            wiki_page: The name ends in a file type, but is that of a page.

        Returns:
            A path inside output_dir.
        """
        if os.path.splitext(path)[1].lower() in self.FILE_EXTENSIONS and not wiki_page:
            resolved = self._own_name(self._resolve_output_path(path), address)
            if ";" in path and kind in self.EXTENSION_FOR_KIND:
                # The checks on the URL's own path see no file type in /x;a.css.
                self._kind_by_path[str(resolved)] = kind
            return resolved

        # "asset" says nothing about the file (a preload, a data-* attribute), so
        # it leaves the choice to a later reference that knows.
        if kind in self.PICTURE_EXTENSIONS:
            # What the answer was. A link to a "page" is written already, and stays right.
            if default_extension and self._path_kinds.get(path, "image") == "image":
                self._path_kinds[path] = kind
        elif kind and kind != "asset" and path not in self._path_kinds:
            self._path_kinds[path] = kind
        resolved_kind = self._path_kinds.get(path, "")
        extension = self.EXTENSION_FOR_KIND.get(resolved_kind, default_extension)
        if resolved_kind in self.PICTURE_EXTENSIONS:
            extension, resolved_kind = self.PICTURE_EXTENSIONS[resolved_kind], "image"

        if extension and path.lower().endswith(extension):
            pass  # MediaWiki:Common.css, used as a stylesheet
        elif extension:
            directory = os.path.dirname(path)
            base = os.path.basename(path) or "index"
            path = os.path.join(directory, base + extension) if directory else base + extension
        elif path.endswith("/"):
            # A folder of a CDN. Stored as a file called "dir", it would keep
            # every file below dir/ from being stored.
            path += "index.html"

        resolved = self._own_name(self._resolve_output_path(path), address)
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
        # No system opens a longer path, and realpath takes quadratic time.
        if len(str(path)) > 32768:
            raise UnsafeOutputPathError("path too long")
        root = os.path.realpath(self.config.output_dir)
        real = os.path.realpath(path)
        if not real.startswith(root + os.sep):
            raise UnsafeOutputPathError(f"refusing to write outside output directory: {path}")
        # Only a link leads there: no other name that we make starts with a dot.
        if any(
            part.startswith(".") and _fold_name(part) != ".well-known"
            for part in real[len(root) + 1 :].split(os.sep)[:-1]
        ):
            raise UnsafeOutputPathError(f"refusing to write into a hidden folder: {path}")

    @staticmethod
    def _decode_path(path: str) -> str:
        """A URL path without its percent escapes. A part that is not UTF-8 (/%E9.html,
        from an old Latin-1 or Cyrillic site) keeps them: decoded, every such
        byte would be the same U+FFFD, and different pages one file."""

        def decode(part: str) -> str:
            try:
                return unquote(part, errors="strict")
            except UnicodeDecodeError:
                return re.sub(r"%[0-9a-f]{2}", lambda m: m.group().upper(), part, flags=re.IGNORECASE)

        return "/".join(decode(part) for part in path.split("/"))

    def _address_of(self, path: str) -> str:
        """A URL path in one spelling, to tell addresses apart: an escaped "/", "\\"
        or "%" is a character of a name and stays escaped."""

        def spell(part: str) -> str:
            decoded = self._decode_path(part)
            try:
                unquote(part, errors="strict")
            except UnicodeDecodeError:
                return decoded
            return re.sub(r"[%/\\]", lambda m: f"%{ord(m.group()):02X}", decoded)

        return "/".join(self._segments("/".join(map(spell, self._PATH_SEPARATORS.split(path)))))

    # A session number that Java servers add to every link; it names no file.
    _SESSION_PARAMETER = re.compile(r"(?:^|;)jsessionid=[^;]*", re.IGNORECASE)

    def _path_and_params(self, parsed) -> tuple[str, str]:
        """The URL path to name a file by, and what follows ";" after its last name.

        That is part of the name when a file type follows (/a;1.html), else it
        picks the content as a query does (/a.jpg;w=100)."""
        path, params = parsed.path, self._SESSION_PARAMETER.sub("", parsed.params).strip(";")
        if params and self._file_extension(f"{path};{params}"):
            return f"{path};{params}", ""
        return path, params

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
            stem = "icon" if parsed.path == "/icon" else "css"
            address = f"//fonts.googleapis.com{parsed.path}?{parsed.query}"
            return self._place_in_output(f"fonts.googleapis.com/{stem}-{query_hash}.css", kind, "", address)

        # Special handling for Google Fonts - preserve domain structure
        if _host_matches(url, self.GOOGLE_FONT_HOSTS):
            # For Google Fonts, preserve the full domain and path structure
            # e.g., fonts.googleapis.com/css-abc123.css or fonts.gstatic.com/s/montserrat/v29/file.woff2
            # Default to no extension: these paths are stored verbatim, and
            # only a known stylesheet or script earns one.
            return self._place_in_output(*self._cdn_path(parsed, kind))

        # Special handling for Squarespace CDN - preserve domain structure
        # This prevents CDN root URLs from overwriting index.html
        if self._is_squarespace_cdn(url):
            return self._place_in_output(*self._cdn_path(parsed, kind))

        # A file of another host. An address without a file type gets .html like
        # one of the site: a web server must not run a saved photo.php.
        host = self._other_host(url)
        if host:
            path, kind, _, address = self._cdn_path(parsed._replace(netloc=host), kind, index="index")
            return self._place_in_output(path, kind, self.DEFAULT_EXTENSION, address)

        url_path, params = self._path_and_params(parsed)
        path = self._decode_path(url_path)
        address = self._address_of(url_path)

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
            path = posixpath.join(path, "index")
            address = posixpath.join(address, "index.html")

        plain = path
        path = self._with_query_suffix(path, parsed.query, kind, params)
        if path != plain:
            address += "?" + self._query_hash(path)

        # <link rel="stylesheet" href="#"> is a mistake in a template: it must
        # not rename the page at that address.
        if kind in self.EXTENSION_FOR_KIND and self._is_saved_page(path):
            kind = "page"

        # A path with no extension is treated as a page unless the reference
        # said otherwise.
        return self._place_in_output(path, kind, self.DEFAULT_EXTENSION, address, self._names_wiki_page(parsed.path))

    def _is_saved_page(self, path: str) -> bool:
        return str(self._resolve_output_path(path + ".html")) in self.config.visited_urls

    def _cdn_path(self, parsed, kind: str | None, index: str = "index.html") -> tuple[str, str | None, str, str]:
        """Where a CDN file goes, for _place_in_output: always inside the folder named after its host.

        The URL path is made safe on its own, before the host goes in front:
        together, a "%2f..%2f.." in it climbed out of the host's folder. A
        path with nothing left is called index. The query names the file as
        anywhere else: ?format=100w and ?format=800w are two images.
        """
        url_path, params = self._path_and_params(parsed)
        path = self._decode_path(url_path)
        # No length limit here: _resolve_output_path shortens the final name.
        safe = self._sanitize_output_relpath(path, sys.maxsize)
        if not safe:
            name = index
        elif not path.endswith("/"):
            name = safe
        else:
            name = safe + (f"/{index}" if parsed.query or params else "/")
        address = self._address_of(url_path)
        if not safe or path.endswith("/"):
            address = posixpath.join(address, "index.html")
        plain = f"{parsed.netloc}/{name}"
        stored = self._with_query_suffix(plain, parsed.query, kind, params)
        # "//" keeps it apart from a folder of the site that has the host's name.
        address = f"//{parsed.netloc}/{address}" + ("?" + self._query_hash(stored) if stored != plain else "")
        return stored, kind, "", address

    # Query keys that only defeat caches, for a file (image, stylesheet,
    # script...): with no other key it is the same file as without the query.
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

    # The same for a page, where t, v or h can name a topic: viewtopic.php?t=12.
    PAGE_CACHE_BUSTER_KEYS = frozenset({"_", "nocache", "cachebuster"})

    def _with_query_suffix(self, path: str, query: str, kind: str | None = None, params: str = "") -> str:
        """
        Name the file of a URL whose query picks the content.

        /page?id=1 and /page?id=2 are different pages, so each gets its own
        file, page__q<hash>.html, with the hash taken over the query's
        key=value pairs sorted, so their order does not matter. Cache-buster
        keys are left out of the hash, and a query of nothing else keeps the
        plain name: style.css?ver=5 is style.css.

        Args:
            path: The relative path the URL maps to.
            query: The URL's raw query string.
            kind: How the URL was referenced, or None where not known.
            params: What follows ";" after the last name of the URL's path.

        Returns:
            path, with "__q<10 hex>" before the file's extension when the
            query matters.
        """
        # Bytes that are not UTF-8 stay themselves (?q=%E9 and ?q=%E8 differ).
        pairs = sorted(parse_qsl(query, keep_blank_values=True, errors="surrogateescape"))
        # The session number that phpBB adds to its links; it picks no content.
        pairs = [(key, value) for key, value in pairs if key != "sid" or not re.fullmatch(r"[0-9a-f]{32}", value)]
        as_file = self._suffixed(path, pairs, self.CACHE_BUSTER_KEYS, params)
        extension = posixpath.splitext(path)[1].lower()
        if extension in self.FILE_EXTENSIONS and extension not in (".html", ".htm"):
            return as_file
        as_page = self._suffixed(path, pairs, self.PAGE_CACHE_BUSTER_KEYS, params)
        # The path does not tell which it is; the first reference did, and
        # _place_in_output remembers it under the name chosen here.
        known = self._path_kinds.get(as_page) or kind or self._path_kinds.get(as_file)
        if known not in self.EXTENSION_FOR_KIND:
            return as_page
        if kind in self.EXTENSION_FOR_KIND and as_page != as_file and not self._is_saved_page(as_page):
            # A page can link this very address later, and must not rename the file.
            self._path_kinds.setdefault(as_page, known)
        return as_file

    @staticmethod
    def _suffixed(path: str, pairs: list[tuple[str, str]], ignored: frozenset[str], params: str) -> str:
        """path with the hash of the pairs whose key is not ignored, and of params."""
        pairs = [pair for pair in pairs if pair[0].lower() not in ignored]
        if params:
            pairs.append((";", params))
        if not pairs:
            return path
        digest = hashlib.sha1(urlencode(pairs, errors="surrogateescape").encode("utf-8")).hexdigest()[:10]
        directory, name = posixpath.split(path)
        stem, ext = posixpath.splitext(name)
        return posixpath.join(directory, f"{stem}__q{digest}{ext}")

    @staticmethod
    def _query_hash(path: str) -> str:
        """The hash _suffixed put at the end of a name."""
        return posixpath.splitext(path)[0][-10:]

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

    def _get_relative_link_path(self, url: str, kind: str, from_url: str) -> str:
        """
        Get the link to write for a URL, relative to the page that carries it.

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
            from_url: The URL of the page or stylesheet the link is written
                in. Not its <base href>. With "" the link starts at the root
                of the copy.
        """
        parsed = urlparse(url)

        # The link keeps its query and fragment, though a query that matters is
        # also in the name of the file (__q<hash>). Not for a Google Fonts
        # stylesheet, whose name says it all.
        suffix = ""
        if parsed.query and not self._is_google_fonts_css(url):
            suffix += "?" + parsed.query
        if parsed.fragment:
            suffix += "#" + parsed.fragment

        path = self._output_relative_url(self._get_local_path(url, kind))

        # Hop from the directory holding the page that carries the link.
        if from_url:
            path = posixpath.relpath(path, self._folder_of(from_url))

        return self._encode_link_path(path) + suffix

    def _folder_of(self, page_url: str) -> str:
        """The folder a page is stored in, as _output_relative_url writes it."""
        output_dir = self.config.output_dir
        if self._linking_dir is None or self._linking_dir[:2] != (output_dir, page_url):
            folder = self._output_relative_url(self._get_local_path(page_url).parent)
            self._linking_dir = (output_dir, page_url, folder)
        return self._linking_dir[2]

    def _tracking_key(self, url: str) -> str:
        """The visited/queued key for a URL: the file it is stored as."""
        try:
            return str(self._get_local_path(url))
        except UnsafeOutputPathError:
            return url
