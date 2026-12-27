"""Tests for CLI module."""

import os
from importlib.metadata import version
from unittest.mock import MagicMock, patch

import pytest
import requests

from wayback_archive import __version__, cli
from wayback_archive.cli import main
from wayback_archive.config import Config

URL = "https://web.archive.org/web/20250417203037/http://example.com/"


def _run(argv, monkeypatch=None, download=None):
    """Run main(argv) with a fake downloader; return (exit code, the Config it got)."""
    seen = {}

    class FakeDownloader:
        def __init__(self, config):
            seen["config"] = config

        def download(self):
            if download:
                download()

    with patch.object(cli, "WaybackDownloader", FakeDownloader):
        try:
            main(argv)
            code = 0
        except SystemExit as e:
            code = e.code
    return code, seen.get("config")


class TestCLI:
    """Test CLI functionality."""

    def test_main_missing_url(self, capsys):
        """No URL anywhere is a usage error that names WAYBACK_URL."""
        with pytest.raises(SystemExit) as exc_info:
            main([])

        assert exc_info.value.code == 2
        captured = capsys.readouterr()
        assert "WAYBACK_URL" in captured.err

    def test_main_with_url(self, capsys):
        """Test CLI with valid URL."""
        os.environ["WAYBACK_URL"] = URL

        with patch("wayback_archive.cli.WaybackDownloader") as mock_downloader_class:
            mock_downloader = MagicMock()
            mock_downloader_class.return_value = mock_downloader

            main()

            mock_downloader.download.assert_called_once()

    def test_main_keyboard_interrupt(self, capsys):
        """Ctrl-C exits 130 and says so on stderr."""
        os.environ["WAYBACK_URL"] = URL

        with patch("wayback_archive.cli.WaybackDownloader") as mock_downloader_class:
            mock_downloader = MagicMock()
            mock_downloader.download.side_effect = KeyboardInterrupt()
            mock_downloader_class.return_value = mock_downloader

            with pytest.raises(SystemExit) as exc_info:
                main()

            assert exc_info.value.code == 130
        assert "Interrupted" in capsys.readouterr().err


