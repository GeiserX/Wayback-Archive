"""A font inlined in CSS costs memory in proportion to its size."""

import tracemalloc

import pytest

from tests.fake_wayback import ORIGIN, make

FONT = "@font-face{font-family:a;src:url(%sdata:font/woff2;base64," + "A" * 1_000_000 + "%s) format('woff2')}"


@pytest.mark.parametrize("quote", ["", "'"])
@pytest.mark.parametrize("base", ["", f'<base href="{ORIGIN}/sub/">'])
def test_memory(tmp_path, quote, base):
    downloader, _ = make({}, tmp_path)
    css = FONT % (quote, quote) + "p{background:url(a_(1).png)}"
    tracemalloc.start()
    try:
        _, links = downloader._process_html(f"<html><head>{base}<style>{css}</style></head></html>", ORIGIN + "/")
        assert tracemalloc.get_traced_memory()[1] < 30_000_000
    finally:
        tracemalloc.stop()
    assert links == [f"{ORIGIN}/{'sub/' if base else ''}a_(1).png"]
