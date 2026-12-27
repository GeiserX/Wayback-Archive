import re

import pytest

from tests.fake_wayback import ROOT
from wayback_archive.cli import build_parser
from wayback_archive.config import Config


@pytest.mark.parametrize("source", ["help", "README"])
def test_first_screen_gives_the_common_commands(source):
    text = (
        build_parser().format_help()
        if source == "help"
        else (ROOT / "README.md").read_text().split("## Quick start")[-1]
    )
    lines = 24 if source == "help" else 60
    screen = "\n".join(text.splitlines()[:lines])
    for command in ("wayback-archive example.com", "--single-page", "--max-files", "resume", "docker run", "/output"):
        assert command in screen.lower()
    assert len((ROOT / "README.md").read_text().splitlines()) <= 150


def _pasted_commands(text):
    return re.findall(r"^```(?:bash|powershell|cmd|sh)\n(.*?)^```", text, re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize(
    "name", ["README.md", "CONTRIBUTING.md", *(f"docs/{p.name}" for p in sorted((ROOT / "docs").glob("*.md")))]
)
def test_no_pasted_command_holds_a_comment(name):
    # The default shell of macOS takes "# comment" for arguments.
    for block in _pasted_commands((ROOT / name).read_text(encoding="utf-8")):
        assert not re.search(r"(?:^|\s)#", block), block


def test_no_command_in_the_help_holds_a_comment():
    commands = [line for line in build_parser().format_help().splitlines() if "wayback-archive " in line]
    assert commands and not [line for line in commands if re.search(r"\s#", line)]


def test_every_setting_has_one_configuration_row():
    rows = (ROOT / "docs/configuration.md").read_text().splitlines()
    for name, env, _ in Config.BOOL_OPTIONS + Config.VALUE_OPTIONS:
        flag = "URL" if name == "wayback_url" else "--" + name.replace("_", "-")
        matches = [row for row in rows if row.startswith("| ") and row.split("|")[2].strip() == f"`{env}`"]
        assert len(matches) == 1 and f"`{flag}`" in matches[0], env


def test_help_points_to_the_python_api():
    assert "wayback_archive.download(" in build_parser().format_help()
