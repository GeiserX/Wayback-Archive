import subprocess
import sys
from pathlib import Path


def test_package_version_needs_no_dependencies(tmp_path):
    root = Path(__file__).resolve().parents[1]
    code = f"import sys; sys.path.insert(0, {str(root)!r}); import wayback_archive; print(wayback_archive.__version__)"
    result = subprocess.run([sys.executable, "-S", "-c", code], cwd=tmp_path, env={}, check=True, capture_output=True)
    assert result.stdout.strip()
