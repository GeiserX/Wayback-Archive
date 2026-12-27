"""What download() returns."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DownloadResult:
    """A finished or limited run. Counts include the runs that it resumed."""

    downloaded: int
    failed: dict[str, str]  # address: reason
    waiting: int  # files the next run asks for
    timestamp: str  # the capture date of the start page, as Wayback writes it; "" when it is not known
    start_page: Path | None  # None when it was not saved
