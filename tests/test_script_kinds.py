"""A file without a type in its address is what its element says."""

import pytest

from tests.fake_wayback import ORIGIN, Crawl, page


@pytest.mark.parametrize("opening", ["/* licence */", "var a='<svg></svg>';", "@media", "<?xml"])
def test_a_script_without_a_file_type_stays_a_script(tmp_path, opening):
    script = f"{opening}\n// the feed\nready('https://web.archive.org/web/20200101000000/http://other.test/a')".encode()
    site = {ORIGIN + "/": page('<script src="/bundles/site"></script>'), ORIGIN + "/bundles/site": script}
    run = Crawl(site, tmp_path, minify_css=True)
    assert run["bundles/site.js"] == f"{opening}\n// the feed\nready('http://other.test/a')"


def test_a_page_in_the_place_of_a_script_is_no_script(tmp_path):
    site = {ORIGIN + "/": page('<script src="/x"></script>'), ORIGIN + "/x": page("not found")}
    assert "Files failed: 1" in Crawl(site, tmp_path).out
