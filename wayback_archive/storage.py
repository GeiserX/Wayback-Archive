"""Writing files whole, and the state file that lets a run resume."""

import errno
import os
import re
import shlex
import sys
from array import array
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from wayback_archive.address import urlparse
from wayback_archive.base import SettingsError
from wayback_archive.config import Config
from wayback_archive.paths import OutputPaths, _fold_name
from wayback_archive.terminal import print


class _StorageUnavailable(OSError):
    """The output disk cannot take more writes, regardless of the file name."""


def _check_storage(error: BaseException) -> None:
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EROFS, getattr(errno, "EDQUOT", -1)):
        raise _StorageUnavailable(error.errno, error.strerror, error.filename) from error


class Storage(OutputPaths):
    """Files written to OUTPUT_DIR. The state file's format is a contract with older runs."""

    STATE_FILE = ".wayback-archive-state.json"
    FAILED_FILE = ".wayback-archive-failed.txt"

    def _write_file(self, path: Path, data: bytes | str, encoding: str | None = None) -> None:
        """Write a file so that it is either complete or absent.

        The bytes go to a temporary file in the same directory, which then
        replaces the target in one step: a run killed mid-write leaves no
        truncated file that a resumed run would take for a finished one.
        """
        if isinstance(data, str):
            data = data.encode(encoding or "utf-8", errors="replace")
        tmp = path.parent / f".wayback-archive-{os.getpid()}.part"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException as error:
            try:
                tmp.unlink(missing_ok=True)
            finally:
                _check_storage(error)
            raise

    def _state_path(self) -> Path:
        return Path(self.config.output_dir) / self.STATE_FILE

    def _is_own_file(self, path: Path) -> bool:
        """True when a stored path is, or lies in a folder named as, one of the
        tool's own files: the resume state, which would then resume a crawl
        the archive wrote, or a temporary .part file, which the next run
        deletes. Compared as a case-insensitive disk does."""
        names = [_fold_name(part) for part in self._output_parts(path)]
        if names[0] == self.FAILED_FILE:
            return True
        return names[0] == self.STATE_FILE or any(
            name.startswith(".wayback-archive-") and name.endswith(".part") for name in names
        )

    def _may_rewrite(self, path: Path) -> bool:
        """True for a file of this crawl that is still as a crawl stores one.

        The progress file names files to write a second time, and it can come from
        somebody else, in a cloned folder for example: it must not lead to .git/config,
        nor through a link in the folder.
        """
        parts = self._output_parts(path)
        name = "/".join(parts)
        return (
            bool(parts)
            and str(path) in self.config.visited_urls
            and name == self._sanitize_output_relpath(name, sys.maxsize)
            and _fold_name(parts[-1]) != "head"
            and not self._is_own_file(path)
            and os.path.realpath(path) == os.path.join(os.path.realpath(self.config.output_dir), *parts)
            and os.path.isfile(path)
        )

    def _state_key_out(self, key: str) -> str:
        """A visited key as the state file stores it: relative to output_dir,
        so the same folder named another way still resumes."""
        if key.startswith(("http://", "https://")):
            return key
        # Every key is built from output_dir, so its prefix is all there is to
        # cut; relpath is ten times slower. It stays for a key from an edited
        # state file.
        root = str(Path(self.config.output_dir)) + os.sep
        if key.startswith(root) and ".." not in key:
            return key[len(root) :].replace(os.sep, "/")
        return Path(os.path.relpath(key, self.config.output_dir)).as_posix()

    def _state_key_in(self, key: str) -> str:
        if key.startswith(("http://", "https://")):
            return key
        return str(Path(self.config.output_dir) / key)

    def _resume_options(self) -> dict:
        """Only settings that change what is saved or which pages are followed."""
        options = {
            name: getattr(self.config, name)
            for name, _, _ in self.config.BOOL_OPTIONS
            if name not in ("fresh", "quiet")
        }
        return {**options, "timestamp": self.config.timestamp, "exclude": self.config.exclude}

    def _check_resume_options(self, saved: dict) -> None:
        changed = []
        for name, value in self._resume_options().items():
            if name not in saved or saved[name] == value:
                continue
            flag = name.replace("_", "-")
            original = saved[name]
            if isinstance(original, bool):
                changed.append(f"--{flag}" if original else f"--no-{flag}")
            else:
                values = original if isinstance(original, list) else [original] if original else []
                if values:
                    changed.append(" ".join(f"--{flag}={shlex.quote(str(value))}" for value in values))
                elif name.upper() in self.config.from_environment:
                    changed.append(f"no {name.upper()} in the environment or .env")
                else:
                    changed.append(f"no --{flag}")
        if changed:
            raise SettingsError(
                f"The copy in {self.config.output_dir} was made with other options. To go on with it, set these as "
                f"before: {', '.join(changed)}. To make a copy with the new options, choose a new folder with -o, "
                "or use --fresh to download everything again."
            )

    def _save_state(self, start_url: str, queue, files_downloaded: int, failed_urls: list[str], retry=()) -> None:
        """Record where the crawl is, so an interrupted run can resume."""
        import json

        # Asked for again after the rest: a capture that is damaged for good must not block it.
        unserved = set(self._unserved.values())
        failed_urls = [url for url in failed_urls if url not in self._unserved]
        retry = [*retry, *self._unserved]
        state = {
            "version": 2,
            "complete": False,
            "wayback_url": self.config.wayback_url,
            "options": self._resume_options(),
            "start_url": start_url,
            "original_timestamp": self.original_timestamp,
            "base_url": self.config.base_url,
            "domain": self.config.domain,
            "visited": sorted(self._state_key_out(k) for k in self.config.visited_urls - unserved),
            "queue": [*queue, *self._unserved],
            "files_downloaded": files_downloaded,
            "failed_urls": failed_urls,
            "corrupted_fonts": sorted(self.corrupted_fonts),
            "names": {self._state_key_out(k): v for k, v in self._names.items()},
            "path_kinds": self._path_kinds,
            "kind_by_path": {self._state_key_out(k): v for k, v in self._kind_by_path.items()},
        }
        if failed_urls:
            state["failure_reasons"] = {
                url: self._failure_reasons[url] for url in failed_urls if url in self._failure_reasons
            }
        files = {
            url: self._state_key_out(file)
            for url, file in self.config.downloaded_files.items()
            if url != start_url and url not in self._failure_reasons
        }
        if files:
            state["files"] = files
        if self._start_page and self._start_page != self._tracking_key(start_url):
            state["start_page"] = self._state_key_out(self._start_page)
        if self._scope_url != start_url:
            state["scope_url"] = self._scope_url
        if self._deferred_stylesheets:
            state["deferred_stylesheets"] = self._deferred_stylesheets
        if self._external_links:
            # The address as written, only where it differs from the URL.
            state["external_refs"] = [ref[: 2 + (ref[2] != ref[0])] for ref in self._external_refs]
            state["external_links"] = {
                self._state_key_out(k): (digest, places.tolist())
                for k, (digest, places) in self._external_links.items()
            }
        state["summary"] = self._summary_state()
        if self._incomplete_files:
            state["incomplete_files"] = sorted(self._incomplete_files)
        if retry:
            state["retry_last"] = retry
        if self._charset_hints:
            state["charset_hints"] = {self._state_key_out(k): v for k, v in self._charset_hints.items()}
        # A link in its place is replaced, not followed.
        self._write_file(self._state_path(), json.dumps(state))
        self._progress_saved = True

    def _summary_state(self) -> dict:
        """What the summary of a resumed run needs from this one."""
        return {
            "pages": {self._state_key_out(file): links for file, links in self._pages.items()},
            "script_hosts": sorted(self._script_hosts),
            "frame_hosts": sorted(self._frame_hosts),
            "dates": self._dates,
            "empty_start": self._empty_start,
        }

    def _read_summary_state(
        self, saved: object
    ) -> tuple[dict[str, int], set[str], set[str], tuple[str, str, str] | None, bool]:
        """The same, read back. ValueError when it is damaged."""
        if not isinstance(saved, dict):
            raise ValueError("invalid summary")
        pages, scripts, frames = saved.get("pages", {}), saved.get("script_hosts", []), saved.get("frame_hosts", [])
        dates, empty = saved.get("dates"), saved.get("empty_start", False)
        if (
            not isinstance(pages, dict)
            or not all(type(links) is int and links >= 0 for links in pages.values())
            or not isinstance(scripts, list)
            or not isinstance(frames, list)
            or not all(isinstance(host, str) for host in scripts + frames)
            or not isinstance(empty, bool)
        ):
            raise ValueError("invalid summary")
        pages = {self._state_key_in(file): links for file, links in pages.items()}
        return pages, set(scripts), set(frames), self._read_dates(dates), empty

    @staticmethod
    def _read_dates(dates: object) -> tuple[str, str, str] | None:
        if dates is None:
            return None
        if (
            not isinstance(dates, list)
            or len(dates) != 3
            or not all(isinstance(stamp, str) and re.fullmatch(r"[0-9]{14}", stamp) for stamp in dates[1:])
            or not (dates[0] == "" or isinstance(dates[0], str) and re.fullmatch(r"[0-9]{14}", dates[0]))
        ):
            raise ValueError("invalid dates")
        for stamp in filter(None, dates):
            Config.capture_date(stamp)
        return dates[0], dates[1], dates[2]

    def _has_visible_files(self) -> bool:
        """True when somebody would see a file in the folder. A link to a folder is not followed."""
        folders = [self.config.output_dir]
        while folders:
            try:
                entries = list(os.scandir(folders.pop()))
            except OSError:
                continue  # lost+found on a new disk
            for entry in entries:
                hidden = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 2  # on Windows
                if entry.name.startswith(".") or hidden:
                    continue
                if not entry.is_dir():
                    return True
                if not entry.is_symlink():
                    folders.append(entry.path)
        return False

    @contextmanager
    def _folder_lock(self) -> Iterator[None]:
        """Keep a second run out of the folder.

        The lock is on the folder itself and ends with the process, so a killed run
        leaves none behind. Windows and some network disks have no such lock: there
        the run goes on without.
        """
        handle = None
        try:
            import fcntl

            handle = os.open(self.config.output_dir, os.O_RDONLY)
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(handle or 0)
            raise RuntimeError(
                f"Another run is using the folder {self.config.output_dir}. Wait for it, or choose a new folder with -o"
            ) from None
        except (ImportError, OSError):
            pass
        try:
            yield
        finally:
            if handle is not None:
                os.close(handle)

    @staticmethod
    def _page_address(url: str) -> str:
        """An address without what names no other page: the fragment, a missing "/" after the host."""
        parsed = urlparse(url)
        return parsed._replace(path=parsed.path or "/", fragment="").geturl()

    def _is_same_start(self, state: dict) -> bool:
        """True when a progress file is of the address and the date of this command, however they were typed."""
        try:
            url, stamp = self._read_address(str(state.get("wayback_url")))
            own_url, own_stamp = self._read_address(self.config.wayback_url or "")
            start = self._page_address(str(state.get("start_url")))
        except ValueError:
            return False
        return stamp == own_stamp and self._page_address(url) == self._page_address(own_url) == start

    def _start_file(self) -> Path:
        """The file of the start page: on the host the crawl moved to, if the page redirected."""
        if self._start_page:
            return Path(self._start_page)
        return self._get_local_path(urlparse(self._start_url)._replace(netloc=self.config.domain or "").geturl())

    def _saved_start_page(self) -> Path | None:
        """The start page in the folder, None when it is not there."""
        try:
            file = self._start_file()
            self._require_inside_output(file)
            return file if file.is_file() else None
        except (OSError, ValueError):
            return None

    def _open_folder(self) -> dict | None:
        """The progress to go on from, or of a complete copy; None to start.

        Stops, before anything is asked for or written, at a folder that holds
        something else: this run would write over it.
        """
        import json

        folder, path = self.config.output_dir, self._state_path()
        if self.config.fresh:
            if self._has_visible_files():
                print(f"The files that are in {folder} already stay until this run replaces them", flush=True)
            return None
        advice = (
            "Choose a new folder with -o. Or use --fresh to download into this one: "
            "files with the same name are replaced and the others stay"
        )
        problem = None
        if path.is_file():
            try:
                if path.is_symlink():
                    raise ValueError("it is a link to another file")
                state = json.loads(path.read_text(encoding="utf-8"))
                version, complete = state.get("version"), state.get("complete")
                if version not in (1, 2) or not isinstance(complete, bool):
                    raise ValueError("not a resumable state")
                if not self._is_same_start(state):
                    if self._has_visible_files():
                        kind = "a complete" if complete else "an unfinished"
                        raise SettingsError(
                            f"The folder {folder} holds {kind} copy of {state.get('wayback_url')}. {advice}"
                        )
                    raise ValueError(f"it belongs to a run of {state.get('wayback_url')}")
                if version == 2:
                    if not complete:
                        self._resume(state)
                        return state
                    asked = self.original_timestamp
                    self._read_complete(state)
                    if self._saved_start_page():
                        return state
                    # Nothing of the old copy counts for the new one.
                    self.original_timestamp, self._start_page, self._dates = asked, None, None
                    self._incomplete_files.clear()
                    self._empty_start = False
                    raise ValueError("the start page is gone")
                problem = "made by an older version; this one stores files under other names"
                if self._has_visible_files():
                    raise SettingsError(
                        f"The folder {folder} holds an unfinished copy, {problem}. "
                        "Choose a new folder with -o. The old copy stays as it is"
                    )
            except (OSError, ValueError, AttributeError) as error:
                if self._has_visible_files():
                    raise SettingsError(
                        f"The folder {folder} holds files, and its progress file {path} is of no use: {error}. {advice}"
                    ) from error
                problem = str(error)
        elif self._has_visible_files():
            raise SettingsError(
                f"The folder {folder} already holds files, and nothing in it says what they are. They can be your own, "
                f"or a copy that version 1.6.1 or older finished. They were left as they are. {advice}"
            )
        if problem:
            print(f"Ignoring {path}: {problem}; starting fresh", flush=True)
        return None

    def _save_complete(self, files_downloaded: int, failed_urls: list[str]) -> None:
        """What a finished copy is: the next run of the same command leaves it alone."""
        import json

        state = {
            "version": 2,
            "complete": True,
            "wayback_url": self.config.wayback_url,
            "options": self._resume_options(),
            "start_url": self._start_url,
            "original_timestamp": self.original_timestamp,
            "start_page": self._state_key_out(str(self._start_file())),
            "dates": self._dates,
            "files_downloaded": files_downloaded,
            "failed": {url: self._failure_reasons.get(url, "") for url in failed_urls},
            "incomplete_files": sorted(self._incomplete_files),
            "empty_start": self._empty_start,
        }
        self._write_file(self._state_path(), json.dumps(state, indent=1))

    def _read_complete(self, state: dict) -> None:
        """Check the record of a finished copy. ValueError when it is damaged."""
        failed, stamp = state.get("failed"), state.get("original_timestamp")
        incomplete = state.get("incomplete_files", [])
        if (
            not isinstance(state.get("options"), dict)
            or not isinstance(state.get("start_page"), str)
            or type(state.get("files_downloaded")) is not int
            or not isinstance(failed, dict)
            or not all(isinstance(reason, str) for reason in failed.values())
            or not isinstance(incomplete, list)
            or not all(isinstance(url, str) for url in incomplete)
            or not isinstance(state.get("empty_start", False), bool)
            or not re.fullmatch(r"\d{1,14}", str(stamp))
        ):
            raise ValueError("not a resumable state")
        dates = self._read_dates(state.get("dates"))
        self._check_resume_options(state["options"])
        self.original_timestamp = str(stamp)
        self._dates = dates
        self._incomplete_files.update(incomplete)
        self._empty_start = state.get("empty_start", False)
        self._start_page = self._state_key_in(state["start_page"])

    def _resume(self, state: dict) -> None:
        """Restore an interrupted run of this same address. ValueError when the file is damaged."""
        import json

        # Read every field before changing anything, so a damaged file is
        # ignored as a whole rather than half applied.
        try:
            # Half of a surrogate pair: no address has one, and none can be asked for.
            json.dumps([state.get("queue"), state.get("visited")], ensure_ascii=False).encode("utf-8")
            for field in ("queue", "visited", "failed_urls", "corrupted_fonts", "retry_last", "incomplete_files"):
                values = state.get(field, [])
                if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                    raise ValueError(f"invalid {field}")
            state.setdefault("failure_reasons", {})
            state.setdefault("deferred_stylesheets", {})
            state.setdefault("names", {})
            for field in ("names", "kind_by_path", "path_kinds", "failure_reasons", "deferred_stylesheets"):
                kinds = state[field]
                if not isinstance(kinds, dict) or not all(isinstance(v, str) for v in kinds.values()):
                    raise ValueError(f"invalid {field}")
            # Every run writes its settings; a file without them is an edited one.
            if not isinstance(state.get("options", {}), dict):
                raise ValueError("invalid options")
            timestamp = state["original_timestamp"]
            if timestamp != self.original_timestamp:
                original_datetime = self._in_archive_time(datetime.strptime(timestamp, "%Y%m%d%H%M%S"))
            base_url, domain = str(state["base_url"]), str(state["domain"])
            visited = [self._state_key_in(k) for k in state["visited"]]
            corrupted_fonts = list(state["corrupted_fonts"])
            path_kinds = dict(state["path_kinds"])
            kind_by_path = {self._state_key_in(k): v for k, v in state["kind_by_path"].items()}
            names = {self._state_key_in(k): v for k, v in state["names"].items()}
            external_refs = {
                (str(url), str(link), str(written[0]) if written else str(url)): n
                for n, (url, link, *written) in enumerate(state.get("external_refs", []))
            }
            "".join(url for url, _, _ in external_refs).encode("utf-8")  # as above
            external_links = {
                self._state_key_in(name): (str(digest), array("Q", places))
                for name, (digest, places) in dict(state.get("external_links", {})).items()
            }
            if len(external_refs) != len(state.get("external_refs", [])):
                raise ValueError("invalid external_refs")
            for _, places in external_links.values():
                end = 0
                for at, size, number in zip(*[iter(places)] * 3, strict=True):
                    if at < end or number >= len(external_refs):
                        raise ValueError("invalid external_links")
                    end = at + size
            charset_hints = {self._state_key_in(k): str(v) for k, v in dict(state.get("charset_hints", {})).items()}
            # The rules a link on a page goes through, so an edited or older
            # state file cannot ask for more than a page can. The start URL is
            # the one of this command, and the crawl knows it as written.
            start_url = state["start_url"]
            queue = [url if url == start_url else self._crawl_url(url, base_url) for url in list(state["queue"])]
            state["queue"] = [url for url in queue if url]
            start_page = self._state_key_in(str(state["start_page"])) if "start_page" in state else None
            files = {
                url: self._state_key_in(str(file))
                for url, file in dict(state.get("files", {})).items()
                if url == self._crawl_url(url, base_url)
            }
            pages, script_hosts, frame_hosts, dates, empty_start = self._read_summary_state(state.get("summary", {}))
            state["failed_urls"] = list(state["failed_urls"])
            state["files_downloaded"] = int(state["files_downloaded"])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
            raise ValueError(f"damaged ({e!r})") from e
        self._check_resume_options(state.get("options", {}))
        if timestamp != self.original_timestamp:
            # The start page had been replaced by the nearest good capture.
            self.original_timestamp = timestamp
            self.original_datetime = original_datetime
        self.config.base_url = base_url
        self.config.domain = domain
        self.config.visited_urls.update(visited)
        self.corrupted_fonts.update(corrupted_fonts)
        self._incomplete_files.update(state.get("incomplete_files", []))
        self._failure_reasons.update(state["failure_reasons"])
        self._deferred_stylesheets.update(state["deferred_stylesheets"])
        self._path_kinds.update(path_kinds)
        self._kind_by_path.update(kind_by_path)
        self._names.update(names)
        self._external_links.update(external_links)
        self._external_refs.update(external_refs)
        self._charset_hints.update(charset_hints)
        self._pages, self._script_hosts, self._frame_hosts = pages, script_hosts, frame_hosts
        self._dates, self._empty_start = dates, empty_start
        self._start_url = start_url
        self._scope_url = str(state.get("scope_url", self._start_url))
        self._start_page = start_page
        self.config.downloaded_files.update(files)
        # Somebody may have deleted files since. The start page is not among them by name.
        start = str(self._start_file())
        if self._name_key(start) in names:
            # On a site that moved it is known by its new address, but asked for by the old one.
            files = {url: file for url, file in files.items() if file != start} | {self._start_url: start}
        gone = {
            url: file for url, file in files.items() if file in self.config.visited_urls and not os.path.isfile(file)
        }
        if gone:
            print(f"Files gone from the folder: {len(gone)}. Asking for them again", flush=True)
            self.config.visited_urls.difference_update(gone.values())
            for file in gone.values():
                self._pages.pop(file, None)
            for url, file in list(self.config.downloaded_files.items()):
                if file in gone.values():
                    del self.config.downloaded_files[url]
            state["files_downloaded"] = max(0, state["files_downloaded"] - len(gone))
            state["queue"] = [*gone, *state["queue"]]
