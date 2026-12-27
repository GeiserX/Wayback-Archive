"""Wayback-Archive - A comprehensive tool for downloading websites from Wayback Machine."""

TYPE_CHECKING = False  # typing has the same name, but this module imports nothing
if TYPE_CHECKING:
    from wayback_archive.result import DownloadResult

__version__ = "1.7.0"
__all__ = ["download", "__version__"]


def download(wayback_url: str, output_dir: str | None = None, **options) -> "DownloadResult":
    """Download a Wayback Machine snapshot into output_dir.

    options are the flags of the command with underscores (max_files=50,
    optimize_html=False, request_delay=1.0, ...). The list is at
    https://geiserx.github.io/Wayback-Archive/configuration/. An option not
    given comes from its environment variable, then its default.

    Raises ValueError for an invalid address or option, TypeError for an
    unknown option, OSError when the output folder cannot be written or the
    disk is full, and RuntimeError when nothing was saved, when the archive
    kept refusing, or when the folder holds something else.

    The result has the counts (downloaded, waiting), the failed addresses with
    their reasons (failed), the capture date of the start page (timestamp) and the
    file to open (start_page). A copy that is complete already is reported without a request.
    """
    # Imported here so that reading __version__ needs no dependencies.
    from wayback_archive.config import Config
    from wayback_archive.downloader import WaybackDownloader

    config = Config(wayback_url=wayback_url, output_dir=output_dir, **options)
    is_valid, error = config.validate()
    if not is_valid:
        raise ValueError(error)
    downloader = WaybackDownloader(config)
    with downloader.session:
        return downloader.download()
