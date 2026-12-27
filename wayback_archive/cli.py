"""Command-line interface for Wayback-Archive."""

import argparse
import difflib
import io
import os
import signal
import sys
import threading

from dotenv import load_dotenv
from dotenv.parser import parse_stream

from wayback_archive import __version__
from wayback_archive.base import SettingsError
from wayback_archive.config import Config
from wayback_archive.downloader import WaybackDownloader
from wayback_archive.summary import Summary
from wayback_archive.terminal import _print_traceback, _visible

DOCS_URL = "https://geiserx.github.io/Wayback-Archive/configuration/"

# Connection settings that a .env may name but that are not taken from it.
NOT_FROM_DOTENV = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")

# What each on/off option does, for --help.
BOOL_HELP = {
    "fresh": "download everything again; files already in the folder stay until replaced",
    "quiet": "show only warnings, errors and the summary",
    "single_page": "save one page with its files; links to the other pages of the site become text",
    "stay_in_path": "only follow pages in the start folder and its subfolders",
    "optimize_html": "minify HTML",
    "optimize_images": "recompress still images in their own format",
    "minify_js": "minify JavaScript",
    "minify_css": "minify CSS",
    "remove_trackers": "remove analytics and trackers",
    "remove_ads": "remove advertisements",
    "remove_clickable_contacts": "point tel: and mailto: links at #, keeping their text",
    "remove_external_iframes": "remove external iframes",
    "remove_external_links_keep_anchors": "turn links to other sites into text",
    "remove_external_links_remove_anchors": "delete links to other sites together with their text",
    "external_assets": "save the stylesheets, images and fonts that pages load from other hosts",
    "make_internal_links_relative": "point links at the saved files; when off, at the original site",
    "make_non_www": "drop www. from the archived site's host",
    "make_www": "add www. to the archived site's host",
}


def _similar(name: str, known) -> str | None:
    """The known name that a mistyped one was meant to be."""
    swapped = [other for other in known if sorted(other) == sorted(name)]
    return next(iter(difflib.get_close_matches(name, known, n=1, cutoff=0.85) or swapped), None)


def _unreadable_line(text: str) -> int | None:
    """The first line of a .env that python-dotenv would skip with a message of its own."""
    if os.environ.get("PYTHON_DOTENV_DISABLED", "").lower() in ("1", "true", "t", "yes", "y"):
        return None
    for binding in parse_stream(io.StringIO(text)):
        if binding.error:
            # The empty lines before it are part of what was read.
            start = binding.original.string
            return binding.original.line + start[: len(start) - len(start.lstrip())].count("\n")
    return None


class _Parser(argparse.ArgumentParser):
    def _print_message(self, message, file=None):
        """As in newer versions of Python: a closed output does not change the exit status."""
        try:
            super()._print_message(message, file)
        except OSError:
            pass

    def error(self, message):
        """The error, the option that was probably meant, and where the list is."""
        wrong = next((word for word in message.split() if word.startswith("--")), "").partition("=")[0]
        if message.startswith("unrecognized arguments") and (option := _similar(wrong, self._option_string_actions)):
            message += f". Did you mean {option}?"
        super().error(f"{message}\nFor the options, run: {self.prog} --help")


def _positive_int(text: str) -> int:
    number = Config.positive_int(text)
    if number is None:
        raise argparse.ArgumentTypeError(f"must be a positive whole number, got {text!r:.80}")
    return number


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not (0 <= value < float("inf")):
        raise argparse.ArgumentTypeError(f"must be a number of seconds, 0 or more, got {text!r}")

    return value


