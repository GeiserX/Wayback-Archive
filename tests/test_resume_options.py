import json

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, URL, Crawl, invoke, is_complete, page, state

SITE = {ORIGIN + "/": page('<a href="/b">b</a>'), ORIGIN + "/b": page("saved")}


@pytest.mark.parametrize(
    "options, name",
    [
        ({"remove_ads": False}, "--remove-ads"),
        ({"single_page": True}, "--no-single-page"),
        ({"stay_in_path": True}, "--no-stay-in-path"),
        ({"exclude": ["/b"]}, "--exclude"),
    ],
)
def test_changed_options_stop_before_fetch_and_preserve_state(out, options, name):
    Crawl(SITE, out, max_files=1)
    progress = (out / STATE_FILE).read_bytes()
    run = Crawl(SITE, out, **options)
    assert isinstance(run.err, RuntimeError) and name in str(run.err)
    assert "--fresh" in str(run.err) and "other options" in str(run.err)
    assert run.urls == [] and progress == (out / STATE_FILE).read_bytes()
    resumed = Crawl(SITE, out, max_files=3, request_delay=0, quiet=True)
    assert resumed.originals == [ORIGIN + "/b"]


def test_fresh_fetches_first_page_again_and_keeps_other_files(out):
    Crawl(SITE, out, max_files=1)
    (out / "keep").write_text("mine")
    run = Crawl(SITE, out, fresh=True, single_page=True)
    assert run.originals == [ORIGIN + "/"] and is_complete(out)
    assert run["keep"] == "mine"


def test_older_state_without_options_still_resumes(out):
    state(out)
    (out / "index.html").write_bytes(SITE[ORIGIN + "/"])
    run = Crawl(SITE, out)
    assert run.originals == [ORIGIN + "/b"] and run.err is None and is_complete(out)


def test_fresh_uses_normal_precedence(monkeypatch):
    monkeypatch.setenv("FRESH", "yes")
    assert invoke([URL])[1].fresh
    assert not invoke([URL, "--no-fresh"])[1].fresh


def test_options_say_which_flags_to_restore(out):
    Crawl(SITE, out, remove_ads=False, max_files=1)
    assert json.loads((out / STATE_FILE).read_text())["options"]["remove_ads"] is False
    assert "--no-remove-ads" in str(Crawl(SITE, out).err)
