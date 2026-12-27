import pytest

from tests.fake_wayback import ORIGIN, make, page


@pytest.mark.parametrize(
    "reference", ['<link rel="preload" as="style" href="/theme">', "<style>a{background:url(/theme)}</style>"]
)
def test_stylesheet_decides_the_extension(out, reference):
    site = {
        ORIGIN + "/": page("", reference + '<link rel="stylesheet" href="/theme">'),
        ORIGIN + "/theme": b"body{color:red}",
    }
    downloader, _ = make(site, out)
    downloader.download()
    assert (out / "theme.css").read_bytes() == b"body{color:red}"
