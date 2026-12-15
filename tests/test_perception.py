"""Tests for perception/spatial helpers (offline, no API calls)."""
import io

from PIL import Image

import server


def test_parse_bbox_basic():
    assert server._parse_bbox("[100,200,300,400]") == [100, 200, 300, 400]
    assert server._parse_bbox("{\"bbox\": [0, 0, 999, 999]}") == [0, 0, 999, 999]
    assert server._parse_bbox("no bbox here") is None


def test_parse_region_bbox_clamps_to_seedream_space():
    assert server._parse_region_bbox("[100,200,300,400]") == [100, 200, 300, 400]
    assert server._parse_region_bbox("[0,0,500,1000]") == [0, 0, 500, 999]
    assert server._parse_region_bbox("[0,0,2000,2000]") == [0, 0, 999, 999]


def test_parse_region_bbox_invalid():
    assert server._parse_region_bbox("not-a-region") is None
    assert server._parse_region_bbox("[500,500,100,100]") is None  # x2<x1
    assert server._parse_region_bbox("") is None


def _mask_bytes(size=(100, 100), white_box=(0, 0, 50, 100)):
    img = Image.new("L", size, 0)
    if white_box:
        img.paste(255, white_box)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_mask_to_bbox_left_half():
    # white left half of a 100x100 mask -> [0,0,499,999] in the 0-999 prompt space
    assert server._mask_to_bbox(_mask_bytes()) == [0, 0, 499, 999]


def test_mask_to_bbox_full_and_empty():
    assert server._mask_to_bbox(_mask_bytes(white_box=None)) is None
    full = Image.new("L", (100, 50), 255)
    buf = io.BytesIO()
    full.save(buf, format="PNG")
    assert server._mask_to_bbox(buf.getvalue()) == [0, 0, 999, 999]


def test_mask_to_bbox_alpha_mask():
    # transparent background with one opaque rectangle -> bbox of the opaque part
    img = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    img.paste((255, 255, 255, 255), (25, 25, 75, 75))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    assert server._mask_to_bbox(buf.getvalue()) == [250, 250, 749, 749]


def test_parse_json_obj():
    assert server._parse_json_obj('{"a": 1}') == {"a": 1}
    assert server._parse_json_obj('```json\n{"passed": true}\n```') == {"passed": True}
    assert server._parse_json_obj('prefix {"passed": false} suffix') == {"passed": False}
    assert server._parse_json_obj("no json") is None
