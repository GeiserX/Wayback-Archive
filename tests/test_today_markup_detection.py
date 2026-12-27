"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

from tests.fake_wayback import ORIGIN, Crawl


def test_leading_comment(out):
    assert len(Crawl({ORIGIN + "/": b"<!-- c --><html><body>x</body></html>"}, out).urls) == 2


def test_xml_declaration(out):
    x = '<?xml version="1.0"?><!DOCTYPE html><html><body><a href="/b">b</a></body></html>'
    r = Crawl({ORIGIN + "/": x}, out)
    assert r["index.html"] == x and set(r.originals) == {ORIGIN + "/"} and (r.err is None)
