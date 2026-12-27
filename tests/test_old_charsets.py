"""Text in the charsets of old sites reaches the copy, in pages and in what they load."""

import json

import pytest

from tests.fake_wayback import ORIGIN, STATE_FILE, Crawl, make

HEBREW, THAI = "שלום עולם", "สวัสดี"


def decode(tmp_path, data, charset=None, **kwargs):
    downloader, _ = make({}, tmp_path)
    return downloader._decode_text(data, charset, **kwargs)


class TestLabels:
    @pytest.mark.parametrize(
        ("label", "codec", "text"),
        [
            ("gb2312", "gbk", "中文网页 朱镕基"),
            ("GBK", "gb18030", "中文网页 㐀"),
            ("shift_jis", "cp932", "日本語のページ ①"),
            ("x-sjis", "cp932", "日本語のページ"),
            ("euc-kr", "cp949", "한국어 똠"),
            ("ks_c_5601-1987", "cp949", "한국어 똠"),
            ("windows-874", "cp874", THAI),
            ("tis-620", "cp874", THAI),
            ("iso-8859-8-i", "iso8859-8", HEBREW),
            ("iso-2022-jp", "iso2022_jp", "日本語のページ"),
            ("windows-1251", "cp1251", "Привет"),
            ("euc-jp", "euc_jp", "日本語"),
        ],
    )
    def test_read_as_browsers_do(self, tmp_path, label, codec, text):
        assert decode(tmp_path, text.encode(codec), label) == text
        page = f'<meta charset="{label}"><p>{text}'
        assert decode(tmp_path, page.encode(codec), is_html=True) == page

    def test_a_stray_byte_costs_itself_only(self, tmp_path):
        assert decode(tmp_path, "日本語のページ".encode("euc_jp") + b"\xff.", "euc-jp") == "日本語のページ\ufffd."

    @pytest.mark.parametrize("label", ["iso-8859-1", "windows-1252", "utf-8", "utf-16", "undefined", "hex", "none"])
    def test_these_labels_still_end_in_windows_1252(self, tmp_path, label):
        assert decode(tmp_path, b"caf\xe9 \x81", label) == "café \x81"

    def test_a_wrong_iso_2022_jp_label_leaves_utf_8_alone(self, tmp_path):
        assert decode(tmp_path, "Página".encode(), "iso-2022-jp") == "Página"

    def test_the_lines_of_wayback_do_not_push_the_declaration_out_of_reach(self, tmp_path):
        added = "<head><script>" + "x" * 1400 + "</script><!-- End Wayback Rewrite JS Include -->"
        page = f'{added}<meta name="description" content="{"d" * 900}"><meta charset="windows-1251"><p>Привет'
        assert decode(tmp_path, page.encode("cp1251"), is_html=True) == page


class TestScriptsAndStylesheets:
    SCRIPT = "document.write('Привет')"
    STYLE = "a:before{content:'Привет'}"

    def site(self, head, charset="windows-1251"):
        page = f'<html><head><meta charset="{charset}">{head}</head><body>Привет</body></html>'
        return {
            ORIGIN + "/": page.encode(charset),
            ORIGIN + "/menu.js": self.SCRIPT.encode("cp1251"),
            ORIGIN + "/a.css": self.STYLE.encode("cp1251"),
        }

    TAGS = '<script{0} src="menu.js"></script><link{0} rel="stylesheet" href="a.css">'

    def check(self, tmp_path):
        assert "Привет" in (tmp_path / "menu.js").read_text(encoding="utf-8")
        assert "Привет" in (tmp_path / "a.css").read_text(encoding="utf-8")

    def test_they_have_the_charset_of_their_page(self, tmp_path):
        make(self.site(self.TAGS.format("")), tmp_path)[0].download()
        self.check(tmp_path)

    def test_the_charset_attribute_counts_first(self, tmp_path):
        make(self.site(self.TAGS.format(' charset="windows-1251"'), "utf-8"), tmp_path)[0].download()
        self.check(tmp_path)

    def test_a_resumed_run_still_knows_it(self, tmp_path):
        site = self.site(self.TAGS.format(""))
        make(site, tmp_path, max_files=1)[0].download()
        saved = json.loads((tmp_path / STATE_FILE).read_text())
        assert saved["charset_hints"] == {"menu.js": "cp1251", "a.css": "cp1251"}
        make(site, tmp_path)[0].download()
        self.check(tmp_path)

    def test_a_state_without_the_field_still_loads(self, tmp_path):
        site = self.site(self.TAGS.format(' charset="utf-8"'))
        make(site, tmp_path, max_files=1)[0].download()
        assert "charset_hints" not in json.loads((tmp_path / STATE_FILE).read_text())
        _, seen = again = make(site, tmp_path)
        again[0].download()
        assert len(seen) == 2


