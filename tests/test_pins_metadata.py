import pytest

from tests.fake_wayback import ROOT


@pytest.mark.parametrize(
    "f,line",
    [
        ("Dockerfile", "\nUSER wayback\n"),
        ("Dockerfile", "OUTPUT_DIR=/output\n"),
        ("Dockerfile", '\nENTRYPOINT ["wayback-archive"]\n'),
        ("Dockerfile", "\nVOLUME /output\n"),
    ]
    + [
        pytest.param("pyproject.toml", '\nwayback-archive = "wayback_archive.cli:main"\n'),
        pytest.param("config/requirements.txt", "\nrequests>=2.32.0\n"),
        pytest.param("pyproject.toml", '\nlicense = "GPL-3.0-or-later"\n'),
        pytest.param("config/requirements.txt", "\npython-dotenv>=1.0.0\n"),
    ],
)
def test_distribution_metadata(f, line):
    assert line in (ROOT / f).read_text()
