"""Proof that the tests of the path rules can fail.

Each rule that keeps a hostile page inside the output folder is broken on
purpose in a copy of the package, and the tests of the rules must notice.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PATHS, RESUME = "tests/test_untrusted_paths.py", "tests/test_crawl_resume.py"
NAMES, CDN = f"{PATHS}::TestNamesTheArchiveMayNotWrite", f"{PATHS}::TestCdnFilesStayInTheirFolder"
OWN = f"{RESUME}::TestSummary"

# (what breaks, the code, the broken code, the tests that must notice)
MUTANTS = [
    ("crawled URLs keep dot segments", 'return _remove_dot_segments(parsed._replace(fragment="").geturl())', 'return parsed._replace(fragment="").geturl()', f"{PATHS}::TestDotSegments"),
    ("normalized URLs keep dot segments", "return _remove_dot_segments(url_normalized)", "return url_normalized", f"{PATHS}::TestDotSegments"),
    ("%2e is not a dot", r'r"(?:\.|%2e){1,2}"', r'r"(?:\.){1,2}"', f"{PATHS}::TestDotSegments"),
    ("%2E is not a dot", r'r"(?:\.|%2e){1,2}", re.IGNORECASE', r'r"(?:\.|%2e){1,2}"', f"{PATHS}::TestDotSegments"),
    ("the output folder can be a target", "if not resolved.startswith(root + os.sep):", "if resolved != root and not resolved.startswith(root + os.sep):", CDN),
    ("CDN paths are not made safe alone", "safe = self._sanitize_output_relpath(path, sys.maxsize)", 'safe = path.strip("/")', CDN),
    ("a file may be called HEAD", '_fold_name(posixpath.basename(relative)) == "head"', "False", NAMES),
    ("a file may be called head", '_fold_name(posixpath.basename(relative)) == "head"', 'posixpath.basename(relative) == "HEAD"', NAMES),
    ("every HEAD folder is renamed", '_fold_name(posixpath.basename(relative)) == "head"', '"head" in _fold_name(relative)', NAMES),
    ("a dot name may be written", 'folded.startswith(".")', 'folded.startswith((".git", ".env"))', NAMES),
    (".well-known is renamed", ' and folded != ".well-known"', "", NAMES),
    ("git~1 may be written", ' or re.match(r"git~\\d", folded)', "", NAMES),
    ("private characters hide a name", r"\x1f\uf000-\uf0ff]", r"\x1f]", NAMES),
    ("ignorable characters hide a name", '_IGNORABLE.sub("", name)', "name", NAMES),
    ("letter case hides a name", "return name.lower()", "return name", NAMES),
    ("Unicode case hides a name", "visible).casefold())", "visible))", OWN),
    ("invisible characters hide a name", 'unicodedata.category(c) != "Cf"', "c", NAMES),
    ("the state file may be replaced", "names[0] == self.STATE_FILE or", "", OWN),
    ("a .part name may be written", 'name.startswith(".wayback-archive-") and name.endswith(".part")', "False", OWN),
    ("a resumed queue is trusted", 'url if url == start_url else self._crawl_url(url, base_url)', 'str(url)', OWN),
]  # fmt: skip


def _run_tests(package: Path, tests: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(package), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", tests]
    return subprocess.run(command, cwd=package, env=env, capture_output=True, text=True, timeout=120)


def _copy(tmp_path: Path) -> Path:
    ignore = shutil.ignore_patterns("__pycache__")
    for name in ("wayback_archive", "tests"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=ignore)
    shutil.copy(ROOT / "pyproject.toml", tmp_path)
    return tmp_path


@pytest.mark.parametrize("tests", sorted({m[3] for m in MUTANTS}))
def test_the_rules_pass_unbroken(tmp_path, tests):
    result = _run_tests(_copy(tmp_path), tests)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("rule, code, broken, tests", MUTANTS, ids=[m[0] for m in MUTANTS])
def test_a_broken_rule_is_noticed(tmp_path, rule, code, broken, tests):
    package = _copy(tmp_path)
    holders = [p for p in (package / "wayback_archive").rglob("*.py") if code in p.read_text(encoding="utf-8")]
    assert len(holders) == 1, f"update this mutant, its code moved: {code}"
    source = holders[0].read_text(encoding="utf-8")
    assert source.count(code) == 1
    holders[0].write_text(source.replace(code, broken), encoding="utf-8")
    result = _run_tests(package, tests)
    assert result.returncode == 1, f"no test fails when {rule}:\n{result.stdout}"
    assert " failed" in result.stdout, result.stdout
