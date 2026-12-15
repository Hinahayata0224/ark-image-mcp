"""Image loading, normalization and region helper tests (offline)."""
import base64
import io
import os

import pytest
from PIL import Image

from ark_image_mcp import config, media


def _make_img(size=(200, 150), fmt="JPEG", color=(120, 80, 200), exif_orient=None):
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    if exif_orient is not None:
        exif = Image.Exif()
        exif[0x0112] = exif_orient
        img.save(buf, format=fmt, exif=exif)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


class _FakeResp:
    def __init__(self, content, status=200, ct="image/jpeg"):
        self.content = content
        self.status_code = status
        self.headers = {"Content-Type": ct}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


# ---------- size validation ----------

def test_sizes():
    for size in ("1K", "1.5K", "2K", "4K", "2048x1366", "1366x2048", "1024x1536"):
        assert media.is_valid_size(size)
    assert not media.is_valid_size("1024x683")   # area < 921600
    assert not media.is_valid_size("500x500")    # side < 512
    assert not media.is_valid_size("5000x1000")  # side > 4096
    assert not media.is_valid_size("2K-landscape")
    assert not media.is_valid_size("abc")
    assert not media.is_valid_size("")


# ---------- encode/compress ----------

def test_small_image_unchanged():
    data = _make_img()
    out, modified = media.maybe_compress(data)
    assert modified is False
    assert out == data


def test_large_image_downscaled():
    data = _make_img((6000, 4000))
    out, modified = media.maybe_compress(data)
    assert modified is True
    assert Image.open(io.BytesIO(out)).size == (3000, 2000)


def test_exif_orientation_applied():
    data = _make_img((3000, 2000), exif_orient=8)
    out, modified = media.maybe_compress(data)
    assert modified is True
    assert Image.open(io.BytesIO(out)).size == (2000, 3000)


def test_data_uri_mime_and_roundtrip():
    jpg = _make_img(fmt="JPEG")
    uri = media.to_base64_data_uri(jpg)
    assert uri.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(uri.split(",", 1)[1]) == jpg
    png = _make_img(fmt="PNG")
    assert media.to_base64_data_uri(png).startswith("data:image/png;base64,")


def test_rgba_png_downscales_and_displays_as_jpeg():
    buf = io.BytesIO()
    Image.new("RGBA", (120, 90), (255, 0, 0, 128)).save(buf, format="PNG")
    raw = buf.getvalue()
    assert media.downscale_uri(raw).startswith("data:image/jpeg;base64,")
    out = media.to_display_jpeg(raw)
    assert out[:2] == b"\xff\xd8"


def test_flatten_composites_alpha_on_white():
    img = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
    flat = media.flatten_to_rgb(img)
    assert flat.mode == "RGB"
    assert flat.getpixel((0, 0)) == (255, 255, 255)


# ---------- saving/downloading ----------

def test_unique_path_suffix(tmp_path):
    p1 = media.unique_path(str(tmp_path), "jpg")
    p2 = media.unique_path(str(tmp_path), "jpg")
    assert p1 != p2
    assert os.path.basename(p1).startswith("ark_img_")
    assert p1.endswith(".jpg")


def test_sniff_ext_from_content_type_and_pil():
    assert media.sniff_ext(b"", "image/jpeg") == "jpg"
    assert media.sniff_ext(b"", "image/png") == "png"
    assert media.sniff_ext(b"", "image/webp") == "webp"
    assert media.sniff_ext(_make_img(fmt="JPEG"), "") == "jpg"
    assert media.sniff_ext(_make_img(fmt="PNG"), "") == "png"


def test_download_image_retries_then_raises(monkeypatch):
    import requests

    calls = {"n": 0}

    def fake_get(*a, **k):
        calls["n"] += 1
        raise requests.exceptions.ConnectionError("boom")

    monkeypatch.setattr(media.requests, "get", fake_get)
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    with pytest.raises(Exception):
        media.download_image("https://example.com/x.jpg", ".")
    assert calls["n"] == 3


def test_download_image_saves(tmp_path, monkeypatch):
    png = _make_img(fmt="PNG")
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: _FakeResp(png, ct="image/png"))
    path = media.download_image("https://example.com/x.png", str(tmp_path))
    assert path.endswith(".png")
    assert open(path, "rb").read() == png


