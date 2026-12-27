from tests.fake_wayback import ORIGIN, make


def test_module_script_modifier(out):
    assert "js_/" in make({}, out)[0]._convert_to_wayback_url(ORIGIN + "/a.mjs")