def build_parser() -> argparse.ArgumentParser:
    """The argument parser. Every option defaults to None, meaning not given,
    so its environment variable or its default applies."""
    defaults = {name: default for name, _, default in Config.VALUE_OPTIONS}
    parser = _Parser(
        prog="wayback-archive",
        usage="%(prog)s [URL] [options]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=r"""Save an old website from the Wayback Machine, to open it without the Internet.

The whole site:
  wayback-archive example.com
One page and its files:
  wayback-archive example.com/about --single-page -o page
A trial of 50 files:
  wayback-archive example.com --max-files 50 -o trial
Resume the trial, now without the limit:
  wayback-archive example.com -o trial

A site address gives the newest capture. For an older one, add --timestamp 2015.
A Wayback address already has its date. The dates of a site are listed at
https://web.archive.org/web/*/example.com
To resume a stopped run, repeat its command with --no-fresh, in place of
--fresh if it has that. The last lines name the file to open.

Docker on macOS or Linux
  mkdir -p output
  docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/output:/output" \
    drumsergio/wayback-archive:VERSION \
    https://web.archive.org/web/20051231235226/http://www.python.org/

Python API, after an install with pip:

import wayback_archive
wayback_archive.download("example.com", single_page=True)

By default, most links to other sites, phone numbers and mail addresses become
plain text or do nothing when clicked.""".replace("VERSION", __version__),
        epilog=(
            f"Flags override environment variables, which override .env in this folder.\nDocumentation: {DOCS_URL}"
        ),
    )
    parser.add_argument(
        "wayback_url",
        nargs="?",
        metavar="URL",
        help="domain, site URL or Wayback URL (env WAYBACK_URL)",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        metavar="DIR",
        help=f"where to write the site; a folder that holds other files is refused, "
        f"unless you use --fresh (env OUTPUT_DIR, default: {defaults['output_dir']})",
    )
    parser.add_argument(
        "--exclude",
        metavar="REGEX",
        action="append",
        help="skip URLs matching a regular expression, repeat for more; links to them become text (env EXCLUDE, one per line, default: none)",
    )
    parser.add_argument(
        "--timestamp",
        metavar="YYYY[MMDDhhmmss]",
        help="take the capture closest to this date, for example 20051231, or 2005 for 1 January 2005 (env TIMESTAMP, default: latest)",
    )
    parser.add_argument(
        "--max-files",
        type=_positive_int,
        metavar="N",
        help="stop after trying this many files in all, failed ones and those of earlier runs included; "
        "the files of a page come before more pages, so a low number can give one page "
        f"(env MAX_FILES, default: {defaults['max_files'] or 'unlimited'})",
    )
    parser.add_argument(
        "--request-delay",
        type=_seconds,
        metavar="SECONDS",
        help="wait this long between requests to the Wayback Machine "
        f"(env REQUEST_DELAY, default: {defaults['request_delay']:g})",
    )
    for name, env, default in Config.BOOL_OPTIONS:
        parser.add_argument(
            "--" + name.replace("_", "-"),
            dest=name,
            action=argparse.BooleanOptionalAction,
            default=None,
            help=f"{BOOL_HELP[name]} (env {env}, default: {'on' if default else 'off'})",
        )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _fail(message: str, status: int) -> None:
    """Print an error and end with its status, also when nobody reads the errors."""
    try:
        print(message, file=sys.stderr, flush=True)
    except OSError:
        pass
    sys.exit(status)


def main(argv=None):
    """Main CLI entry point: _main(), with its exit status kept when the reader has closed the output."""
    try:
        _main(argv)
    finally:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except BrokenPipeError:
                # The interpreter would flush it again at its end, and exit with 120.
                with open(os.devnull, "w") as sink:
                    os.dup2(sink.fileno(), stream.fileno())
            except (OSError, ValueError, AttributeError):
                pass


def _main(argv):
    """The command.

    Exit codes: 0 complete, 1 the run failed, 2 bad usage or configuration, or a
    folder that holds something else, always before anything is asked for,
    130 interrupted, 143 terminated.
    """
    # Ensure unbuffered output for real-time logging
    sys.stdout.reconfigure(line_buffering=True, errors="replace") if hasattr(sys.stdout, "reconfigure") else None

    parser = build_parser()
    args = parser.parse_args(argv)

    # Only the .env of the directory the command runs from; variables
    # already in the environment win over it. Only this tool's own settings
    # are taken: a .env in a downloaded folder must not choose the proxy or
    # the certificates of the requests.
    if os.path.isfile(".env"):
        before = set(os.environ)
        line = None
        try:
            with open(".env", encoding="utf-8") as file:
                line = _unreadable_line(file.read())
            if line is None:
                load_dotenv(".env")
        except (OSError, ValueError) as e:
            advice = "allow reading of the file" if isinstance(e, PermissionError) else "save it as UTF-8 text"
            parser.error(f"cannot read ./.env: {_visible(str(e))}; {advice}")
        if line is not None:  # never its content, which can be a password
            parser.error(f"line {line} of ./.env cannot be read. Write each setting as NAME=value")
        foreign = set(os.environ) - before - set(Config.ENV_VARS)
        for name in foreign:
            del os.environ[name]
        ignored = sorted(name for name in foreign if name.upper() in NOT_FROM_DOTENV)
        for name in sorted(foreign):
            if known := _similar(name.upper(), Config.ENV_VARS):
                print(
                    _visible(f"Warning: {name} in ./.env is no setting of this tool. Did you mean {known}?"),
                    file=sys.stderr,
                )
        if ignored:  # names only: a proxy address can hold a password
            print(f"Note: {', '.join(ignored)} in ./.env is ignored; set it in the environment", file=sys.stderr)
    config = Config(**{name: value for name, value in vars(args).items() if value is not None})

    # Validate configuration
    is_valid, error = config.validate()
    if not is_valid:
        parser.error(error or "invalid configuration")

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    previous = None
    if threading.current_thread() is threading.main_thread():
        previous = signal.signal(signal.SIGTERM, terminate)

    # The constructor sits inside the outer try so that any failure in it
    # exits like a failed run. It does not open the output folder: download() does.
    try:
        try:
            downloader = WaybackDownloader(config)
        except ValueError as e:
            # An invalid start address.
            _fail(f"Error: {_visible(str(e))}", 2)
        downloader.download()
    except KeyboardInterrupt:
        _fail("\nInterrupted", 130)
    except BrokenPipeError:
        sys.exit(1)
    except (RuntimeError, OSError) as e:
        # The run stopped: nothing was saved, or Wayback kept refusing.
        ended = f"\n{Summary._ended_line()}" if config.quiet else ""  # for the log of a scheduled run
        _fail(f"Error: {_visible(str(e))}{ended}", 2 if isinstance(e, SettingsError) else 1)
    except Exception as e:
        print(f"Error: {_visible(str(e))}", file=sys.stderr, flush=True)
        _print_traceback()
        sys.exit(1)
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    main()
