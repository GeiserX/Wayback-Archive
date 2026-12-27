"""What a run says at its end."""

import os
import time
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from wayback_archive.config import Config
from wayback_archive.paths import UnsafeOutputPathError
from wayback_archive.storage import Storage
from wayback_archive.terminal import _visible, print

MONTHS = "January February March April May June July August September October November December".split()


def _day(stamp: str) -> str:
    """20051231235226 as 31 December 2005, 200512 as December 2005; "" for what is no date."""
    try:
        date = Config.capture_date(stamp)
    except ValueError:
        return ""
    day = f"{date.day} " if len(stamp) > 6 else ""
    month = f"{MONTHS[date.month - 1]} " if len(stamp) > 4 else ""
    return f"{day}{month}{date.year}"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


def _size(size: int) -> str:
    return f"{size / 1024:.1f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"


class Summary(Storage):
    """The lines after the last file, each only when it says something."""

    MAX_FAILED_URLS_SHOWN = 50
    # Set in the Docker image, where a path means nothing outside the container.
    CONTAINER = "WAYBACK_ARCHIVE_CONTAINER"
    CONTAINER_FOLDER = "/output"  # the one that its commands mount

    def _note_saved_date(self, stamp: str, is_start: bool) -> None:
        """Remember from when the start page ("" when nobody noted it), the oldest and the newest file are."""
        if not _day(stamp):
            return
        start, first, last = self._dates or ("", stamp, stamp)
        self._dates = (stamp if is_start else start, min(first, stamp), max(last, stamp))

    def _start_date(self) -> str:
        return self._dates[0] if self._dates else ""

    def _captured(self) -> str:
        """The date of the start page, and the one asked for when that is another day. "" when it is not known."""
        stamp = self._start_date()
        day = _day(stamp)
        # --timestamp 2015 is its first day, and /web/2015/ is any day of that year.
        asked = self._asked_date
        asked = _day(asked + "00000101"[len(asked) :] if asked and self._lookup_start else asked)
        if day and asked and not stamp.startswith(self._asked_date[:8]):
            return f"{day}, the nearest to {asked}"
        return day

    def _open_line(self) -> str:
        entry = self._saved_start_page()
        folder = os.path.abspath(self.config.output_dir)
        if not entry:
            return f"Folder: {folder}"
        path = os.path.abspath(entry)
        if os.getenv(self.CONTAINER):
            mounted = self.CONTAINER_FOLDER
            inside = os.path.relpath(path, mounted if path.startswith(mounted + os.sep) else folder)
            return f"Open: {inside} in the folder that you mounted with -v (in the container: {path})"
        return f"Open: {path}"

    def _saved_line(self, downloaded: int, before: int) -> str:
        if not downloaded:
            return "Saved: nothing yet"
        files = {file for url, file in self.config.downloaded_files.items() if url not in self._failure_reasons}
        sizes: dict[object, int] = {}
        twins = 0  # names that are one file on a disk that ignores case
        for file in files | {str(self._start_file())}:
            try:
                stat = os.stat(file)
            except OSError:
                continue  # deleted since
            same = (stat.st_dev, stat.st_ino) if stat.st_ino else file
            twins += same in sizes
            sizes[same] = stat.st_size
        total = max(1, downloaded - twins)
        pages = min(len(self._pages), total)
        others = total - pages
        parts = [_count(pages, "page")] if pages else []
        if others:
            parts.append(_count(others, "other file" if pages else "file"))
        new = f" ({min(downloaded - before, total)} new in this run)" if before else ""
        return f"Saved: {' and '.join(parts)}, {_size(sum(sizes.values()))}{new}"

    def _complete_title(self) -> str:
        if self.config.single_page:
            return "Complete: the page and its files were saved"
        limited = " that your options allow" if self.config.stay_in_path or self.config.exclude else ""
        return f"Complete: all linked pages and files{limited} were saved"

    @staticmethod
    def _ended_line() -> str:
        return f"Ended: {datetime.now():%Y-%m-%d %H:%M} {time.strftime('%z')}"

    def _finished_title(self, failed: int) -> str:
        """What a finished run did not get, "" when it got everything."""
        incomplete = len(self._incomplete_files)
        parts = [f"{_count(failed, 'file')} failed"] if failed else []
        if incomplete:
            parts.append(f"{_count(incomplete, 'file')} {'is' if incomplete == 1 else 'are'} incomplete")
        if self._empty_start:
            parts.append("the start page is empty")
        return f"finished, but {' and '.join(parts)}" if parts else ""

    def _empty_lines(self) -> list[str]:
        if not self._empty_start:
            return []
        return [
            f"Empty: this capture has no visible content. Save {self._start_url} with another --timestamp "
            f"in a new folder. Its dates are listed at https://web.archive.org/web/*/{self._start_url}"
        ]

    def _incomplete_lines(self) -> list[str]:
        if not self._incomplete_files:
            return []
        return [
            f"Incomplete files: {len(self._incomplete_files)} (the part that could be read was saved)",
            *(f"  {url}" for url in sorted(self._incomplete_files)[: self.MAX_FAILED_URLS_SHOWN]),
        ]

    def _online_line(self) -> str | None:
        """The hosts that the saved pages still need, three of them by name."""
        hosts = sorted(self._script_hosts | self._frame_hosts)
        if not hosts:
            return None
        kinds = [kind for kind, of in (("scripts", self._script_hosts), ("frames", self._frame_hosts)) if of]
        names = ", ".join(hosts[:3])
        if len(hosts) > 3:
            names += f" and {_count(len(hosts) - 3, 'other site')}"
        return f"Online only: {' and '.join(kinds)} of {names}. Parts of the pages may not work offline"

    def _links_line(self) -> str | None:
        links = sum(self._pages.values())
        if not links:
            return None
        if self.config.remove_external_links_remove_anchors:
            return f"Links to other sites: {links} removed"
        return (
            f"Links to other sites: {links} turned into text. "
            "To keep them, make a new copy with --no-remove-external-links-keep-anchors"
        )

    def _print_summary(
        self,
        title: str,
        downloaded: int,
        failed_urls: list[str],
        notes: Iterable[str] = (),
        before: int = 0,
        error: bool = False,
    ) -> None:
        """before is how many files an earlier run had saved. After an error the command prints the time."""
        lines = [f"\n{'=' * 70}", title, "=" * 70, f"Site: {self._start_url}"]
        if downloaded and (captured := self._captured()):
            _, first, last = self._dates or ("", "", "")
            if _day(first) != _day(last):
                captured += f". The files are from {_day(first)} to {_day(last)}"
            lines.append(f"Captured: {captured}")
        lines += [self._saved_line(downloaded, before), f"Files failed: {len(failed_urls)}", *notes]
        lines += [*self._incomplete_lines(), *self._empty_lines()]
        if self.corrupted_fonts:
            lines.append(f"Corrupted fonts detected and removed: {len(self.corrupted_fonts)}")
        if online := self._online_line():
            lines.append(online)
        if links := self._links_line():
            lines.append(links)
        if self.config.quiet and not error:  # for the log of a scheduled run
            lines.append(self._ended_line())
        if downloaded:
            lines.append(self._open_line())
        for line in lines:
            print(line, flush=True)
        self._print_failed(failed_urls)
        print("=" * 70, end="\n\n", flush=True)

    def _print_failed(self, urls: list[str]) -> None:
        """The failed addresses with their reasons; a file has all of them when they are many."""
        shown = urls[: self.MAX_FAILED_URLS_SHOWN]
        if urls:
            print("Failed URLs:", flush=True)
        for url in shown:
            reason = self._failure_reasons.get(url)
            print(f"  {url}{f' ({reason})' if reason else ''}", flush=True)
        if len(urls) > len(shown):
            print(f"  ... and {len(urls) - len(shown)} more", flush=True)
        self._keep_failed_list(urls)

    @staticmethod
    def _has_text(path: Path, text: bytes) -> bool:
        try:
            return path.read_bytes() == text
        except OSError:
            return False

    def _keep_failed_list(self, urls: Iterable[str], again: bool = False) -> None:
        """Write the file with all failed addresses when they are many, or remove it.
        again: only when the run that finished the copy could not do that."""
        urls = list(urls)
        text = "".join(_visible(url) + "\n" for url in urls).encode("utf-8", "replace")
        path = self._state_path().with_name(self.FAILED_FILE)
        many = len(urls) > self.MAX_FAILED_URLS_SHOWN
        try:
            self._require_inside_output(path)
            if again and many and self._has_text(path, text):
                return
            if many:
                self._write_file(path, text)
                print(f"All failed URLs: {path}", flush=True)
            else:
                path.unlink(missing_ok=True)
        except (OSError, UnsafeOutputPathError) as error:
            print(f"Could not write the failed URL list: {error}", flush=True)