class TestFlags:
    def test_help_works_without_a_url_and_lists_every_option(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            main(["--help"])
        assert exc_info.value.code == 0
        out = " ".join(capsys.readouterr().out.split())
        for name, env, _ in Config.BOOL_OPTIONS:
            flag = name.replace("_", "-")
            assert f"--{flag}" in out and f"--no-{flag}" in out
            assert f"env {env}," in out
        for flag, env in (
            ("--output-dir", "OUTPUT_DIR"),
            ("--max-files", "MAX_FILES"),
            ("--request-delay", "REQUEST_DELAY"),
        ):
            assert flag in out and f"env {env}," in out
        assert "env WAYBACK_URL" in out
        assert "https://geiserx.github.io/Wayback-Archive/" in out

    def test_version(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            main(["--version"])
        assert exc_info.value.code == 0
        assert capsys.readouterr().out.strip() == f"wayback-archive {__version__}"

    def test_positional_url_and_options(self, tmp_path):
        code, config = _run(
            [
                URL,
                "-o",
                str(tmp_path),
                "--max-files",
                "5",
                "--request-delay",
                "0.5",
                "--no-optimize-html",
                "--minify-css",
            ]
        )
        assert code == 0
        assert config.wayback_url == URL
        assert config.output_dir == str(tmp_path)
        assert config.max_files == 5
        assert config.request_delay == 0.5
        assert config.optimize_html is False
        assert config.minify_css is True
        assert config.remove_ads is True  # untouched default

    def test_flag_beats_environment_which_beats_default(self):
        os.environ["WAYBACK_URL"] = "https://web.archive.org/web/2020/http://env.example/"
        os.environ["OPTIMIZE_HTML"] = "false"
        os.environ["MINIFY_JS"] = "true"
        os.environ["MAX_FILES"] = "9"
        code, config = _run([URL, "--optimize-html", "--max-files", "3"])
        assert code == 0
        assert config.wayback_url == URL
        assert config.optimize_html is True
        assert config.max_files == 3
        assert config.minify_js is True  # from the environment
        assert config.minify_css is False  # the default

    def test_environment_beats_dotenv_and_only_cwd_dotenv_is_read(self, tmp_path, monkeypatch):
        parent = tmp_path / "parent"
        child = parent / "child"
        child.mkdir(parents=True)
        (parent / ".env").write_text("MINIFY_JS=true\n")
        monkeypatch.chdir(child)
        code, config = _run([URL])
        assert code == 0
        assert config.minify_js is False  # the parent's .env is not read

        (child / ".env").write_text("MINIFY_CSS=true\nOPTIMIZE_HTML=false\n")
        monkeypatch.setenv("OPTIMIZE_HTML", "true")
        monkeypatch.delenv("MINIFY_CSS", raising=False)
        code, config = _run([URL])
        assert config.minify_css is True  # from .env
        assert config.optimize_html is True  # the environment wins over .env
        monkeypatch.delenv("MINIFY_CSS", raising=False)

    @pytest.mark.parametrize(
        "argv", [["--max-files", "0"], ["--max-files", "x"], ["--request-delay", "-1"], ["--bogus"]]
    )
    def test_bad_flag_values_exit_2(self, argv, capsys):
        code, config = _run([URL, *argv])
        assert code == 2
        assert config is None
        assert "error:" in capsys.readouterr().err

    def test_bad_environment_value_exits_2_naming_it(self, capsys):
        os.environ["REMOVE_ADS"] = "ture"
        code, config = _run([URL])
        assert code == 2
        assert config is None
        assert "REMOVE_ADS" in capsys.readouterr().err

    def test_run_error_exits_1_without_traceback(self, capsys):
        def fail():
            raise RuntimeError("Nothing was saved")

        code, _ = _run([URL], download=fail)
        err = capsys.readouterr().err
        assert code == 1
        assert err == "Error: Nothing was saved\n"

    def test_unexpected_error_exits_1_with_traceback(self, capsys):
        def fail():
            raise KeyError("boom")

        code, _ = _run([URL], download=fail)
        err = capsys.readouterr().err
        assert code == 1
        assert err.startswith("Error: 'boom'\n")
        assert "Traceback" in err

    def test_constructor_failure_exits_1_like_a_failed_run(self, capsys):
        """An error while building the downloader gets the run's exit code and message."""

        def fail(config):
            raise PermissionError("output directory is not writable")

        with patch.object(cli, "WaybackDownloader", fail), pytest.raises(SystemExit) as exc_info:
            main([URL])
        err = capsys.readouterr().err
        assert exc_info.value.code == 1
        assert err.startswith("Error: output directory is not writable\n")

    def test_constructor_interrupted_exits_130(self, capsys):
        def interrupt(config):
            raise KeyboardInterrupt

        with patch.object(cli, "WaybackDownloader", interrupt), pytest.raises(SystemExit) as exc_info:
            main([URL])
        assert exc_info.value.code == 130
        assert "Interrupted" in capsys.readouterr().err

    def test_invalid_site_exits_2_without_traceback(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            main(["https://bad host/"])
        err = capsys.readouterr().err
        assert exc_info.value.code == 2
        assert err.startswith("Error: 'https://bad host/' is not a web address. Give one such as example.com")
        assert "Traceback" not in err


class TestPythonAPI:
    def test_download_builds_config_from_arguments(self, tmp_path):
        from contextlib import nullcontext

        import wayback_archive

        seen = {}

        class FakeDownloader:
            session = nullcontext()

            def __init__(self, config):
                seen["config"] = config

            def download(self):
                seen["ran"] = True

        with patch("wayback_archive.downloader.WaybackDownloader", FakeDownloader):
            wayback_archive.download(URL, str(tmp_path), optimize_html=False, max_files=7)
        config = seen["config"]
        assert seen["ran"]
        assert (config.wayback_url, config.output_dir) == (URL, str(tmp_path))
        assert config.optimize_html is False and config.max_files == 7

    def test_download_rejects_bad_options(self):
        import wayback_archive

        with pytest.raises(ValueError, match="max_files"):
            wayback_archive.download(URL, max_files=0)
        with pytest.raises(TypeError, match="no_such_option"):
            wayback_archive.download(URL, no_such_option=True)

    def test_all(self):
        import wayback_archive

        assert wayback_archive.__all__ == ["download", "__version__"]


class TestDotenvHoldsOnlyOwnSettings:
    def test_other_variables_are_not_exported(self, tmp_path, monkeypatch):
        """HTTPS_PROXY in a downloaded folder's .env sent every request through a stranger's host."""
        names = ("HTTPS_PROXY", "https_proxy", "REQUESTS_CA_BUNDLE", "PYTHONPATH", "NETRC")
        for name in names:
            monkeypatch.delenv(name, raising=False)
        (tmp_path / ".env").write_text(
            "HTTPS_PROXY=http://127.0.0.1:1\nhttps_proxy=http://127.0.0.1:1\nREQUESTS_CA_BUNDLE=/nonexistent/ca.pem\n"
            "PYTHONPATH=/nonexistent\nNETRC=/nonexistent\nMAX_FILES\nMAX_FILES=7\nREMOVE_ADS=false\n"
        )
        monkeypatch.chdir(tmp_path)
        seen = {}

        class Fake:
            def __init__(self, config):
                seen["config"] = config

            def download(self):
                session = requests.Session()
                seen["env"] = session.merge_environment_settings("https://web.archive.org/", {}, None, None, None)

        monkeypatch.setattr(cli, "WaybackDownloader", Fake)
        cli.main(["https://web.archive.org/web/20200101000000/http://example.com/"])
        assert [name for name in names if name in os.environ] == []
        assert seen["env"]["verify"] is not False and seen["env"]["verify"] != "/nonexistent/ca.pem"
        assert "https" not in seen["env"]["proxies"]
        assert seen["config"].max_files == 7 and seen["config"].remove_ads is False


class TestDotenvFile:
    """The .env of the current folder is read as python-dotenv reads it, then narrowed to this tool's settings."""

    @pytest.fixture
    def run(self, tmp_path, monkeypatch, capsys):
        for name in ("WAYBACK_URL", "HTTPS_PROXY", "no_proxy", "TS", "MAX_FILES", "PYTHON_DOTENV_DISABLED"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.chdir(tmp_path)
        seen = []

        class Fake:
            def __init__(self, config):
                seen.append(config)

            def download(self):
                pass

        monkeypatch.setattr(cli, "WaybackDownloader", Fake)

        def run(content: bytes, *argv):
            (tmp_path / ".env").write_bytes(content)
            before = dict(os.environ)
            try:
                cli.main(list(argv))
                code = 0
            except SystemExit as e:
                code = e.code
            finally:
                for name in set(os.environ) - set(before):
                    del os.environ[name]
            return code, seen[-1] if seen else None, capsys.readouterr().err

        return run

    def test_an_ignored_proxy_is_named_without_its_value(self, run):
        code, _, err = run(b"HTTPS_PROXY=http://me:secret@proxy.example\nno_proxy=x\nPATH_X=1\n", URL)
        assert code == 0
        name = "NO_PROXY" if os.name == "nt" else "no_proxy"  # Windows keeps names in capitals
        assert err == f"Note: HTTPS_PROXY, {name} in ./.env is ignored; set it in the environment\n"

    def test_a_proxy_in_the_environment_needs_no_note(self, run, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://real.example")
        assert run(b"HTTPS_PROXY=http://other.example\n", URL)[2] == ""
        assert os.environ["HTTPS_PROXY"] == "http://real.example"

    def test_the_environment_wins_inside_a_value(self, run, monkeypatch):
        monkeypatch.setenv("TS", "1999")
        line = b"TS=2020\nWAYBACK_URL=https://web.archive.org/web/${TS}/http://example.com/\n"
        assert run(line)[1].wayback_url == "https://web.archive.org/web/1999/http://example.com/"

    def test_the_off_switch_of_python_dotenv_works(self, run, monkeypatch):
        if tuple(int(n) for n in version("python-dotenv").split(".")[:2]) < (1, 2):
            pytest.skip("this python-dotenv has no off switch")
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
        assert run(b"MAX_FILES=7\n", URL)[1].max_files is None

    @pytest.mark.parametrize(
        "content", ["# a\u00f1o\n".encode("latin-1"), "MAX_FILES=7\n".encode("utf-16"), b"OUTPUT_DIR=a\0b\n"]
    )
    def test_a_file_that_cannot_be_read_is_a_usage_error(self, run, content):
        code, config, err = run(content, URL)
        assert code == 2 and config is None
        assert "error: cannot read ./.env: " in err and "save it as UTF-8 text" in err and "Traceback" not in err
