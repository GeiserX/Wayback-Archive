from tests.fake_wayback import ORIGIN, Crawl, page


def test_show_nested_start_path_after_resume(tmp_path):
    url = ORIGIN + "/blog/post"
    site = {url: page('<a href="/more">more</a>'), ORIGIN + "/more": page("done")}
    first = Crawl(site, tmp_path, url=url, max_files=1)
    second = Crawl(site, tmp_path, url=url)
    for result in (first, second):
        assert f"Open: {tmp_path / 'blog/post.html'}\n" in result.out
