"""A saved script asks for what the site's own script asked for, not for the archive."""

import pytest

from tests.fake_wayback import ORIGIN, REPLAY, TS, Crawl, page

SCRIPT = f"https://web.archive.org/web/20200102030405js_/{ORIGIN}/a.js"
OWN = "web.archive.org/web/20200102030405"


@pytest.mark.parametrize(
    "written,want",
    [
        # Wayback adds its prefix and names the scheme that "//" left open.
        (f'location.protocol + "//{OWN}/https://graph.test/?ids="', 'location.protocol + "//graph.test/?ids="'),
        (f"[location.protocol, '//{OWN}/https://pixel.'].join('')", "[location.protocol, '//pixel.'].join('')"),
        (f'"https://{OWN}/http://en" + ".gravatar.test"', '"http://en" + ".gravatar.test"'),
        (f'"https:\\/\\/{OWN.replace("/", chr(92) + "/")}\\/https:\\/\\/b.test\\/x"', '"https:\\/\\/b.test\\/x"'),
        (f"`https://{OWN}/https://b.test/${{i}}`", "`https://b.test/${i}`"),
        (f'"https://{OWN}im_/https://b.test/x.png"', '"https://b.test/x.png"'),
        (f'"https://web.archive.org{REPLAY}/https://b.test/"', '"https://b.test/"'),
        # The site's own link to another capture.
        ('"https://web.archive.org/web/2010/http://b.test/"', None),
        ('"https://web.archive.org/web/20100101000000/http://b.test/"', None),
        ('"https://web.archive.org/save/"', None),
    ],
)
def test_a_script_file(out, written, want):
    code = f"/* {TS} */ x = {written};"
    site = {
        ORIGIN + "/": page('<script src="/a.js"></script>'),
        (TS, ORIGIN + "/a.js"): (302, b"", {"Location": SCRIPT}),
        ("20200102030405", ORIGIN + "/a.js"): code,
    }
    assert Crawl(site, out)["a.js"] == f"/* {TS} */ x = {want or written};"


def test_a_file_the_script_loads_is_still_found(out):
    site = {
        ORIGIN + "/": page('<script src="/a.js"></script>'),
        ORIGIN + "/a.js": f'fetch("https://web.archive.org{REPLAY}/{ORIGIN}/x.json")',
        ORIGIN + "/x.json": "{}",
    }
    r = Crawl(site, out)
    assert (out / "x.json").is_file() and r["a.js"] == f'fetch("{ORIGIN}/x.json")'


@pytest.mark.parametrize("target", ["https://b.test/x.js", ORIGIN + "/x.png"])
def test_a_scheme_put_together_in_a_page_s_script(out, target):
    body = f"""<script>s.src = document.location.protocol + '//web.archive.org{REPLAY}/{target}'</script>"""
    r = Crawl({ORIGIN + "/": page(body), ORIGIN + "/x.png": b"x"}, out)
    assert f"protocol + '//{target.partition('//')[2]}'" in r["index.html"]
