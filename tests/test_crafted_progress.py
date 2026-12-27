"""A progress file can come from somebody else, in a cloned folder. It must not lead
the passes that write a saved file again anywhere but to files of the crawl."""

import hashlib
import json
import os

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, page

EXTERNAL = "https://cdn.other.net/x.png"
SITE = {
    ORIGIN + "/": page(f'<img src="{EXTERNAL}"><a href="/b">b</a><a href="/c">c</a>'),
    ORIGIN + "/b": page("b"),
    ORIGIN + "/c": page("c"),
    EXTERNAL: b"PNG",
}


def entry(data, *places):
    return [hashlib.sha256(data).hexdigest(), [number for place in places for number in place]]


def resume(out, change, plant=lambda: None):
    """The crawl after two files, resumed with a changed progress file and what plant() adds."""
    Crawl(SITE, out, max_files=2)
    plant()
    state = json.loads((out / STATE_FILE).read_text())
    change(state)
    (out / STATE_FILE).write_text(json.dumps(state))
    return Crawl(SITE, out)


def planted(name, data):
    def change(state):
        state["external_refs"] = [[EXTERNAL, "PLANTED"]]
        state["external_links"] = {name: entry(data, (0, 1, 0))}
        state["visited"].append(name)

    return change


@pytest.mark.parametrize("name", [".git/config", "p/../.git/config", "../victim.html", "HEAD", ".env", "."])
def test_only_names_a_crawl_can_store_are_written_again(tmp_path, name):
    out = tmp_path / "out"
    victim = out / name

    def plant():
        if name != ".":
            victim.parent.mkdir(parents=True, exist_ok=True)
            (out / "p").mkdir(exist_ok=True)
            victim.write_bytes(b"mine")

    run = resume(out, planted(name, b"mine"), plant)
    assert not run.err and (name == "." or victim.read_bytes() == b"mine")