@pytest.mark.parametrize(
    "label, body, text",
    [
        ("big5", "宏碁電腦公司".encode("big5hkscs"), "宏碁電腦公司"),
        ("x-x-big5", "在這裏面".encode("big5hkscs"), "在這裏面"),
        ("euc-jp", "第①回㈱Ⅲ".encode("euc_jis_2004"), "第①回㈱Ⅲ"),
        ("iso-2022-jp", b"\x1b$BEl5~-!F|K\\8l\x1b(B ok", "東京①日本語 ok"),
        ("iso-2022-jp", b"\x1b$B-!\x1b(J \x1b(I12\x1b(B", "① ｱｲ"),
        ("iso-8859-9", b"\xddstanbul\x92un \x80", "İstanbul’un €"),
        ("iso-8859-11", b"\x93\xa1\x94", "“ก”"),
        ("x-gbk", "中文€".encode("gb18030"), "中文€"),
        ("windows-949", "한국똠".encode("cp949"), "한국똠"),
        ("x-cp1251", "Привет".encode("cp1251"), "Привет"),
        ("koi8", "Привет".encode("koi8-r"), "Привет"),
        ("x-mac-cyrillic", "Привет".encode("mac-cyrillic"), "Привет"),
    ],
)
def test_as_browsers_read_it(tmp_path, label, body, text):
    dl, _ = make({}, tmp_path)
    assert dl._decode_text(body, label) == text


@pytest.mark.parametrize("wide, narrow", [("euc_jis_2004", "euc_jp"), ("cp1254", "iso8859-9"), ("cp874", "iso8859-11")])
def test_ordinary_text_reads_as_before(wide, narrow):
    for first in range(0xA1, 0xFF):
        for second in range(0xA1, 0xFF):
            try:
                expected = bytes((first, second)).decode(narrow)
            except UnicodeDecodeError:
                continue
            assert bytes((first, second)).decode(wide) == expected


RUSSIAN = "<html><body>Привет, мир! Старый сайт</body></html>"


@pytest.mark.parametrize(
    "body, headers, text",
    [
        (RUSSIAN.encode("cp1251"), {"x-archive-guessed-charset": "windows-1251"}, "Привет"),
        (RUSSIAN.encode("cp1251"), {"x-archive-guessed-charset": "utf-8"}, "Ïðèâåò"),
        (
            RUSSIAN.encode("cp1251"),
            {"Content-Type": "text/html; charset=koi8-r", "x-archive-guessed-charset": "x"},
            "оПХБЕР",
        ),
        (
            "<html><body>café “q” é</body></html>".encode() + b"\x92",
            {"x-archive-guessed-charset": "windows-1251"},
            "café",
        ),
        (RUSSIAN.encode("utf-16-le"), {"Content-Type": "text/html; charset=utf-16le"}, "Привет"),
        (RUSSIAN.encode("utf-16-be"), {"Content-Type": "text/html; charset=utf-16be"}, "Привет"),
        (RUSSIAN.encode("utf-16"), {"Content-Type": "text/html; charset=utf-16"}, "Привет"),
    ],
)
def test_a_charset_that_only_the_headers_give(tmp_path, body, headers, text):
    run = Crawl({ORIGIN + "/": (200, body, headers)}, tmp_path)
    assert text in run["index.html"]
