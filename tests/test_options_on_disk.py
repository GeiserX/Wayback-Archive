import io

import pytest
from PIL import Image

from tests.fake_wayback import ORIGIN, make, page

WWW = "http://www.example.com"
OPTIONS = [
    ("minify_js", "a.js", b"// comment"),
    ("minify_css", "s.css", b"/* comment */"),
    ("optimize_images", "p.jpg", None),
    ("optimize_html", "index.html", b"<!-- comment -->"),
    ("remove_trackers", "index.html", b"google-analytics"),
    ("remove_ads", "index.html", b"googlesyndication"),
    ("make_non_www", "index.html", b"www.example.com/b"),
]


@pytest.mark.parametrize("option,filename,marker", OPTIONS)
def test_option_changes_saved_file(out, option, filename, marker):
    image = io.BytesIO()
    Image.effect_noise((200, 200), 60).convert("RGB").save(image, "JPEG", quality=98)
    site = {}
    for host in (ORIGIN, WWW):
        site[host + "/"] = page(
            '<!-- comment -->\n  <p>  x  </p><a href="http://www.example.com/b.html">b</a>'
            '<script src="/a.js"></script><img src="/p.jpg">'
            '<script src="https://www.google-analytics.com/analytics.js"></script>'
            '<script src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js"></script>',
            '<link rel="stylesheet" href="/s.css">',
        )
        site[host + "/a.js"] = b"// comment\nvar  a = 1;\n\nvar b = 2;"
        site[host + "/s.css"] = b"/* comment */\nbody  { color : red ; }"
        site[host + "/p.jpg"] = image.getvalue()
        site[host + "/b.html"] = page("b")

    def saved(enabled):
        folder = out / str(enabled)
        settings = {name: False for name, _, _ in OPTIONS}
        settings[option] = enabled
        downloader, _ = make(site, folder, url=WWW + "/", make_internal_links_relative=False, **settings)
        downloader.download()
        return (folder / filename).read_bytes()

    off, on = saved(False), saved(True)
    if marker is None:
        assert off == image.getvalue()
        assert len(on) < len(off)
        with Image.open(io.BytesIO(on)) as optimized:
            assert optimized.size == (200, 200)
    else:
        assert marker in off and marker not in on
        assert on
