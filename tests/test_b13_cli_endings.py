"""CLI subprocesses, all with the network replaced before the command starts."""

import os
import subprocess
import sys

import pytest

from tests.fake_wayback import ROOT, STATE_FILE, URL

SCRIPT = """
import os, signal, sys
from wayback_archive import cli
def fetch(self, url):
    if sys.argv[1] == 'term':
        os.kill(os.getpid(), signal.SIGTERM)
    return b'<html><body>home</body></html>'
cli.WaybackDownloader.download_file = fetch
cli.main([sys.argv[2], '--max-files', '1'])
"""


def command(tmp_path, mode):
    env = dict(
        os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="cp1252" if mode == "normal" else "utf-8", OUTPUT_DIR="out"
    )
    return subprocess.run(
        [sys.executable, "-c", SCRIPT, mode, URL], cwd=tmp_path, env=env, capture_output=True, timeout=10
    )


def test_narrow_console_encoding(tmp_path):
    result = command(tmp_path, "normal")
    assert result.returncode == 0 and b"Complete: " in result.stdout and b"[ok] Downloaded" in result.stdout


def test_output_path_is_file(tmp_path):
    (tmp_path / "out").touch()
    result = command(tmp_path, "normal")
    assert result.returncode == 1
    assert result.stderr.startswith(b"Error:") and len(result.stderr.splitlines()) == 1


@pytest.mark.skipif(os.name == "nt", reason="Windows terminates a process directly")
def test_sigterm_saves_state(tmp_path):
    result = command(tmp_path, "term")
    assert result.returncode == 143
    assert (tmp_path / "out" / STATE_FILE).is_file()


@pytest.mark.skipif(os.name == "nt", reason="POSIX pipes")
def test_reader_closed(tmp_path):
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "wb") as pipe:
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT, "pipe", URL],
            cwd=tmp_path,
            env=dict(os.environ, PYTHONPATH=str(ROOT), OUTPUT_DIR="out"),
            stdout=pipe,
            stderr=subprocess.PIPE,
            timeout=10,
        )
    assert result.returncode == 1 and not result.stderr
