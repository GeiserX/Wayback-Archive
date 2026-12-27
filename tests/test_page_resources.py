"""What a saved page can load without the network."""

import pytest

from tests.fake_wayback import ORIGIN, URL, Crawl, make, page, saved_html


@pytest.mark.parametrize("scope", ["single_page", "stay_in_path"])
def test_frames_render_without_following_navigation(out, scope):
    start = ORIGIN + "/club/"
    site = {
        start: b'<frameset><frame src="/nav/menu.html"></frameset>',
        ORIGIN + "/nav/menu.html": page('<iframe src="/part"></iframe><a href="/elsewhere">More</a>'),
        ORIGIN + "/part": page("content"),
    }
    run = Crawl(site, out, url=start, **{scope: True})
    assert run.originals == list(site)
    assert 'src="../part.html"' in run["nav/menu.html"]
    assert "elsewhere" not in run["nav/menu.html"]


def test_module_specifiers_and_absolute_url_constructor(out):
    src = URL + "lib.js"
    html = saved_html(
        out,
        f"""<script type="importmap">{{"imports":{{"app":"{src}"}}}}</script>
    <script type="module">import "{src}"; new URL("{src}");</script>""",
        site={ORIGIN + "/lib.js": b"export {}"},
    )
    assert html.count('"./lib.js"') == 2
    assert 'new URL("http://example.com/lib.js")' in html


def test_site_scripts_can_call_removed_trackers(out):
    html = saved_html(
        out,
        '<script src="https://www.google-analytics.com/ga.js"></script><script src="menu.js"></script>',
        site={ORIGIN + "/menu.js": b"window.ga(); dataLayer.push({})"},
    )
    for name in ("ga", "gtag", "fbq", "_gaq", "dataLayer"):
        assert f"window.{name} =" in html


def test_google_click_callbacks_are_scheduled(out):
    html = saved_html(out, '<script src="https://www.google-analytics.com/ga.js"></script><script>ga();gtag()</script>')
    assert "hitCallback" in html and "event_callback" in html and "setTimeout(" in html


def test_replay_links_restore_the_original_address(out):
    html = saved_html(out, f'<a href="{URL}info#part">Info</a>', make_internal_links_relative=False, make_non_www=False)
    assert 'href="http://example.com/info#part"' in html


def test_body_attributes_survive_an_early_end_to_the_head(out):
    raw = b'<html><head><script>let s="<body id=fake>"</script><div>Spacer</div></head><body id="home" class="light wide">A</body></html>'
    html = Crawl({ORIGIN + "/": raw}, out)["index.html"]
    assert '<body class="light wide" id="home">' in html


def test_inline_jquery_fallback_loads_the_sites_copy(out):
    start = ORIGIN + "/docs/"
    fallback = r"""<script>window.jQuery || document.write('<script src="/js/jquery.js"><\/script>')</script>"""
    run = Crawl({start: page(fallback), ORIGIN + "/js/jquery.js": b"window.jQuery = {}"}, out, url=start)
    assert run.originals == [start, ORIGIN + "/js/jquery.js"]
    assert 'src="../js/jquery.js"' in run["docs/index.html"]


def test_external_menu_keeps_its_styling_without_a_click_target(out):
    html = saved_html(out, '<a class="item" href="https://other.org/" onclick="go()">Menu</a>')
    assert '<a class="item"' in html and "href=" not in html and "onclick=" not in html


def test_a_second_jquery_guard_is_false_after_the_fallback(out):
    fallback = r"""<script>window.jQuery || document.write('<script src="/js/jquery.js"><\/script>')</script>"""
    body = fallback + fallback.replace("jquery.js", "jquery-ui.js")
    run = Crawl({ORIGIN + "/": page(body), ORIGIN + "/js/jquery.js": b"window.jQuery = {}"}, out)
    assert run.originals == [ORIGIN + "/", ORIGIN + "/js/jquery.js"]


@pytest.mark.parametrize("base", ["", "http://www.example.com/"])
def test_single_page_recognizes_its_sections_and_index(out, base):
    url = "http://www.example.com/"
    run = Crawl(
        {url: page('<a href="#a">a</a><a href="/index.html#b">b</a>', f'<base href="{base}">')},
        out,
        url=url,
        single_page=True,
    )
    assert 'href="#a"' in run["index.html"] and 'href="index.html#b"' in run["index.html"]


@pytest.mark.parametrize("scope", ["single_page", "stay_in_path"])
def test_scope_includes_media_and_excludes_unfetched_references(out, scope):
    start = ORIGIN + "/docs/"
    body = f"""<video src="/movie"><source src="/clip"></video><object data="/object"></object>
        <img src="/skip.jpg" srcset="/skip.png 2x"><script src="/skip.js"></script>
        <iframe src="/skip.html"></iframe><a href="/skip">Link</a>
        <div data-href="/other" style="background:url(/skip.gif)"></div>
        <script>location.href = "{URL}next"</script>"""
    head = """<link rel="icon" href="/icon"><link rel="stylesheet" href="/skip.css">
        <meta http-equiv="refresh" content="3;url=/next">"""
    assets = {ORIGIN + "/" + name: b"abc" for name in ("movie", "clip", "object", "icon")}
    run = Crawl({start: page(body, head), **assets}, out, url=start, exclude=["/skip"], **{scope: True})
    html = run["docs/index.html"]
    assert set(run.originals) == {start, *assets}
    assert html.count(ORIGIN + "/skip") == 6 and html.count(ORIGIN + "/next") == 2
    assert ORIGIN + "/other" in html and "<a>Link</a>" in html


