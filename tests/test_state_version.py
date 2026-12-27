from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, page


def test_restart_an_old_copy_with_new_names(tmp_path):
    (tmp_path / STATE_FILE).write_text(
        '{"version":1,"complete":false,"wayback_url":"https://web.archive.org/web/20200101000000/http://example.com/",'
        '"start_url":"http://example.com/","original_timestamp":"20200101000000",'
        '"base_url":"http://example.com/","domain":"example.com","visited":["index.html"],'
        '"queue":["http://example.com/b"],"files_downloaded":1,"failed_urls":[],"files_skipped":0,'
        '"corrupted_fonts":[],"path_kinds":{},"kind_by_path":{}}'
    )
    run = Crawl({ORIGIN + "/": page("new")}, tmp_path)
    assert run.originals == [ORIGIN + "/"]
    assert (
        "made by an older version; this one stores files under other names" in run.out and "starting fresh" in run.out
    )
