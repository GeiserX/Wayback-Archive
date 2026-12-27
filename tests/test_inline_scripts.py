"""What an inline script names, the page needs too."""

import pytest

from tests.fake_wayback import ORIGIN, TS, Crawl, page, saved_html

SERVED = "20200102030405"
WOMBAT = f'<script>__wm.init("https://web.archive.org/web");\n  __wm.wombat("{ORIGIN}/","{SERVED}","https://web.archive.org/","web");</script>'


def escaped(url):
    return url.replace("/", "\\/")


class TestReplayAddresses:
    def replay(self, url, capture=SERVED):
        return f"https://web.archive.org/web/{capture}/{url}"

    def crawl(self, out, script, **options):
        site = {ORIGIN + "/blog/": page(f"<script>{script}</script>", WOMBAT), ORIGIN + "/js/emoji.js?ver=5.0": b"1"}
        return Crawl(site, out, url=ORIGIN + "/blog/", **options)

    @pytest.mark.parametrize("capture", [TS, SERVED])
    def test_a_script_of_the_site_in_json_becomes_local(self, tmp_path, capture):
        address = escaped(self.replay(ORIGIN + "/js/emoji.js?ver=5.0", capture))
        crawl = self.crawl(tmp_path, f'window.s = {{"concatemoji":"{address}"}};')
        assert '{"concatemoji":"..\\/js\\/emoji.js?ver=5.0"}' in crawl["blog/index.html"]
        assert (tmp_path / "js/emoji.js").exists()

    def test_it_keeps_the_address_of_the_site_without_relative_links(self, tmp_path):
        address = escaped(self.replay(ORIGIN + "/js/emoji.js"))
        crawl = self.crawl(tmp_path, f'x = "{address}"', make_internal_links_relative=False)
        assert f'x = "{escaped(ORIGIN + "/js/emoji.js")}"' in crawl["blog/index.html"]

    @pytest.mark.parametrize(
        "url", ["https://s.w.org/images/72x72/", "https://cdn.other.com/a.js?b=1\\u0026c=2", ORIGIN + "/wp-json/"]
    )
    def test_any_other_address_is_the_original_again(self, tmp_path, url):
        crawl = self.crawl(tmp_path, f'x = {{"u":"{escaped(self.replay(url))}"}}')
        assert f'x = {{"u":"{escaped(url)}"}}' in crawl["blog/index.html"]

    def test_plain_slashes_and_half_an_address(self, tmp_path):
        script = (
            f'x = ["//web.archive.org/web/{SERVED}js_/https://cdn.other.com/a.js", "{self.replay("http://edge")}" + n]'
        )
        crawl = self.crawl(tmp_path, script)
        assert 'x = ["https://cdn.other.com/a.js", "http://edge" + n]' in crawl["blog/index.html"]

    @pytest.mark.parametrize("assigned", ["location", "window.location.href "])
    def test_a_script_that_redirects_leads_to_the_saved_page(self, tmp_path, assigned):
        crawl = self.crawl(tmp_path, f'{assigned}="{self.replay(ORIGIN + "/intro/")}"')
        assert f'{assigned}="../intro/index.html"' in crawl["blog/index.html"]
        assert ORIGIN + "/intro/" in crawl.originals

    def test_nothing_is_fetched_for_search_engine_metadata(self, tmp_path):
        logo = ORIGIN + "/logo.png"
        body = page(f'<script type="application/ld+json">{{"image":"{self.replay(logo)}"}}</script>', WOMBAT)
        crawl = Crawl({ORIGIN + "/": body}, tmp_path)
        assert f'{{"image":"{logo}"}}' in crawl["index.html"] and crawl.originals == [ORIGIN + "/"]

    def test_the_site_s_own_link_to_another_capture_stays(self, tmp_path):
        link = f'x = "{self.replay("http://old.org/a.js", "20010101000000")}"'
        assert link in self.crawl(tmp_path, link)["blog/index.html"]


def test_other_scripts_stay_as_they_are(tmp_path):
    script = "<script>if (a < b && c) { d = '&amp;'; }</script>"
    assert script in saved_html(tmp_path, script)
