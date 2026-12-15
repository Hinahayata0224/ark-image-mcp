"""create_character: identity profile + anchor + template generation (offline)."""
import base64
import io
import json
import os

from PIL import Image

from ark_image_mcp import ark_api, config, server, uploads


def _jpeg_bytes(size=(64, 48), color=(100, 150, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))


def test_create_character_success(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    p1 = tmp_path / "photo1.jpg"
    p2 = tmp_path / "photo2.jpg"
    p1.write_bytes(_jpeg_bytes(color=(10, 10, 10)))
    p2.write_bytes(_jpeg_bytes(color=(200, 30, 30)))

    seen = {"chat_uris": None, "payloads": []}

    def fake_chat(question, uris, max_tokens=1600):
        seen["chat_uris"] = uris
        return '{"profile": "鹅蛋脸，黑色长发，身形偏瘦", "anchor": 2}'

    def fake_generate(payload, output_dir, notes=None, extra_info=None):
        seen["payloads"].append(payload)
        n = len(seen["payloads"])
        path = os.path.join(output_dir, f"gen_{n}.jpg")
        with open(path, "wb") as fh:
            fh.write(_jpeg_bytes())
        return {"ok": True, "files": [path], "model": payload["model"],
                "markdown": [f"![image](https://share/{n}.jpg)"],
                "share_urls": [f"https://share/{n}.jpg"]}

    monkeypatch.setattr(ark_api, "chat_with_images", fake_chat)
    monkeypatch.setattr(ark_api, "generate_images", fake_generate)

    out = server.create_character_core(images=[str(p1), str(p2)], count=3)
    assert out["ok"] is True
    assert "鹅蛋脸" in out["identity_profile"]
    assert out["anchor_index"] == 2
    assert out["total"] == 3
    assert len(out["templates"]) == 3
    assert len(seen["payloads"]) == 3
    assert len(seen["chat_uris"]) == 2
    presets = [t["preset"] for t in out["templates"]]
    assert presets == ["正面半身像", "四十五度侧面半身像", "正面微笑半身像"]
    for i, entry in enumerate(out["templates"]):
        assert entry["ref"].startswith("upload:character_")
        assert entry["markdown"] == [f"![image](https://share/{i + 1}.jpg)"]
        assert os.path.isfile(uploads.resolve_ref(entry["ref"]))
    assert len(out["markdown"]) == 3
    assert out["share_urls"] == [f"https://share/{i}.jpg" for i in (1, 2, 3)]
    for payload in seen["payloads"]:
        assert "鹅蛋脸" in payload["prompt"]
        assert isinstance(payload["image"], list) and len(payload["image"]) == 2
        assert payload["size"] == "1024x1536"
    # Anchor photo (photo2) must come first in the generation references.
    anchor_uri = seen["payloads"][0]["image"][0]
    decoded = base64.b64decode(anchor_uri.split(",", 1)[1])
    assert decoded == p2.read_bytes()


def test_create_character_ref_support(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    (tmp_path / "input_a.jpg").write_bytes(_jpeg_bytes())
    monkeypatch.setattr(ark_api, "chat_with_images",
                        lambda *a, **k: '{"profile": "face", "anchor": 1}')
    monkeypatch.setattr(ark_api, "generate_images", lambda *a, **k: {
        "ok": False, "error": "boom"})
    out = server.create_character_core(images=["upload:input_a.jpg"], count=1)
    assert out["ok"] is False
    assert "all template generations failed" in out["error"]


def test_create_character_validation(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "ARK_API_KEY", "")
    assert server.create_character_core(images="x.jpg")["error_type"] == "config"
    monkeypatch.setattr(config, "ARK_API_KEY", "test-key-placeholder")
    assert server.create_character_core(images="x.jpg", count=0)["error_type"] == "invalid_argument"
    assert server.create_character_core(images="x.jpg", count=6)["error_type"] == "invalid_argument"
    assert server.create_character_core(images="")["error_type"] == "invalid_argument"
    assert server.create_character_core(images=["upload:missing.jpg"])["error_type"] == "invalid_argument"


def test_create_character_profile_fallback_and_anchor(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    p = tmp_path / "one.jpg"
    p.write_bytes(_jpeg_bytes())
    monkeypatch.setattr(ark_api, "chat_with_images",
                        lambda *a, **k: "just a description without JSON")
    monkeypatch.setattr(ark_api, "generate_images", lambda *a, **k: {
        "ok": False, "error": "stop"})
    out = server.create_character_core(images=[str(p)], count=1)
    # The raw text becomes the profile; anchor falls back and generation errors are reported.
    assert out["ok"] is False
    assert "all template generations failed" in out["error"]
    assert out.get("templates")[0]["preset"] == "正面半身像"


def test_create_character_http_job_roundtrip(monkeypatch, tmp_path):
    import asyncio
    from fastmcp import Client

    _setup(monkeypatch, tmp_path)
    p = tmp_path / "one.jpg"
    p.write_bytes(_jpeg_bytes())
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    monkeypatch.setattr(ark_api, "chat_with_images",
                        lambda *a, **k: '{"profile": "face", "anchor": 1}')

    def fake_generate(payload, output_dir, notes=None, extra_info=None):
        path = os.path.join(output_dir, "gen.jpg")
        with open(path, "wb") as fh:
            fh.write(_jpeg_bytes())
        return {"ok": True, "files": [path]}

    monkeypatch.setattr(ark_api, "generate_images", fake_generate)

    async def run():
        async with Client(server.mcp) as client:
            res = await client.call_tool("create_character",
                                         {"images": [str(p)], "count": 1})
            handle = res.structured_content
            assert handle["status"] == "running" and handle["job_id"]
            for _ in range(100):
                poll = await client.call_tool(
                    "ark_job_status", {"job_id": handle["job_id"], "wait_seconds": 1})
                body = poll.structured_content
                if body["status"] != "running":
                    return body
                await asyncio.sleep(0.05)
            raise AssertionError("job did not finish")

    final = asyncio.run(run())
    assert final["status"] == "ok"
    assert final["result"]["ok"] is True
    assert final["result"]["total"] == 1
    assert final["result"]["templates"][0]["ref"].startswith("upload:character_")