def test_a_feed_link_does_not_load_a_resource(out):
    html = saved_html(
        out,
        "",
        '<link rel="alternate" type="application/rss+xml" href="/feed.rss">',
        single_page=True,
        site={ORIGIN + "/feed.rss": b"feed"},
    )
    assert ORIGIN + "/feed.rss" in html and not (out / "feed.rss").exists()


@pytest.mark.parametrize("options", [{}, {"external_assets": False}, {"exclude": ["squarespace|fonts[.]"]}])
def test_unsaved_cdn_files_keep_their_addresses(out, options):
    css = "https://fonts.googleapis.com/css?family=A"
    font = "https://fonts.gstatic.com/s/a.woff2"
    photo = "https://images.squarespace-cdn.com/a.jpg"
    script = "https://static1.squarespace.com/a.js"
    head = f'<link rel="stylesheet" href="{css}"><style>@font-face{{src:url({font})}}</style>'
    run = Crawl({ORIGIN + "/": page(f'<img src="{photo}"><script src="{script}"></script>', head)}, out, **options)
    if options:
        assert run.originals == [ORIGIN + "/"]
    assert all(u in run["index.html"] for u in (css, font, photo, script))


def test_site_code_and_json_can_mention_trackers(out):
    html = saved_html(
        out,
        """<script>App._setAccount = function() {}</script>
        <script type="application/json">{"post":"fbevents.js"}</script>
        <script>/* google-analytics.com/ga.js */ function slide(){}</script>""",
    )
    assert "_setAccount" in html and "post" in html and "slide" in html


def test_ads_can_be_kept_independently_of_tracker_pixels(out):
    html = saved_html(
        out,
        '<img src="https://ad.doubleclick.net/banner.gif"><iframe src="https://pagead2.googlesyndication.com/x"></iframe>',
        remove_ads=False,
    )
    assert "banner.gif" in html and "googlesyndication" in html


def test_subdomains_of_the_archived_site_are_not_ad_hosts(out):
    html = saved_html(
        out,
        '<img src="https://ads.example.com/photo.jpg"><script src="https://stats.example.com/app.js"></script><img src="https://ads.other.org/banner.jpg">',
        external_assets=False,
    )
    assert "photo.jpg" in html and "app.js" in html and "banner.jpg" not in html


def test_contact_with_leading_whitespace(out):
    assert 'href="mailto:shop@example.com"' in saved_html(
        out, '<a href=" mailto:shop@example.com">Shop</a>', remove_clickable_contacts=False
    )


def test_site_names_can_contain_wayback_words(out):
    html = saved_html(
        out,
        """<div id="cwm-toolbar">Menu</div><script>var news_archive_analytics=1;</script><script>load('/js/wombat.js')</script>""",
    )
    assert "Menu" in html and "news_archive_analytics" in html and "wombat.js" in html


def test_carbon_ads_follow_the_ad_option(out):
    body = '<script src="https://cdn.carbonads.com/carbon.js"></script>'
    assert "carbon.js" not in saved_html(out / "off", body)
    assert "carbon.js" in saved_html(out / "on", body, remove_ads=False)


def test_yahoo_store_referrer(out):
    body = """<script>if(document.referrer){(new Image).src="http://redirect1.vip.store.yahoo.com/cgi-bin/referadd?r="+escape(document.referrer);}</script>"""
    assert "referadd" not in saved_html(out / "off", body)
    assert "referadd" in saved_html(out / "on", body, remove_trackers=False)


def test_original_newsgroup_address(out):
    html = saved_html(
        out, '<a href="/web/20220101000000/news:comp.lang.python">Discuss</a>', remove_external_links_keep_anchors=False
    )
    assert 'href="news:comp.lang.python"' in html


def test_minified_attribute_keeps_a_line_break_inside_the_address(out):
    from bs4 import BeautifulSoup

    html = saved_html(out, '<img src="https://img.other.org/&#10;photo.png">', optimize_html=True)
    assert BeautifulSoup(html, "lxml").img["src"] == "https://img.other.org/\nphoto.png"


def test_font_cleanup_does_not_form_a_style_end_tag(out):
    dl, _ = make({}, out)
    rule = '@font-face{font-family:"</sty/**/le>";src:url(a.eot),url(b.woff)}'
    assert dl._remove_legacy_font_formats_from_css(rule) == rule
    dl.corrupted_fonts.add(ORIGIN + "/a.eot")
    assert dl._remove_corrupted_fonts_from_css(rule) == rule


