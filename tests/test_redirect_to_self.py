import pytest

from tests.fake_wayback import ORIGIN, make


def test_cookie_can_change_the_answer_at_the_same_url(tmp_path):
    url = ORIGIN + "/logo.png"
    site = {
        url: (
            302,
            b"",
            {
                "Location": "https://web.archive.org/web/20200101000000im_/http://example.com/logo.png",
                "Set-Cookie": "language=en",
            },
        )
    }
    dl, requests = make(site, tmp_path)
    original = dl.session.get

    def get(*args, **kwargs):
        response = original(*args, **kwargs)
        site[url] = b"ok"
        return response

    dl.session.get = get
    assert dl.download_file(url) == b"ok"
    assert len(requests) == 2


CAPTURE = "https://web.archive.org/web/20200101000000im_/http://example.com"
COOKIE = {"Set-Cookie": "wb-p-SERVER=wwwb-app1; path=/"}


@pytest.mark.parametrize("cookie, count", [({}, 1), (COOKIE, 2)])
def test_a_capture_that_names_itself(tmp_path, cookie, count):
    """The real archive sets a cookie with every redirect."""
    url = ORIGIN + "/logo.png"
    dl, requests = make({url: (302, b"", {"Location": CAPTURE + "/logo.png", **cookie})}, tmp_path)
    assert dl.download_file(url) is None
    assert len(requests) == count


@pytest.mark.parametrize("cookie, count", [({}, 2), (COOKIE, 3)])
def test_two_captures_that_name_each_other(tmp_path, cookie, count):
    site = {
        ORIGIN + "/a.png": (302, b"", {"Location": CAPTURE + "/b.png", **cookie}),
        ORIGIN + "/b.png": (302, b"", {"Location": CAPTURE + "/a.png", **cookie}),
    }
    dl, requests = make(site, tmp_path)
    assert dl.download_file(ORIGIN + "/a.png") is None
    assert len(requests) == count


def test_a_chain_without_an_end_stops_at_the_limit(tmp_path):
    chain = {f"{ORIGIN}/{n}.png": (302, b"", {"Location": f"{CAPTURE}/{n + 1}.png", **COOKIE}) for n in range(100)}
    dl, requests = make(chain, tmp_path)
    assert dl.download_file(ORIGIN + "/0.png") is None
    assert len(requests) == dl.MAX_REDIRECTS + 1
