import io
import json
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

import wayback_archive
from tests.fake_wayback import ORIGIN, REPLAY, STATE_FILE, THROTTLED, URL, Crawl, invoke, page
from wayback_archive import cli
from wayback_archive.config import Config
from wayback_archive.downloader import UnsafeOutputPathError, WaybackDownloader


@pytest.fixture(autouse=True)
def working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def test_usage_on_error(capsys):
    assert "usage: wayback-archive [URL] [options]\n" in invoke(["--bogus"], capsys)[2]


def test_option_prefix():
    assert invoke([URL, "--max", "3"])[1].max_files == 3


def test_interrupt_message(capsys):

    def boom(c):
        raise KeyboardInterrupt

    with patch.object(cli, "WaybackDownloader", boom), pytest.raises(SystemExit):
        cli.main([URL])
    assert capsys.readouterr().err == "\nInterrupted\n"


def test_line_buffered_stdout(monkeypatch):
    s = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdout", s)
    invoke([URL])
    assert s.line_buffering


@pytest.mark.parametrize("v", [pytest.param("inf"), pytest.param("nan"), pytest.param("-1")])
def test_invalid_delay(v, capsys):
    assert (
        f"argument --request-delay: must be a number of seconds, 0 or more, got '{v}'"
        in invoke([URL, "--request-delay", v], capsys)[2]
    )


@pytest.mark.parametrize("v", [pytest.param("0"), pytest.param("٣")])
def test_invalid_max_files(v, capsys):
    assert (
        f"argument --max-files: must be a positive whole number, got '{v}'"
        in invoke([URL, "--max-files", v], capsys)[2]
    )


def test_module_version(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["x", "--version"])
    with pytest.raises(SystemExit):
        runpy.run_module("wayback_archive", run_name="__main__")
    assert capsys.readouterr().out == f"wayback-archive {wayback_archive.__version__}\n"


def test_blank_output_uses_env(monkeypatch):
    monkeypatch.setenv("OUTPUT_DIR", "x")
    assert invoke([URL, "-o", ""])[1].output_dir == "x"


def test_missing_url_first(monkeypatch, capsys):
    monkeypatch.setenv("REMOVE_ADS", "ture")
    r = invoke([], capsys)
    assert r[0] == 2
    assert "error: a domain or URL is required: pass it as the first argument or set WAYBACK_URL\n" in r[2]


def test_first_validation_error():
    assert Config(wayback_url=URL, remove_ads="ture", max_files="x").validate() == (
        False,
        "remove_ads must be one of true/false/1/0/yes/no/on/off, got 'ture'",
    )


def test_blank_env_defaults(monkeypatch):
    for n in ("OUTPUT_DIR", "MAX_FILES", "REMOVE_ADS"):
        monkeypatch.setenv(n, "  ")
    c = Config(wayback_url=URL)
    assert (c.output_dir, c.max_files, c.remove_ads, c.errors) == ("./output", None, True, [])


def test_boolean_limit():
    assert Config(max_files=True).errors == ["max_files must be a positive whole number, got True"]


def test_boolean_delay():
    assert Config(request_delay=True).errors == ["request_delay must be a number of seconds, 0 or more, got True"]


def test_explicit_replay_ports():
    for p in ("https://web.archive.org:443", "http://web.archive.org:80"):
        assert WaybackDownloader(Config(wayback_url=f"{p}{REPLAY}/{ORIGIN}/")).config.base_url == ORIGIN + "/"


def test_short_timestamp():
    downloader = WaybackDownloader(Config(wayback_url=f"https://web.archive.org/web/2/{ORIGIN}/"))
    assert abs((downloader.original_datetime - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()) < 60


def test_import_without_optional_modules():
    code = "import sys\nfor n in ('requests','bs4','dotenv','lxml','PIL'): sys.modules[n]=None\nimport wayback_archive; print(wayback_archive.__version__)"
    assert (
        subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        == wayback_archive.__version__
    )


def test_path_error_type():
    assert issubclass(UnsafeOutputPathError, ValueError)


def test_unknown_options_sorted():
    with pytest.raises(TypeError) as e:
        Config(zz=1, aa=2)
    assert str(e.value) == "unknown option(s): aa, zz"


def test_config_repr():
    assert repr(Config(wayback_url="u", output_dir="o")) == "Config(wayback_url=u, output_dir=o)"


def test_path_converted_to_string():
    assert type(Config(output_dir=Path("x")).output_dir) is str


def test_downloaded_paths(out):
    assert Crawl(
        {ORIGIN + "/": page('<img src="i.png">'), ORIGIN + "/i.png": b"x"}, out
    ).downloader.config.downloaded_files == {
        ORIGIN + "/": str(out / "index.html"),
        ORIGIN + "/i.png": str(out / "i.png"),
    }


def test_refusal_queue(out):
    site = {ORIGIN + "/": page("".join(f'<img src="{i}.png">' for i in range(6)))}
    site.update({f"{ORIGIN}/{i}.png": THROTTLED for i in range(6)})
    r = Crawl(site, out)
    assert (
        str(r.err)
        == "Stopped: the Wayback Machine refused 5 requests in a row, because it asks for fewer requests. Run the same command again later to continue"
    )
    assert "\nStopped early\n" in r.out
    assert json.loads(r[STATE_FILE])["queue"] == [f"{ORIGIN}/{i}.png" for i in (5, 0, 1, 2, 3, 4)]


def test_ftp_domain():
    # Today's behaviour, not a goal: an ftp:// address is read as a host named "ftp:".
    assert (
        WaybackDownloader(Config(wayback_url=f"https://web.archive.org{REPLAY}/ftp://x.org/")).config.domain == "ftp:"
    )