def test_save_b64_data(tmp_path):
    jpg = _make_img()
    path = media.save_b64_data(base64.b64encode(jpg).decode(), str(tmp_path))
    assert os.path.exists(path)
    assert path.endswith(".jpg")


# ---------- input loading ----------

def test_data_url_and_percent_decoding():
    raw = _make_img()
    data, label = media.load_input_image(
        "data:image/jpeg;base64," + base64.b64encode(raw).decode())
    assert data == raw
    assert label.startswith("data:image/jpeg")
    data2, _ = media.load_input_image("data:text/plain,%41%42")
    assert data2 == b"AB"


def test_data_url_errors():
    with pytest.raises(ValueError, match="malformed data URL"):
        media.load_input_image("data:image/jpeg;base64")
    with pytest.raises(ValueError, match="0 bytes"):
        media.load_input_image("data:,")


def test_b64_prefix_decodes():
    raw = _make_img()
    data, _ = media.load_input_image("b64:" + base64.b64encode(raw).decode())
    assert data == raw


def test_relative_path_gives_actionable_error():
    with pytest.raises(ValueError) as exc:
        media.load_input_image("input/image-39606d.jpg")
    msg = str(exc.value)
    assert "not a readable local path" in msg
    assert "/upload" in msg


def test_absolute_missing_path_also_hinted(tmp_path):
    with pytest.raises(ValueError, match="/upload"):
        media.load_input_image(str(tmp_path / "nope.jpg"))


def test_url_input_fetches(monkeypatch):
    raw = _make_img()
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: _FakeResp(raw))
    data, label = media.load_input_image("https://example.com/a.jpg")
    assert data == raw
    assert label == "https://example.com/a.jpg"


# ---------- regions ----------

def test_parse_bbox():
    assert media.parse_bbox("[100,200,300,400]") == [100, 200, 300, 400]
    assert media.parse_bbox('{"bbox": [0, 0, 999, 999]}') == [0, 0, 999, 999]
    assert media.parse_bbox("no bbox here") is None


def test_parse_region_bbox():
    assert media.parse_region_bbox("[100,200,300,400]") == [100, 200, 300, 400]
    assert media.parse_region_bbox("[0,0,500,1000]") == [0, 0, 500, 999]
    assert media.parse_region_bbox("[0,0,2000,2000]") == [0, 0, 999, 999]
    assert media.parse_region_bbox("not-a-region") is None
    assert media.parse_region_bbox("[500,500,100,100]") is None


# ---------- reference preparation ----------

def test_prepare_reference_images_passes_urls_and_encodes_local(tmp_path):
    local = tmp_path / "a.jpg"
    local.write_bytes(_make_img())
    notes = []
    refs = media.prepare_reference_images(
        ["https://example.com/remote.jpg", str(local)], notes)
    assert refs[0] == "https://example.com/remote.jpg"
    assert refs[1].startswith("data:image/jpeg;base64,")
    assert notes == []


def test_prepare_reference_images_caps_with_note(monkeypatch):
    monkeypatch.setattr(config, "ARK_MAX_REF_IMAGES", 2)
    notes = []
    refs = media.prepare_reference_images(
        ["https://x/1.jpg", "https://x/2.jpg", "https://x/3.jpg"], notes)
    assert len(refs) == 2
    assert any("Too many reference images" in n for n in notes)


def test_load_vision_uris_caps(monkeypatch):
    monkeypatch.setattr(config, "ARK_MAX_VISION_IMAGES", 1)
    raw = _make_img()
    uri = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    with pytest.raises(ValueError, match="at most 1"):
        media.load_vision_uris([uri, uri])
    assert media.load_vision_uris([uri])[0].startswith("data:image/jpeg;base64,")


def test_inline_image_blocks(tmp_path):
    p = tmp_path / "x.jpg"
    p.write_bytes(_make_img())
    blocks = media.inline_image_blocks([str(p)])
    assert len(blocks) == 1
    assert blocks[0].type == "image"
    assert blocks[0].mime_type == "image/jpeg"
    assert media.inline_image_blocks([str(tmp_path / "missing.jpg")]) == []
