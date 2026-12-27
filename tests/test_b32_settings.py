from pathlib import Path

import wayback_archive
from tests.fake_wayback import URL, invoke
from wayback_archive.downloader import WaybackDownloader


def test_api_uses_output_dir_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OUTPUT_DIR", "copy")
    monkeypatch.setattr(WaybackDownloader, "download_file", lambda self, url: b"<html>ok</html>")
    wayback_archive.download(URL)
    assert (tmp_path / "copy/index.html").is_file()
    wayback_archive.download(URL, "other")
    assert (tmp_path / "other/index.html").is_file()


def test_dotenv_expands_home(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("OUTPUT_DIR=~/site\n")
    assert Path(invoke([URL])[1].output_dir) == Path.home() / "site"
