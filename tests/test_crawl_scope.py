import pytest

from tests.fake_wayback import ORIGIN, URL, Crawl, invoke, page
from wayback_archive.config import Config

START = ORIGIN + "/news/story.html"
SITE = {
    START: page(
        '<a href="next">Next</a><a href="/newsroom/">Other</a><a href="/file.pdf">PDF</a>'
        '<img src="/logo.png"><script src="/a.js"></script>',
        '<link rel="stylesheet" href="/style">',
    ),
    ORIGIN + "/news/next": page('<a href="/news/sub/story">Sub</a>'),
    ORIGIN + "/news/sub/story": page("ok"),
    ORIGIN + "/newsroom/": page("other"),
    ORIGIN + "/file.pdf": b"pdf",
    ORIGIN + "/logo.png": b"pic",
    ORIGIN + "/a.js": b'fetch("/elsewhere");fetch("/data.json")',
    ORIGIN + "/data.json": b"{}",
    ORIGIN + "/elsewhere": page("other"),
    ORIGIN + "/style": b'@import "/more.css";@font-face{src:url(/font.woff2)}',
    ORIGIN + "/font.woff2": b"wOF2",
    ORIGIN + "/more.css": b"p{background:url(/a.png)}",
    ORIGIN + "/a.png": b"pic",
}
RENDER = {
    START,
    *(ORIGIN + p for p in ("/a.js", "/data.json", "/logo.png", "/style", "/font.woff2", "/more.css", "/a.png")),
}


def test_one_page_follows_render_dependencies_only(out):
    run = Crawl(SITE, out, url=START, single_page=True)
    assert set(run.originals) == RENDER
    assert "Next" in run["news/story.html"] and "next.html" not in run["news/story.html"]


@pytest.mark.parametrize("start", [START, ORIGIN + "/news/"])
def test_folder_boundary_keeps_nested_pages_and_shared_resources(out, start):
    run = Crawl({**SITE, start: SITE[START]}, out, url=start, stay_in_path=True)
    assert set(run.originals) == (RENDER - {START}) | {
        start,
        ORIGIN + "/news/next",
        ORIGIN + "/news/sub/story",
        ORIGIN + "/file.pdf",
    }


def test_exclusion_covers_probes_and_scripts(out):
    run = Crawl(SITE, out, url=START, exclude=[r"\.woff2$", "/data[.]json", "/news/next"])
    assert set(run.originals).isdisjoint({ORIGIN + "/font.woff2", ORIGIN + "/data.json", ORIGIN + "/news/next"})
    assert ORIGIN + "/a.png" in run.originals


def test_exclude_environment_and_flags(monkeypatch):
    monkeypatch.setenv("EXCLUDE", "item{1,3}\nprivate")
    assert Config().exclude == ["item{1,3}", "private"]
    code, cfg, _ = invoke([URL, "--single-page", "--stay-in-path", "--exclude", "a", "--exclude", "b"])
    assert code == 0 and cfg.single_page and cfg.stay_in_path and cfg.exclude == ["a", "b"]
    assert invoke([URL, "--exclude", "["])[0] == 2


def test_excluded_redirect_target_is_never_requested(out):
    target = ORIGIN + "/private/a.png"
    redirect = "https://web.archive.org/web/20200101000000im_/" + target
    run = Crawl(
        {
            START: page('<img src="/public.png">'),
            ORIGIN + "/public.png": (302, b"", {"Location": redirect}),
            target: b"x",
        },
        out,
        url=START,
        exclude=["/private/"],
    )
    assert target not in run.originals


@pytest.mark.parametrize("options", [{"single_page": True}, {"stay_in_path": True}])
def test_extensionless_resources_survive_a_limit_and_resume(out, options):
    site = {
        START: page('<img src="/picture">', '<link rel="stylesheet" href="/layout.css">'),
        ORIGIN + "/layout.css": b"p { background: url(/background) }",
        ORIGIN + "/picture": b"png",
        ORIGIN + "/background": b"png",
    }
    first = Crawl(site, out, url=START, max_files=2, make_internal_links_relative=False, **options)
    second = Crawl(site, out, url=START, make_internal_links_relative=False, **options)
    assert first.originals + second.originals == list(site)