def test_no_link_in_the_folder_leads_to_a_dot_name(tmp_path):
    out = tmp_path / "out"
    (out / ".git").mkdir(parents=True)
    (out / ".git/config").write_bytes(b"mine")
    try:
        (out / "x").symlink_to(".git", target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create symlinks")
    resume(out, planted("x/config", b"mine"))
    assert (out / ".git/config").read_bytes() == b"mine"


def test_a_file_of_the_crawl_is_written_again(tmp_path):
    """The control: the same entry for a name that a crawl stores does its work."""
    out = tmp_path / "out"
    resume(out, planted("old.html", b"mine"), lambda: (out / "old.html").write_bytes(b"mine"))
    assert (out / "old.html").read_bytes() == b"PLANTEDine"


def test_the_font_pass_stays_in_the_folder(tmp_path):
    out, victim = tmp_path / "out", tmp_path / "outside/victim.css"
    css = b"@font-face{src:url(/bad.woff),url(/good.woff)}"
    victim.parent.mkdir()
    victim.write_bytes(css)

    def plant():
        try:
            (out / "d").symlink_to(victim.parent, target_is_directory=True)
        except OSError:
            pytest.skip("this account may not create symlinks")
        (out / "own.css").write_bytes(css)

    def change(state):
        state["corrupted_fonts"] = [ORIGIN + "/bad.woff"]
        state["visited"] += ["d/victim.css", "own.css"]
        digest = hashlib.sha256(css).hexdigest()
        state["deferred_stylesheets"] = {ORIGIN + "/d/victim.css": digest, ORIGIN + "/own.css": digest}

    resume(out, change, plant)
    assert victim.read_bytes() == css and b"bad.woff" not in (out / "own.css").read_bytes()


@pytest.mark.parametrize(
    "places",
    [
        [(0, 5, 0), (3, 5, 0)],  # overlap
        [(9, 1, 0), (0, 1, 0)],  # backwards
        [(0, 1, 7)],  # no such address
        [(0, 1)],
        [(-1, 1, 0)],
    ],
)
def test_impossible_places_make_the_file_damaged(tmp_path, places):
    def change(state):
        state["external_refs"] = [[EXTERNAL, "x"]]
        state["external_links"] = {"index.html": entry(b"", *places)}

    assert "damaged" in str(resume(tmp_path, change).err)


def test_a_small_progress_file_cannot_blow_up_a_page(tmp_path):
    def change(state):
        state["external_refs"] = [[EXTERNAL, "x" * 10_000]]
        state["external_links"] = {"big.html": entry(b"a" * 50_000, *((n, 1, 0) for n in range(40_000)))}
        state["visited"].append("big.html")

    resume(tmp_path, change, lambda: (tmp_path / "big.html").write_bytes(b"a" * 50_000))
    assert os.path.getsize(tmp_path / "big.html") == 50_000


@pytest.mark.parametrize("stamp", ["99991231235959", "00010101000000"])
def test_a_date_out_of_range_does_not_stop_every_run(tmp_path, stamp):
    Crawl({**SITE, ORIGIN + "/": page('<a href="/gone">x</a><a href="/b">b</a>')}, tmp_path, max_files=1)
    state = json.loads((tmp_path / STATE_FILE).read_text())
    (tmp_path / STATE_FILE).write_text(json.dumps({**state, "original_timestamp": stamp}))
    run = Crawl(SITE, tmp_path)  # a missing file asks for dates around this one
    assert not run.err and (tmp_path / "b.html").exists()


@pytest.mark.parametrize("field", ["queue", "visited"])
def test_half_a_surrogate_pair_is_damage(tmp_path, field):
    run = resume(tmp_path, lambda state: state[field].append(ORIGIN + "/\ud800"))
    assert "damaged" in str(run.err) and not run.urls


def test_a_link_in_place_of_the_progress_file_is_replaced(tmp_path):
    out, outside = tmp_path / "out", tmp_path / "elsewhere.json"
    out.mkdir()
    outside.write_text("{}")
    try:
        (out / STATE_FILE).symlink_to(outside)
    except OSError:
        pytest.skip("this account may not create symlinks")
    run = Crawl(SITE, out, max_files=1)
    assert not run.err and outside.read_text() == "{}" and not (out / STATE_FILE).is_symlink()


def test_one_name_too_long_does_not_keep_the_others_online(tmp_path):
    long = "https://img.other.net/" + "/".join("k" * 190 for _ in range(30)) + ".png"
    r = Crawl({ORIGIN + "/": page(f'<img src="{EXTERNAL}"><img src="{long}">'), EXTERNAL: b"PNG"}, tmp_path)
    assert 'src="cdn.other.net/x.png"' in r["index.html"] and long in r["index.html"]


def test_the_progress_file_names_a_shared_file_once(tmp_path):
    """Pages that name the same files of another host: each was written out in full for every page."""
    images = "".join(f'<img src="https://cdn.other.net/uploads/2019/05/{n}-thumbnail.jpg">' for n in range(50))
    site = {ORIGIN + "/": page(images + "".join(f'<a href="/p{n}">x</a>' for n in range(40)))}
    site.update({f"{ORIGIN}/p{n}": page(images) for n in range(40)})
    Crawl(site, tmp_path, max_files=80)  # none of the images is in the archive
    text = (tmp_path / STATE_FILE).read_text()
    state = json.loads(text)
    assert len(state["external_links"]) == 30 and len(state["external_refs"]) == 50
    assert len(text) < 60_000


def test_a_place_beyond_the_file_does_not_stop_the_run(tmp_path):
    """The next place is counted from the ones before it, and must stay a number that can be saved."""

    def change(state):
        state["external_refs"] = [[ORIGIN + "/", "x" * 16], [EXTERNAL, "y"]]
        state["external_links"] = {"big.html": entry(b"a" * 100, (0, 0, 0), ((1 << 64) - 5, 0, 1))}
        state["visited"].append("big.html")

    run = resume(tmp_path, change, lambda: (tmp_path / "big.html").write_bytes(b"a" * 100))
    assert not run.err and "Could not link" in run.out
    assert (tmp_path / "big.html").read_bytes() == b"a" * 100


def test_half_a_character_in_an_address_makes_the_file_damaged(tmp_path):
    def change(state):
        state["external_refs"] = [["http://a.test/\ud800.png", "x.png"]]

    assert "damaged" in str(resume(tmp_path, change).err)
