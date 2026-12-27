from tests.fake_wayback import ORIGIN, THROTTLED, Crawl, make, page
from wayback_archive import __version__


def test_user_agent(out):
    assert (
        make({}, out)[0].session.headers["User-Agent"]
        == f"wayback-archive/{__version__} (+https://github.com/GeiserX/Wayback-Archive)"
    )


def test_cdn_timeout(out):
    u = "https://static.squarespace.com/x.js"
    d, seen = make({}, out)
    d.download_file(u)
    assert seen[-1] == (u, {"timeout": 10, "allow_redirects": False})


def test_retry_policy(out):
    r = make({}, out)[0].session.get_adapter("https://web.archive.org/web/").max_retries
    assert r.connect == 0 and r.respect_retry_after_header is True


def test_missing_asset_breaks_streak(out):
    site = {ORIGIN + "/": page("".join(f'<img src="{i}.png">' for i in range(9)))}
    site.update({f"{ORIGIN}/{i}.png": THROTTLED for i in range(9) if i != 4})
    assert Crawl(site, out).err is None


def test_session_environment(out):
    assert make({}, out)[0].session.trust_env is True


def test_jquery_subdirectory(out):
    assert any(
        "code.jquery" in u for u in Crawl({ORIGIN + "/": page('<script src="/cdn/jquery.min.js"></script>')}, out).urls
    )