def test_a_conditional_comment_stays_one_comment(out):
    body = "<!--[if IE]><img src=/web/20200101000000/http://other.test/banner--)>Caption<![endif]-->"
    assert saved_html(out, body).count("-->") == 1


def test_image_set_in_comment_keeps_later_strings(out):
    dl, _ = make({}, out)
    css = '/* image-set( */ p{font-family:"Courier New"}'
    assert dl._rewrite_css_urls(css, ORIGIN, ORIGIN) == css


def test_site_initialization_owns_static(out):
    body = "<script>window.Static=window.Static||{enabled:true}; use(Static.enabled)</script>"
    assert "SQUARESPACE_CONTEXT" not in saved_html(out, body)


def test_css_nulls_cannot_alias_a_hidden_string(out):
    dl, _ = make({}, out)
    css = 'p{content:"url(sample.png)"}b{content:"\x000\x00"}'
    assert dl._rewrite_css_urls(css, ORIGIN, ORIGIN) == css.replace("\x00", "\ufffd")


@pytest.mark.parametrize("name", ["a)b.png", "O'Brien.png", "file(2).png"])
def test_quoted_css_reference_uses_its_own_closing_quote(out, name):
    dl, _ = make({}, out)
    css = f'url("{ORIGIN}/{name}")'
    assert dl._extract_css_urls(css, ORIGIN) == [ORIGIN + "/" + name]
    assert dl._rewrite_css_urls(css, ORIGIN, ORIGIN) == "url(" + dl._css_token(name) + ")"


@pytest.mark.parametrize(
    ("value", "name"), [(r"one\ two.png", "one two.png"), (r"a\)b.png", "a)b.png"), (r"caf\e9.png", "café.png")]
)
def test_css_escapes_are_decoded_before_resolving_a_path(out, value, name):
    dl, _ = make({}, out)
    css = f"url(/{value})"
    assert dl._extract_css_urls(css, ORIGIN) == [ORIGIN + "/" + name]
    assert dl._rewrite_css_urls(css, ORIGIN, ORIGIN) == "url(" + dl._encode_link_path(name) + ")"


def test_unrelated_style_does_not_look_up_previous_fonts(out, monkeypatch):
    dl, _ = make({}, out, max_files=10)
    dl._check_and_remove_corrupted_fonts_in_css("@font-face{src:url(/f.woff)}", ORIGIN)
    assert dl._probed_fonts
    monkeypatch.setattr(dl, "_tracking_key", lambda url: pytest.fail("repeated font lookup"))
    dl._check_and_remove_corrupted_fonts_in_css("a{}", ORIGIN)


def test_nested_media_sources_belong_to_their_own_video(out):
    html = saved_html(
        out,
        '<video crossorigin="anonymous"><source src="/a.mp4"><video crossorigin="anonymous"><source src="/b.mp4"><source src="https://other.test/c.mp4"></video></video>',
    )
    assert html.count("crossorigin") == 1


def test_archive_scripts_skip_the_sibling_search(out, monkeypatch):
    from bs4 import Tag

    monkeypatch.setattr(Tag, "find_previous_sibling", lambda tag: pytest.fail("unexpected sibling scan"))
    html = saved_html(out, '<!--note--><script src="//archive.org/x.js"></script>' * 10)
    assert "x.js" not in html


def test_removing_siblings_does_not_scan_for_each_one(out, monkeypatch):
    from bs4 import Tag

    real = Tag.index
    calls = []

    def index(tag, child):
        calls.append(child)
        return real(tag, child)

    monkeypatch.setattr(Tag, "index", index)
    html = saved_html(
        out,
        '<i>OK</i><base href="/"><!--wayback--><img src="//google-analytics.com/a"><script src="//archive.org/x.js"></script>'
        * 50,
    )
    assert html.count("<i>OK</i>") == 50 and "<img" not in html and "<base" not in html and "wayback" not in html
    assert len(calls) < 10


def test_a_scope_limit_applies_to_html_in_objects_and_comments(out):
    body = f"""<object data="/other.html"></object>
        <!--[if IE]><a href="{URL}about">More</a><![endif]-->"""
    run = Crawl({ORIGIN + "/": page(body)}, out, single_page=True)
    assert run.originals == [ORIGIN + "/"]
    assert ORIGIN + "/other.html" in run["index.html"] and ORIGIN + "/about" in run["index.html"]


def test_a_frame_chain_stops_at_the_same_depth_after_resume(out):
    site = {ORIGIN + f"/{n}.html": page(f'<iframe src="/{n + 1}.html"></iframe>') for n in range(10)}
    options = dict(url=ORIGIN + "/0.html", single_page=True)
    first = Crawl(site, out, max_files=4, **options)
    second = Crawl(site, out, **options)
    assert first.originals + second.originals == list(site)[:9]
    assert 'src="http://example.com/9.html"' in second["8.html"]


def test_a_site_can_load_a_facebook_sdk_without_the_pixel(out):
    html = saved_html(out, """<script>load("https://connect.facebook.net/en_US/sdk.js")</script>""")
    assert "sdk.js" in html
