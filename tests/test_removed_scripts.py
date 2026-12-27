"""Trackers and Wayback's own files go; the site's scripts stay and still run."""

import pytest
from bs4 import BeautifulSoup

from tests.fake_wayback import ORIGIN, REPLAY, Crawl, page, saved_html

GA = "var _gaq = _gaq || []; _gaq.push(['_setAccount', 'UA-1']);"
QUANTCAST = """var _qevents = _qevents || []; (function() { var elem = document.createElement('script');
elem.src = (document.location.protocol == "https:" ? "https://secure" : "http://edge") + ".quantserve.com/quant.js"; })();"""
RUFFLE = 'window.RufflePlayer=window.RufflePlayer||{};window.RufflePlayer.config={"autoplay": "on", "showSwfDownload": true};'


class TestTrackers:
    @pytest.mark.parametrize(
        "tag",
        [
            '<noscript><iframe src="https://www.googletagmanager.com/ns.html?id=GTM-1"></iframe></noscript>',
            '<img src="https://www.facebook.com/tr?id=1&ev=PageView">',
            '<img src="https://www.google-analytics.com/__utm.gif?a=1">',
            f'<img src="{REPLAY}im_/https://pixel.quantserve.com/pixel/p-1.gif">',
            "<script>s.src='https://connect.facebook.net/en_US/fbevents.js';</script>",
            f"<script>{QUANTCAST}</script><script>_qevents.push( {{ qacct:'p-1'}} );</script>",
            f"<script>{GA}</script>",
            '<script>// <![CDATA[\n _uacct = "UA-1";\n urchinTracker();\n// ]]></script>',
            '<script>try { var pageTracker = _gat._getTracker("UA-1"); } catch(err) {}</script>',
        ],
    )
    def test_each_goes_by_default_and_stays_when_asked(self, tmp_path, tag):
        gone = BeautifulSoup(saved_html(tmp_path / "off", tag), "lxml")
        assert gone.find(["script", "iframe", "img"]) is None
        kept = BeautifulSoup(saved_html(tmp_path / "on", tag, remove_trackers=False), "lxml")
        count = len(BeautifulSoup(tag, "lxml").find_all(["script", "iframe", "img"]))
        assert len(kept.find_all(["script", "iframe", "img"])) == count > 0

    def test_a_chart_on_a_stats_host_is_no_tracker(self, tmp_path):
        assert "chart.png" in saved_html(tmp_path, '<img src="https://stats.example.org/chart.png">')

    def test_a_ping_goes(self, tmp_path):
        html = saved_html(tmp_path, '<a href="/b" ping="https://t.example.org/p">b</a>')
        assert "ping" not in html and 'href="b.html"' in html

    def test_a_site_script_that_reports_an_event_stays_and_can_run(self, tmp_path):
        own = "function openTab() { show(); _gaq.push(['_trackEvent', 'tab']); }"
        soup = BeautifulSoup(saved_html(tmp_path, f"<script>{GA}</script><script>{own}</script>"), "lxml")
        assert [s.string for s in soup.find_all("script")] == ["window._gaq = window._gaq || [];", own]

    def test_a_click_handler_finds_the_function_it_calls(self, tmp_path):
        html = saved_html(
            tmp_path,
            """<a href="/b" onclick="ga('send', 'event')">b</a><script>window.GoogleAnalyticsObject='ga'</script>""",
        )
        assert "window.ga = window.ga || function () {" in html

    def test_a_page_without_trackers_gets_no_stand_in(self, tmp_path):
        own = "<script>function ga() {} ga();</script>"
        assert saved_html(tmp_path, own).count("<script>") == 1

    def test_the_own_host_counts_without_its_port(self, tmp_path):
        site = {"http://stats.example.com:8080/": page('<script src="http://stats.example.com:8080/app.js"></script>')}
        assert 'src="app.js"' in Crawl(site, tmp_path, url="http://stats.example.com:8080/")["index.html"]


class TestWaybackFiles:
    def test_the_settings_of_its_ruffle_go_with_it(self, tmp_path):
        ruffle = "https://web-static.archive.org/_static/ruffle/0.7.1/ruffle.js"
        html = saved_html(tmp_path, f'<script>{RUFFLE}</script>\n<script src="{ruffle}"></script>')
        assert "<script" not in html

    def test_settings_of_the_site_s_own_ruffle_stay(self, tmp_path):
        html = saved_html(tmp_path, f'<script>{RUFFLE}</script><script src="/lib/ruffle.js"></script>')
        assert RUFFLE in html and 'src="lib/ruffle.js"' in html

    @pytest.mark.parametrize("prefix", ["", "/", f"{REPLAY}js_/{ORIGIN}/"])
    @pytest.mark.parametrize("name", ["lib/ruffle.js", "wombat.js", "_static/app.js"])
    def test_a_script_of_the_site_with_such_a_name_stays(self, tmp_path, prefix, name):
        assert f'src="{name}"' in saved_html(tmp_path, f'<script src="{prefix}{name}"></script>')

    def test_a_stylesheet_of_the_site_with_such_a_name_stays(self, tmp_path):
        assert "banner-styles.css" in saved_html(tmp_path, "", '<link rel="stylesheet" href="/css/banner-styles.css">')

    def test_a_script_that_names_a_static_folder_stays(self, tmp_path):
        assert "assetPath" in saved_html(tmp_path, "<script>window.assetPath = '/_static/js/';</script>")

    def test_a_host_that_only_ends_in_archive_org_is_another_site(self, tmp_path):
        url = "http://folkarchive.org/"
        crawl = Crawl({url: page(f'<script src="{url}menu.js"></script>')}, tmp_path, url=url)
        assert 'src="menu.js"' in crawl["index.html"]

    def test_a_link_to_a_page_of_archive_org_stays(self, tmp_path):
        assert "details" in saved_html(tmp_path, "", '<link rel="me" href="https://archive.org/details/x">')
