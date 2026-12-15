"""Upload tool, upload page and input handling tests (offline)."""
import asyncio
import base64
import io
import json
import os

import pytest
from PIL import Image
from fastmcp import Client

from ark_image_mcp import config, server, upload_web, uploads


def _jpeg_bytes(size=(80, 60)):
    buf = io.BytesIO()
    Image.new("RGB", size, (12, 200, 90)).save(buf, format="JPEG")
    return buf.getvalue()


def _png_bytes(size=(32, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size, (1, 2, 3)).save(buf, format="PNG")
    return buf.getvalue()


class _Req:
    def __init__(self, body=b"", headers=None):
        self._body = body
        self.headers = headers or {}

    async def body(self):
        return self._body


def _b64_slices(raw: bytes, n: int):
    """Split base64 at 4-char boundaries, the way the instructions tell a model to."""
    b64 = base64.b64encode(raw).decode()
    step = (len(b64) // n) // 4 * 4 or 4
    return [b64[i:i + step] for i in range(0, len(b64), step)]


# ---------- MCP upload tool ----------

def test_upload_plain_and_data_url(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    raw = _jpeg_bytes()
    out = uploads.handle_mcp_upload(base64.b64encode(raw).decode(), "photo.jpg")
    assert out["ok"] is True
    assert out["path"].startswith(str(tmp_path))
    assert out["path"].endswith(".jpg")
    assert open(out["path"], "rb").read() == raw

    out2 = uploads.handle_mcp_upload(
        "data:image/jpeg;base64," + base64.b64encode(raw).decode())
    assert out2["ok"] is True


def test_upload_ignores_whitespace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    b64 = base64.b64encode(_jpeg_bytes()).decode()
    wrapped = "\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
    assert uploads.handle_mcp_upload(wrapped)["ok"] is True


def test_upload_rejects_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    out = uploads.handle_mcp_upload(base64.b64encode(b"not an image").decode())
    assert out["ok"] is False and "not a decodable image" in out["error"]
    assert uploads.handle_mcp_upload("")["ok"] is False


def test_upload_sanitizes_filename(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    out = uploads.handle_mcp_upload(
        base64.b64encode(_jpeg_bytes()).decode(), "../../evil name!.jpg")
    assert out["ok"] is True
    assert os.path.dirname(out["path"]) == str(tmp_path)


def test_chunked_upload_assembles_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    uploads._PENDING_UPLOADS.clear()
    raw = _jpeg_bytes((320, 240))
    slices = _b64_slices(raw, 3)
    out = None
    for i, chunk in enumerate(slices):
        out = uploads.handle_mcp_upload(chunk, filename="big.jpg",
                                        upload_id="u1", index=i, total=len(slices))
        if i < len(slices) - 1:
            assert out["ok"] is True and out["pending"] is True
            assert out["received"] == i + 1
    assert out["ok"] is True and out.get("pending") is None
    assert open(out["path"], "rb").read() == raw
    assert "u1" not in uploads._PENDING_UPLOADS


def test_chunked_upload_next_index_and_out_of_order(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    uploads._PENDING_UPLOADS.clear()
    raw = _jpeg_bytes((200, 150))
    slices = _b64_slices(raw, 3)
    first = uploads.handle_mcp_upload(slices[0], upload_id="u2", index=0, total=len(slices))
    assert first["next_index"] == 1
    out = first
    for i in reversed(range(1, len(slices))):
        out = uploads.handle_mcp_upload(slices[i], upload_id="u2", index=i, total=len(slices))
    assert out["ok"] is True and open(out["path"], "rb").read() == raw


def test_chunked_upload_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    uploads._PENDING_UPLOADS.clear()
    assert "upload_id is required" in uploads.handle_mcp_upload("AAAA", total=2)["error"]
    assert "out of range" in uploads.handle_mcp_upload(
        "AAAA", upload_id="u5", index=5, total=3)["error"]
    assert "empty" in uploads.handle_mcp_upload("   ", upload_id="u6", index=0, total=2)["error"]
    uploads.handle_mcp_upload("AAAA", upload_id="u4", index=0, total=2)
    out = uploads.handle_mcp_upload("BBBB", upload_id="u4", index=1, total=3)
    assert "total=2" in out["error"]


def test_pending_uploads_are_swept_and_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    uploads._PENDING_UPLOADS.clear()
    uploads.handle_mcp_upload("AAAA", upload_id="stale", index=0, total=2)
    uploads._PENDING_UPLOADS["stale"]["updated"] -= uploads._PENDING_TTL + 1
    uploads._sweep_pending()
    assert "stale" not in uploads._PENDING_UPLOADS
    for i in range(uploads._PENDING_MAX + 5):
        uploads.handle_mcp_upload("AAAA", upload_id=f"many{i}", index=0, total=2)
    assert len(uploads._PENDING_UPLOADS) <= uploads._PENDING_MAX


def test_upload_tools_through_mcp(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))

    async def run():
        async with Client(server.mcp) as client:
            up = await client.call_tool("ark_upload_image", {
                "data": base64.b64encode(_jpeg_bytes()).decode(), "filename": "x.jpg"})
            rec = await client.call_tool("ark_recent_uploads", {"limit": 5})
            return up, rec

    up, rec = asyncio.run(run())
    assert up.is_error is False
    assert up.structured_content["ok"] is True
    assert up.structured_content["path"].startswith(str(tmp_path))
    assert rec.structured_content["ok"] is True
    assert rec.structured_content["files"][0]["filename"] == os.path.basename(
        up.structured_content["path"])


# ---------- HTTP upload page / recent ----------

def test_upload_page_serves_html_with_token(monkeypatch):
    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "page-token")
    resp = asyncio.run(upload_web.handle_upload_page(_Req()))
    assert resp.status_code == 200
    body = resp.body.decode()
    assert "上传图片" in body
    assert "page-token" in body
    assert "__TOKEN__" not in body
    assert 'name="viewport"' in body
    assert 'accept="image/*"' in body


def test_upload_page_falls_back_to_main_token(monkeypatch):
    from ark_image_mcp import upload_web

    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "")
    monkeypatch.setattr(config, "ARK_MCP_TOKEN", "main-token")
    body = asyncio.run(upload_web.handle_upload_page(_Req())).body.decode()
    assert "main-token" in body


def test_upload_post_and_recent_endpoints(tmp_path, monkeypatch):
    from ark_image_mcp import upload_web

    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    resp = asyncio.run(upload_web.handle_upload(_Req(_jpeg_bytes())))
    payload = json.loads(resp.body)
    assert resp.status_code == 200 and payload["ok"] is True
    assert payload["path"].startswith(str(tmp_path))
    assert "`images` list" in payload["hint"]

    resp = asyncio.run(upload_web.handle_upload(_Req(b"not an image")))
    assert resp.status_code == 400
    resp = asyncio.run(upload_web.handle_upload(_Req(b"")))
    assert resp.status_code == 400

    resp = asyncio.run(upload_web.handle_recent(_Req()))
    recent = json.loads(resp.body)
    assert recent["ok"] is True and recent["files"][0]["filename"] == payload["filename"]


def test_upload_size_cap(tmp_path, monkeypatch):
    from ark_image_mcp import upload_web

    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "ARK_MAX_UPLOAD_MB", 1)
    resp = asyncio.run(upload_web.handle_upload(_Req(b"x" * (1024 * 1024 + 10))))
    assert resp.status_code == 413
    assert "exceeds" in json.loads(resp.body)["error"]


def test_recent_lists_newest_first_and_respects_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    for i, name in enumerate(["older.jpg", "newer.jpg"]):
        p = tmp_path / name
        p.write_bytes(_jpeg_bytes())
        os.utime(p, (1000 + i, 1000 + i))
    files = uploads.recent_uploads(5)
    assert [f["filename"] for f in files][:2] == ["newer.jpg", "older.jpg"]
    assert len(uploads.recent_uploads(1)) == 1
    assert uploads.recent_uploads(5)[0]["path"].endswith("newer.jpg")


def test_page_url_helpers(monkeypatch):
    from ark_image_mcp import config as c

    monkeypatch.setattr(c, "ARK_PUBLIC_BASE_URL", "https://mcp.example.com")
    monkeypatch.setattr(c, "ARK_UPLOAD_TOKEN", "abc123")
    assert c.upload_page_url() == "https://mcp.example.com/upload?token=abc123"
    monkeypatch.setattr(c, "ARK_UPLOAD_TOKEN", "")
    monkeypatch.setattr(c, "ARK_MCP_TOKEN", "")
    assert c.upload_page_url() == "https://mcp.example.com/upload"


# ---------- instructions ----------

def test_instructions_describe_the_phone_upload_flow():
    text = server.mcp.instructions
    assert "ark_upload_image" in text
    assert "ark_recent_uploads" in text
    assert "/upload" in text
    assert "images list" in text


def test_upload_rgba_png_extension():
    png = _png_bytes()
    assert uploads.store_image_bytes(png, "x.jpg")["path"].endswith(".png")
