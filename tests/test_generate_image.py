"""generate_image / inspect_image core and MCP protocol tests (offline)."""
import asyncio
import base64
import io

from PIL import Image
from fastmcp import Client

from ark_image_mcp import ark_api, config, server


def _jpeg_bytes(size=(64, 48)):
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _data_uri(raw: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode()


def _capture(monkeypatch, result=None):
    captured = {}

    def fake_generate(payload, output_dir, notes=None, extra_info=None):
        captured["payload"] = payload
        captured["output_dir"] = output_dir
        captured["notes"] = notes or []
        captured["extra"] = extra_info or {}
        return result if result is not None else {"ok": True, "files": [],
                                                  "prompt": payload.get("prompt")}

    monkeypatch.setattr(ark_api, "generate_images", fake_generate)
    return captured


def _no_vision(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("vision model must not be called by generation")

    monkeypatch.setattr(ark_api, "chat_with_images", boom)


# ---------- generate_image_core validation ----------

def test_missing_api_key(monkeypatch):
    monkeypatch.setattr(config, "ARK_API_KEY", "")
    out = server.generate_image_core("a cat")
    assert out["ok"] is False and out["error_type"] == "config"


def test_empty_prompt_and_bad_size():
    out = server.generate_image_core("  ")
    assert out["error_type"] == "invalid_argument"
    out = server.generate_image_core("a cat", size="999K")
    assert out["error_type"] == "invalid_argument"


def test_region_requires_images_and_is_validated():
    out = server.generate_image_core("make it blue", region="[0,0,100,100]")
    assert out["ok"] is False and out["error_type"] == "invalid_argument"
    assert "region requires" in out["error"]
    out = server.generate_image_core("make it blue", images=["https://x/a.png"],
                                     region="not-a-region")
    assert out["error_type"] == "invalid_argument"
    assert "invalid region" in out["error"]


# ---------- generate_image_core payloads ----------

def test_generate_sends_all_images_and_passes_urls_through(monkeypatch, tmp_path):
    _no_vision(monkeypatch)
    local = tmp_path / "a.jpg"
    local.write_bytes(_jpeg_bytes())
    captured = _capture(monkeypatch)
    out_dir = tmp_path / "out"

    out = server.generate_image_core(
        "make the sky brighter", images=[str(local), "https://example.com/b.jpg"],
        size="1024x1536", output_dir=str(out_dir))

    assert out["ok"] is True
    payload = captured["payload"]
    assert payload["model"] == config.ARK_MODEL
    assert payload["prompt"] == "make the sky brighter"
    assert payload["size"] == "1024x1536"
    assert isinstance(payload["image"], list) and len(payload["image"]) == 2
    assert payload["image"][0].startswith("data:image/jpeg;base64,")
    assert payload["image"][1] == "https://example.com/b.jpg"
    assert captured["output_dir"] == str(out_dir)
    assert out_dir.is_dir()
    assert captured["extra"]["prompt"] == "make the sky brighter"


def test_single_image_is_sent_as_string(monkeypatch):
    _no_vision(monkeypatch)
    captured = _capture(monkeypatch)
    server.generate_image_core("edit it", images=["https://example.com/a.jpg"])
    assert captured["payload"]["image"] == "https://example.com/a.jpg"


def test_comma_string_and_data_uri_inputs():
    assert server._normalize_images("a.jpg, https://x/b.jpg") == [
        "a.jpg", "https://x/b.jpg"]
    data_uri = "data:image/jpeg;base64,AAAA,BBBB"
    assert server._normalize_images(data_uri) == [data_uri]


def test_region_becomes_bbox_prompt_and_coord_model(monkeypatch):
    _no_vision(monkeypatch)
    captured = _capture(monkeypatch)
    server.generate_image_core(
        "add a hat", images=["https://example.com/a.jpg"], region="[0,0,500,1000]")
    payload = captured["payload"]
    assert payload["model"] == config.ARK_COORD_MODEL
    assert "<bbox>0 0 500 999</bbox>" in payload["prompt"]
    assert "add a hat" in payload["prompt"]
    assert any("Region -> <bbox>0 0 500 999</bbox>" in n for n in captured["notes"])


def test_explicit_model_overrides_coord_default(monkeypatch):
    _no_vision(monkeypatch)
    captured = _capture(monkeypatch)
    server.generate_image_core(
        "add a hat", images=["https://example.com/a.jpg"],
        region="[10,10,500,500]", model="custom-model")
    assert captured["payload"]["model"] == "custom-model"


def test_reference_images_are_capped(monkeypatch):
    _no_vision(monkeypatch)
    monkeypatch.setattr(config, "ARK_MAX_REF_IMAGES", 2)
    captured = _capture(monkeypatch)
    server.generate_image_core(
        "fuse", images=["https://x/1.jpg", "https://x/2.jpg", "https://x/3.jpg"])
    payload = captured["payload"]
    assert payload["image"] == ["https://x/1.jpg", "https://x/2.jpg"]
    assert any("Too many reference images" in n for n in captured["notes"])


def test_output_dir_defaults_to_env(monkeypatch, tmp_path):
    _no_vision(monkeypatch)
    monkeypatch.setattr(config, "ARK_OUTPUT_DIR", str(tmp_path))
    captured = _capture(monkeypatch)
    server.generate_image_core("a cat")
    assert captured["output_dir"] == str(tmp_path)


def test_upload_refs_work_in_generate_and_inspect(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    (tmp_path / "pic.jpg").write_bytes(_jpeg_bytes())
    _no_vision(monkeypatch)
    captured = _capture(monkeypatch)

    out = server.generate_image_core("edit it", images=["upload:pic.jpg"])
    assert out["ok"] is True
    assert captured["payload"]["image"].startswith("data:image/jpeg;base64,")

    monkeypatch.setattr(ark_api, "chat_with_images", lambda *a, **k: "seen")
    out = server.inspect_image_core(images="upload:pic.jpg", question="what?")
    assert out["ok"] is True and out["answer"] == "seen"

    out = server.generate_image_core("edit it", images=["upload:missing.jpg"])
    assert out["ok"] is False and out["error_type"] == "invalid_argument"


def test_prompt_is_kept_concise_and_not_rewritten(monkeypatch):
    _no_vision(monkeypatch)
    captured = _capture(monkeypatch)
    server.generate_image_core("图1 中的人换成图2 中的衣服", images=[
        "https://x/1.jpg", "https://x/2.jpg"])
    assert captured["payload"]["prompt"] == "图1 中的人换成图2 中的衣服"


# ---------- inspect_image_core ----------

def test_inspect_passes_images_and_question(monkeypatch):
    seen = {}

    def fake_chat(question, uris, max_tokens=1600):
        seen.update(question=question, uris=uris, max_tokens=max_tokens)
        return "a cat on a sofa"

    monkeypatch.setattr(ark_api, "chat_with_images", fake_chat)
    raw = _jpeg_bytes()
    out = server.inspect_image_core(
        images=[_data_uri(raw)], question="what is this?", max_tokens=99999)
    assert out == {"ok": True, "answer": "a cat on a sofa", "model": config.ARK_VISION_MODEL}
    assert seen["question"] == "what is this?"
    assert seen["max_tokens"] == 4096
    assert seen["uris"][0].startswith("data:image/jpeg;base64,")


def test_inspect_validation(monkeypatch):
    monkeypatch.setattr(config, "ARK_MAX_VISION_IMAGES", 1)
    raw = _jpeg_bytes()
    out = server.inspect_image_core([], "q")
    assert out["error_type"] == "invalid_argument"
    out = server.inspect_image_core([_data_uri(raw)], "")
    assert out["error_type"] == "invalid_argument"
    # too many images is a validation error (two data URIs count as two images)
    big = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    # A single data URI with commas must not be split by _normalize_images.
    assert server._normalize_images(big) == [big]
    out = server.inspect_image_core(["https://x/a.jpg", "https://x/b.jpg"], "q")
    assert out["error_type"] == "invalid_argument"
    assert "at most 1" in out["error"]


def test_inspect_api_error(monkeypatch):
    def boo(*a, **k):
        raise RuntimeError("vision down")

    monkeypatch.setattr(ark_api, "chat_with_images", boo)
    out = server.inspect_image_core([_data_uri(_jpeg_bytes())], "q")
    assert out["ok"] is False and out["error_type"] == "api"
    assert "vision down" in out["error"]


# ---------- MCP protocol path ----------

def _call_tool(name, args, mode="auto"):
    async def run():
        async with Client(server.mcp, mode=mode) as client:
            return await client.call_tool(name, args)
    return asyncio.run(run())


def test_tool_surface_and_annotations():
    async def run():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    tools = {t.name: t for t in asyncio.run(run())}
    assert set(tools) == {"generate_image", "inspect_image", "create_character",
                          "ark_job_status", "ark_show_image", "ark_upload_image",
                          "ark_recent_uploads"}
    assert all(t.output_schema is not None for t in tools.values())
    gen = tools["generate_image"]
    assert gen.output_schema is not None
    assert gen.annotations.read_only_hint is False
    assert gen.annotations.open_world_hint is True
    assert "images" in gen.input_schema["properties"]
    assert "ctx" not in gen.input_schema["properties"]
    insp = tools["inspect_image"]
    assert insp.annotations.read_only_hint is True
    assert set(insp.input_schema.get("required", [])) == {"images", "question"}


def test_generate_tool_returns_text_plus_image_and_structured_content(monkeypatch, tmp_path):
    result_file = tmp_path / "out.jpg"
    result_file.write_bytes(_jpeg_bytes())
    _no_vision(monkeypatch)
    _capture(monkeypatch, result={"ok": True, "files": [str(result_file)],
                                  "prompt": "a red apple", "model": "m"})

    for mode in ("auto", "legacy"):
        res = _call_tool("generate_image", {"prompt": "a red apple"}, mode=mode)
        assert res.is_error is False
        assert [c.type for c in res.content] == ["text", "image"]
        assert res.structured_content["ok"] is True
        assert res.structured_content["files"] == [str(result_file)]
        assert res.structured_content["prompt"] == "a red apple"


def test_generate_tool_error_is_compact(monkeypatch):
    _no_vision(monkeypatch)
    _capture(monkeypatch)
    res = _call_tool("generate_image", {"prompt": "   "})
    assert res.is_error is False
    assert res.structured_content == {
        "ok": False, "error_type": "invalid_argument", "error": "prompt must not be empty."}


def test_inspect_tool_returns_answer_text(monkeypatch):
    monkeypatch.setattr(ark_api, "chat_with_images", lambda *a, **k: "wall clock")
    res = _call_tool("inspect_image", {
        "images": [_data_uri(_jpeg_bytes())], "question": "what is this?"})
    assert res.is_error is False
    assert res.content[0].text == "wall clock"
    assert res.structured_content["ok"] is True
    assert res.structured_content["answer"] == "wall clock"
