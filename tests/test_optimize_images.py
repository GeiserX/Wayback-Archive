"""--optimize-images never changes what an image looks like."""

import io
import struct
import warnings
import zlib

import pytest
from PIL import Image

from tests.fake_wayback import ORIGIN, Crawl, make, page


def png(depth, colour, row, transparent):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    header = struct.pack(">IIBBBBB", 256, 256, depth, colour, 0, 0, 0)
    pixels = zlib.compress((b"\0" + row) * 256, 0)
    chunks = chunk(b"IHDR", header) + chunk(b"tRNS", transparent) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + chunks


def saved(image, kind):
    file = io.BytesIO()
    image.save(file, kind)
    return file.getvalue()


def small_frame():
    """A 200x200 frame on a 300x260 canvas, padded so that a new file would be smaller."""
    data = bytearray(saved(Image.new("P", (200, 200), 1), "GIF"))
    data[6:10] = struct.pack("<HH", 300, 260)
    return bytes(data[:-1]) + b"!\xfe" + (b"\xff" + b"x" * 255) * 20 + b"\0;"


KEPT = {
    "grey, 2 bits": (png(2, 0, b"\x1b" * 64, b"\0\1"), "PNG"),
    "grey, 4 bits": (png(4, 0, b"\x1e" * 128, b"\0\x0e"), "PNG"),
    "RGB, 16 bits": (png(16, 2, b"\xc0\xc1" * 768, b"\xc0\xc1" * 3), "PNG"),
    "CMYK": (saved(Image.effect_noise((256, 256), 90).convert("CMYK"), "JPEG"), "JPEG"),
    "a frame on a larger canvas": (small_frame(), "GIF"),
}


@pytest.mark.parametrize("content, kind", KEPT.values(), ids=KEPT.keys())
def test_kept_because_a_new_file_would_look_different(out, content, kind):
    assert Image.open(io.BytesIO(content)).format == kind
    assert make({}, out, optimize_images=True)[0]._optimize_image(content, kind) == content


def test_a_plain_transparent_png_is_still_made_smaller(out):
    content = png(8, 0, b"\x05\x06" * 128, b"\0\5")
    result = make({}, out, optimize_images=True)[0]._optimize_image(content, "PNG")
    before, after = (Image.open(io.BytesIO(data)).convert("RGBA").tobytes() for data in (content, result))
    assert len(result) < len(content) and before == after


def test_a_large_image_prints_no_library_warning(out, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 40_000)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = make({}, out, optimize_images=True)[0]._optimize_image(png(8, 0, b"\5" * 256, b"\0\5"), "PNG")
    assert len(result) < 2000


def test_an_error_says_that_the_original_is_kept(out):
    broken = saved(Image.effect_noise((256, 256), 90), "JPEG")[:900]
    site = {ORIGIN + "/": page('<img src="a.jpg">'), ORIGIN + "/a.jpg": broken}
    run = Crawl(site, out, optimize_images=True)
    line = next(line for line in run.out.splitlines() if "Error optimizing image: " in line)
    assert line.endswith("The original is kept.") and (out / "a.jpg").read_bytes() == broken
