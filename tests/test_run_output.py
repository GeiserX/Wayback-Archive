import re

from tests.fake_wayback import ORIGIN, Crawl, page, symlink

SITE = {ORIGIN + "/": page('<script src="a.js"></script><img src="missing.png">'), ORIGIN + "/a.js": b"/*ok*/"}
FAILURES = ".wayback-archive-failed.txt"


def test_quiet_still_warns_and_summarizes(out):
    log = Crawl(SITE, out, quiet=True).out
    assert "Failed to download" in log and "Files failed: 1" in log and "Open: " in log
    assert not any(word in log for word in ["Processing", "Downloading", "Queue:", "Starting URL", "files/s", "Found "])


def test_progress_shows_rate_after_the_first_file(out):
    assert re.search(r"Elapsed: \d+\.\d+ s, \d+\.\d+ files/s", Crawl(SITE, out).out)


def test_overflow_file_has_every_failure_and_disappears_after_success(out):
    urls = [f"{ORIGIN}/{n}.png" for n in range(51)]
    site = {ORIGIN + "/": page("".join(f'<img src="{u}">' for u in urls))}
    run = Crawl(site, out)
    assert FAILURES in run.out
    assert run[FAILURES].splitlines() == urls
    assert not Crawl(SITE, out, fresh=True).err
    assert not (out / FAILURES).exists()


def test_failure_list_cannot_follow_an_outside_symlink(out, monkeypatch):
    out.mkdir()
    dest = out.parent / "other"
    dest.write_text("keep")
    symlink(out / FAILURES, dest)
    from wayback_archive.downloader import WaybackDownloader

    monkeypatch.setattr(WaybackDownloader, "MAX_FAILED_URLS_SHOWN", 0)
    run = Crawl(SITE, out)
    assert not run.err and "Could not write" in run.out
    assert dest.read_text() == "keep"
