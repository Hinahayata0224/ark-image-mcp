"""P0: direct Seedream pipeline (no vision rewrite) and inline image results."""
import asyncio
import io

from PIL import Image
from mcp.types import CallToolResult, ImageContent, TextContent
import pytest

import server


def _jpeg_bytes(size=(64, 48), color=(200, 80, 40)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _mask_png(white_box=(0, 0, 50, 100), size=(100, 100)):
    img = Image.new("L", size, 0)
    if white_box:
        img.paste(255, white_box)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def fake_image_load(monkeypatch):
    raw = _jpeg_bytes()

    def fake_load(src):
        return raw, src

    monkeypatch.setattr(server, "load_input_image", fake_load)
    return raw


def _forbid_vision(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("vision model must not be called on the generation path")

    monkeypatch.setattr(server, "_chat_with_image", boom)
    monkeypatch.setattr(server, "_chat_with_images", boom)


def _capture_payload(monkeypatch, files=None):
    captured = {}

    def fake_generate(payload, output_dir, notes=None, extra=None):
        captured["payload"] = payload
        captured["notes"] = notes or []
        captured["extra"] = extra or {}
        return {
            "ok": True,
            "files": list(files or []),
            "prompt": payload.get("prompt"),
            "model": payload.get("model"),
            "notes": notes or None,
        }

    monkeypatch.setattr(server, "_generate_images", fake_generate)
    return captured


def test_edit_sends_all_references_directly(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    out = server.ark_edit_image(
        "change the background to a beach", "main.jpg",
        context_images="a.jpg, b.jpg", scene_profile="profile text",
    )

    assert out["ok"] is True
    payload = captured["payload"]
    assert payload["model"] == server.ARK_MODEL
    assert isinstance(payload["image"], list)
    assert len(payload["image"]) == 3
    assert all(u.startswith("data:image/") for u in payload["image"])
    assert "change the background to a beach" in payload["prompt"]
    assert "profile text" in payload["prompt"]
    assert "mask" not in payload
    assert "refined_prompt" not in out
    assert out["prompt"] == payload["prompt"]


def test_edit_region_becomes_bbox_prompt_and_coord_model(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    server.ark_edit_image("add a hat", "main.jpg", region="[0,0,500,1000]")

    payload = captured["payload"]
    assert "<bbox>0 0 500 999</bbox>" in payload["prompt"]
    assert payload["model"] == server.ARK_COORD_MODEL
    assert isinstance(payload["image"], str)
    assert "mask" not in payload


def test_edit_region_respects_explicit_model(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    server.ark_edit_image("add a hat", "main.jpg", region="[10,10,500,500]",
                          model="custom-model")

    assert captured["payload"]["model"] == "custom-model"


def test_edit_mask_is_converted_to_bbox(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    raw = fake_image_load
    mask = _mask_png()

    def fake_load(src):
        if src == "mask.png":
            return mask, src
        return raw, src

    monkeypatch.setattr(server, "load_input_image", fake_load)
    captured = _capture_payload(monkeypatch)

    server.ark_edit_image("change the sky", "main.jpg", mask="mask.png")

    assert "<bbox>0 0 499 999</bbox>" in captured["payload"]["prompt"]
    assert any("Mask converted" in n for n in captured["notes"])
    assert "mask" not in captured["payload"]


def test_revise_passes_reference_as_second_image(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    out = server.ark_revise_image("fix the fingers", "result.jpg", reference="original.jpg")

    assert out["ok"] is True
    payload = captured["payload"]
    assert payload["model"] == server.ARK_MODEL
    assert isinstance(payload["image"], list) and len(payload["image"]) == 2
    assert "图1 是上一轮生成的结果" in payload["prompt"]
    assert "图2 是原始参考照片" in payload["prompt"]
    assert "fix the fingers" in payload["prompt"]


def test_portrait_passes_style_ref_as_second_image(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    out = server.ark_portrait_from_ref(
        "identity.jpg", "style.jpg", "identity profile text", intent="wear a blue shirt")

    assert out["ok"] is True
    payload = captured["payload"]
    assert payload["model"] == server.ARK_MODEL
    assert isinstance(payload["image"], list) and len(payload["image"]) == 2
    assert "图1（身份模板）" in payload["prompt"]
    assert "图2（风格参考图）" in payload["prompt"]
    assert "identity profile text" in payload["prompt"]
    assert "wear a blue shirt" in payload["prompt"]


def test_generate_uses_new_default_and_allows_model_override(monkeypatch, fake_image_load):
    _forbid_vision(monkeypatch)
    captured = _capture_payload(monkeypatch)

    out = server.ark_generate_image("a cat", image="a.jpg")
    assert out["ok"] is True
    assert captured["payload"]["model"] == server.ARK_MODEL
    assert isinstance(captured["payload"]["image"], str)
    assert "a cat" in captured["payload"]["prompt"]

    server.ark_generate_image("a cat", model="doubao-seedream-5-0-flash-260915")
    assert captured["payload"]["model"] == "doubao-seedream-5-0-flash-260915"


def test_reference_images_are_capped(monkeypatch):
    notes = []
    capped = server._cap_reference_images(list(range(15)), notes)
    assert len(capped) == server.ARK_MAX_REF_IMAGES
    assert notes and "Too many reference images" in notes[0]


def test_inline_images_with_context(monkeypatch, fake_image_load, tmp_path):
    _forbid_vision(monkeypatch)
    result_file = tmp_path / "out.jpg"
    result_file.write_bytes(_jpeg_bytes())
    _capture_payload(monkeypatch, files=[str(result_file)])

    out = server.ark_edit_image("make it blue", "main.jpg", ctx=object())

    assert isinstance(out, CallToolResult)
    assert isinstance(out.content[0], TextContent)
    assert "make it blue" in out.content[0].text
    assert any(isinstance(c, ImageContent) for c in out.content)

    plain = server.ark_edit_image("make it blue", "main.jpg")
    assert isinstance(plain, dict) and plain["ok"] is True


def test_mcp_tool_call_returns_inline_image(monkeypatch, fake_image_load, tmp_path):
    """The FastMCP context injection path must return the actual image block."""
    _forbid_vision(monkeypatch)
    result_file = tmp_path / "out.jpg"
    result_file.write_bytes(_jpeg_bytes())
    _capture_payload(monkeypatch, files=[str(result_file)])

    result = asyncio.run(server.mcp.call_tool(
        "ark_edit_image", {"intent": "make it blue", "image": "main.jpg"}))

    assert isinstance(result, CallToolResult)
    assert any(isinstance(c, ImageContent) for c in result.content)


def test_internal_decode_helper_is_not_a_tool():
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    assert "_decode_image_payload" not in names
