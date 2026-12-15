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
    ref = up.structured_content["ref"]
    assert ref.startswith("upload:")
    assert "path" not in up.structured_content
    assert rec.structured_content["ok"] is True
    assert rec.structured_content["files"][0]["ref"] == ref
    assert "path" not in rec.structured_content["files"][0]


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
    assert payload["ref"].startswith("upload:")
    assert "path" not in payload
    assert "`images` list" in payload["hint"]

    resp = asyncio.run(upload_web.handle_upload(_Req(b"not an image")))
    assert resp.status_code == 400
    resp = asyncio.run(upload_web.handle_upload(_Req(b"")))
    assert resp.status_code == 400

    resp = asyncio.run(upload_web.handle_recent(_Req()))
    recent = json.loads(resp.body)
    assert recent["ok"] is True and recent["files"][0]["filename"] == payload["filename"]
    assert recent["files"][0]["ref"] == payload["ref"]
    assert "path" not in recent["files"][0]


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


# ---------- PWA: manifest, icons, service worker, share target ----------

class _QueryReq:
    def __init__(self, token="tok-1"):
        self.query_params = {"token": token}


def test_manifest_declares_share_target(monkeypatch):
    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "tok-1")
    resp = asyncio.run(upload_web.handle_manifest(_QueryReq("tok-1")))
    assert resp.status_code == 200
    m = json.loads(resp.body)
    assert m["display"] == "standalone"
    assert m["scope"] == "/"
    assert m["start_url"] == "/upload?token=tok-1"
    assert len(m["icons"]) == 2
    st = m["share_target"]
    assert st["action"] == "/share?token=tok-1"
    assert st["method"] == "POST"
    assert st["enctype"] == "multipart/form-data"
    assert st["params"]["files"][0]["accept"] == ["image/*"]


def test_manifest_without_token_omits_query(monkeypatch):
    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "")
    monkeypatch.setattr(config, "ARK_MCP_TOKEN", "")
    m = json.loads(asyncio.run(upload_web.handle_manifest(_QueryReq(""))).body)
    assert m["start_url"] == "/upload"
    assert m["share_target"]["action"] == "/share"


def test_icon_endpoints_return_expected_pngs():
    for handler, size in ((upload_web.handle_icon_192, 192),
                          (upload_web.handle_icon_512, 512)):
        resp = asyncio.run(handler(None))
        assert resp.status_code == 200
        img = Image.open(io.BytesIO(resp.body))
        assert img.format == "PNG"
        assert img.size == (size, size)


def test_service_worker_is_passthrough_js():
    resp = asyncio.run(upload_web.handle_service_worker(None))
    assert resp.status_code == 200
    assert b"fetch" in resp.body
    assert b"skipWaiting" in resp.body


def test_upload_page_exposes_pwa_hooks(monkeypatch):
    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "page-token")
    body = asyncio.run(upload_web.handle_upload_page(_Req())).body.decode()
    assert 'rel="manifest"' in body
    assert "/manifest.webmanifest?token=page-token" in body
    assert "serviceWorker" in body
    assert "/sw.js?token=" in body
    assert "用刚上传的图" in body
    assert "arkupload://setup" in body
    assert "appConfigLink" in body
    assert "__TOKEN_URL__" not in body


def test_share_target_stores_file_and_redirects(tmp_path, monkeypatch):
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.testclient import TestClient

    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "ARK_UPLOAD_TOKEN", "tok-1")
    app = Starlette(routes=[Route("/share", upload_web.handle_share,
                                 methods=["GET", "POST"])])
    client = TestClient(app)
    r = client.post("/share?token=tok-1",
                    files={"files": ("bird.jpg", _jpeg_bytes(), "image/jpeg")},
                    follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/upload?token=tok-1&uploaded=1"
    files = uploads.recent_uploads(5)
    assert len(files) == 1
    assert files[0]["filename"].endswith(".jpg")


def test_share_target_rejects_missing_file():
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.testclient import TestClient

    app = Starlette(routes=[Route("/share", upload_web.handle_share,
                                 methods=["GET", "POST"])])
    client = TestClient(app)
    r = client.post("/share?token=tok-1", data={"title": "no photo"},
                    follow_redirects=False)
    assert r.status_code == 400
    assert "没有收到图片" in r.text


def test_share_target_rejects_oversized_file(monkeypatch):
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.testclient import TestClient

    monkeypatch.setattr(config, "ARK_MAX_UPLOAD_MB", 1)
    app = Starlette(routes=[Route("/share", upload_web.handle_share,
                                 methods=["GET", "POST"])])
    r = TestClient(app).post(
        "/share",
        files={"files": ("big.jpg", b"x" * (1024 * 1024 + 10), "image/jpeg")},
        follow_redirects=False)
    assert r.status_code == 413
    assert "超过" in r.text


def test_share_target_get_redirects_to_upload_page():
    from starlette.applications import Starlette
    from starlette.routing import Route
    from starlette.testclient import TestClient

    app = Starlette(routes=[Route("/share", upload_web.handle_share,
                                 methods=["GET", "POST"])])
    r = TestClient(app).get("/share?token=tok-1", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/upload?token=tok-1"
