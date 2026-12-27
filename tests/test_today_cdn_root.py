from tests.fake_wayback import make


def test_cdn_root(out):
    d, seen = make({}, out)
    d.download_file("https://static1.squarespace.com/")
    assert len(seen) == 5 and all(("web.archive.org" in u for u, _ in seen))
