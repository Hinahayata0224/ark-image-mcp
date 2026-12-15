"""Transport, auth middleware and entry-point tests (offline)."""
import asyncio

import pytest

from ark_image_mcp import config, server
from ark_image_mcp.http_auth import BearerAuthMiddleware


def _run_middleware(auth_header, path="/mcp", query_string=b"", token="good-token",
                    upload_token=""):
    seen = {}

    async def app(scope, receive, send):
        seen["reached"] = True

    async def send(message):
        if message["type"] == "http.response.start":
            seen["status"] = message["status"]

    headers = [(b"authorization", auth_header)] if auth_header is not None else []
    scope = {"type": "http", "path": path, "headers": headers,
             "query_string": query_string}

    async def receive():
        return {"type": "http.request"}

    middleware = BearerAuthMiddleware(app, token, upload_token)
    asyncio.run(middleware(scope, receive, send))
    return seen


def test_middleware_rejects_missing_or_wrong_token():
    assert _run_middleware(None)["status"] == 401
    assert _run_middleware(b"Bearer nope")["status"] == 401


def test_middleware_allows_header_and_query_token():
    assert _run_middleware(b"Bearer good-token").get("reached") is True
    assert _run_middleware(None, query_string=b"token=good-token").get("reached") is True
    assert _run_middleware(None, query_string=b"token=nope")["status"] == 401


def test_upload_token_scope():
    mw = BearerAuthMiddleware(None, "main", "upload")
    assert "upload" in mw._accepted("/upload")
    assert "upload" in mw._accepted("/recent")
    assert "upload" not in mw._accepted("/mcp")
    for path in ("/upload", "/recent", "/mcp"):
        assert "main" in mw._accepted(path)
    # The upload-only token works on the upload page but not on tool calls.
    assert _run_middleware(b"Bearer upload-token", path="/upload",
                           upload_token="upload-token").get("reached") is True
    assert _run_middleware(b"Bearer upload-token", path="/mcp",
                           upload_token="upload-token")["status"] == 401


def test_middleware_passes_through_non_http_scopes():
    seen = {}

    async def app(scope, receive, send):
        seen["reached"] = True

    middleware = BearerAuthMiddleware(app, "good-token")

    async def receive():
        return {"type": "lifespan.startup"}

    async def send(message):
        pass

    asyncio.run(middleware({"type": "lifespan"}, receive, send))
    assert seen.get("reached") is True


def test_main_rejects_unknown_transport(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "carrier-pigeon")
    with pytest.raises(SystemExit, match="unsupported ARK_TRANSPORT"):
        server.main()


def test_main_http_requires_token(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    monkeypatch.setattr(config, "ARK_MCP_TOKEN", "")
    with pytest.raises(SystemExit, match="ARK_MCP_TOKEN"):
        server.main()


def test_main_stdio_runs_mcp(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "stdio")
    calls = {}

    def fake_run(**kwargs):
        calls.update(kwargs)

    monkeypatch.setattr(server.mcp, "run", fake_run)
    server.main()
    assert calls.get("transport") == "stdio"


def test_http_app_registers_upload_routes_behind_auth(monkeypatch, tmp_path):
    from starlette.testclient import TestClient

    monkeypatch.setattr(config, "ARK_INPUT_DIR", str(tmp_path))
    app = server.mcp.http_app(path="/mcp", transport="http", stateless_http=True,
                              host_origin_protection=False)
    wrapped = BearerAuthMiddleware(app, "main-token", "upload-token")
    with TestClient(wrapped) as client:
        assert client.get("/upload").status_code == 401
        page = client.get("/upload?token=upload-token")
        assert page.status_code == 200 and "上传图片" in page.text
        recent = client.get("/recent", headers={"Authorization": "Bearer upload-token"})
        assert recent.status_code == 200 and recent.json()["ok"] is True
        assert client.get("/health?token=main-token").status_code == 200
        assert client.get("/health?token=upload-token").status_code == 401


def test_instructions_are_concise_and_mention_key_flows():
    text = server.mcp.instructions
    assert len(text) < 6000
    assert "generate_image" in text and "inspect_image" in text
    assert "ark_job_status" in text
    assert "NEVER CALL TOOLS CONCURRENTLY" not in text
    assert "ark_edit_image" not in text  # old per-scenario tools were merged
