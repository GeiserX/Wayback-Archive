"""Which links the default options keep, drop or repair."""

import re

import pytest

from tests.fake_wayback import ORIGIN, TS, make

BASE = ORIGIN + "/"
OUT = "http://other.test/me"


def replay(url):
    return f"https://web.archive.org/web/{TS}/{url}"


def process(body, tmp_path, **options):
    downloader, _ = make({}, tmp_path, **options)
    html, queued = downloader._process_html(f"<html><body>{body}</body></html>", BASE)
    return html, queued


class TestIconGroups:
    @pytest.mark.parametrize(
        "group",
        [
            '<ul class="sppb-icons-group-list">',
            '<ul class="wp-block-social-links is-layout-flex">',
            '<div class="elementor-social-icons-wrapper elementor-grid">',
            '<div class="sqs-svg-icon--list">',
            '<div class="Social-Icons">',
        ],
    )
    def test_icons_keep_their_link(self, tmp_path, group):
        html, _ = process(f'{group}<li><a href="{replay(OUT)}"><svg></svg></a></li>', tmp_path)
        assert f'href="{OUT}"' in html or f"href={OUT}" in html

    def test_a_class_on_the_body_is_no_group(self, tmp_path):
        downloader, _ = make({}, tmp_path)
        html, _ = downloader._process_html(f'<body class="has-social-icons"><p><a href="{OUT}">x</a></p></body>', BASE)
        assert "other.test" not in html


class TestJumpTargets:
    @pytest.mark.parametrize("target", ['name="note1"', 'id="note1"'])
    def test_a_removed_link_that_others_jump_to_keeps_its_place(self, tmp_path, target):
        html, _ = process(f'<a href="#note1">1</a><a {target} href="{OUT}" target="_blank" rel="me">S</a>', tmp_path)
        assert f"<a {target}>S</a>" in html and "other.test" not in html

    def test_the_whole_anchor_goes_when_asked(self, tmp_path):
        html, _ = process(f'<a id="n" href="{OUT}">Source</a>', tmp_path, remove_external_links_remove_anchors=True)
        assert "Source" not in html


class TestImageMaps:
    AREAS = (
        f'<map name="m"><area shape="rect" href="{OUT}" target="_blank"/><area alt="mail" href="mailto:me@site.test"/>'
        '<area alt="in" href="/news.html#top"/></map>'
    )

    @pytest.mark.parametrize("remove_anchors", [False, True])
    def test_areas_follow_the_link_options(self, tmp_path, remove_anchors):
        html, queued = process(self.AREAS, tmp_path, remove_external_links_remove_anchors=remove_anchors)
        assert '<area shape="rect"/>' in html and '<area alt="mail" href="#"/>' in html
        assert '<area alt="in" href="news.html#top"/>' in html and queued == [ORIGIN + "/news.html"]

    def test_areas_stay_when_links_stay(self, tmp_path):
        keep = {
            "remove_external_links_keep_anchors": False,
            "remove_external_links_remove_anchors": False,
            "remove_clickable_contacts": False,
        }
        html, _ = process(self.AREAS, tmp_path, **keep)
        assert f'href="{OUT}"' in html and 'href="mailto:me@site.test"' in html


class TestFloatingButtons:
    def button(self, url, tmp_path):
        html, queued = process(f'<div class="botonesflotantes"><a href="{replay(url)}">x</a></div>', tmp_path)
        return re.search('href="([^"]*)"', html).group(1), queued

    @pytest.mark.parametrize("url", ["https://www.youtube.com/@chan", "https://maps.test/maps/@41.3,2.1,15z"])
    def test_an_at_sign_is_no_mail_address(self, tmp_path, url):
        assert self.button(url, tmp_path) == (url, [])

    def test_a_mail_address_in_the_path_is_one(self, tmp_path):
        assert self.button("https://example.com/me@site.test", tmp_path) == ("mailto:me@site.test", [])

    def test_a_page_of_the_site_is_saved(self, tmp_path):
        assert self.button(ORIGIN + "/contact.html", tmp_path) == ("contact.html", [ORIGIN + "/contact.html"])


class TestLinksToTheArchive:
    """The site itself linked to a capture: replay put a second prefix in front of the first."""

    OLD = "https://web.archive.org/web/20010101000000/http://example.com/"

    @pytest.mark.parametrize("tag", ['a class="btn"', 'area class="btn"'])
    def test_only_the_prefix_of_the_replay_goes(self, tmp_path, tag):
        html, queued = process(f'<{tag} href="{replay(self.OLD)}">2001</a>', tmp_path)
        assert f'href="{self.OLD}"' in html and queued == []
