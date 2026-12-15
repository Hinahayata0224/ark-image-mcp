"""HTTP side routes for the phone/Chatbox upload flow.

Registered on the FastMCP server with ``custom_route`` so they share the MCP
endpoint's host, port and (via the ASGI middleware) bearer auth.
"""

import json

from starlette.responses import HTMLResponse, JSONResponse

from . import config, uploads
from .upload_page import UPLOAD_PAGE


async def handle_upload_page(request):
    """GET /upload — a phone-friendly page that uploads with the real browser."""
    token = config.ARK_UPLOAD_TOKEN or config.ARK_MCP_TOKEN
    return HTMLResponse(UPLOAD_PAGE.replace("__TOKEN__", json.dumps(token)))


async def handle_upload(request):
    """POST /upload — accept raw image bytes and park them on this machine."""
    declared = request.headers.get("content-length")
    limit = config.ARK_MAX_UPLOAD_MB * 1024 * 1024
    if declared and declared.isdigit() and int(declared) > limit:
        return JSONResponse(
            {"ok": False, "error": f"payload exceeds {config.ARK_MAX_UPLOAD_MB} MB"},
            status_code=413)

    body = await request.body()
    if not body:
        return JSONResponse({"ok": False, "error": "empty body"}, status_code=400)

    report = uploads.save_upload_bytes(body)
    status = report.pop("_status", 200)
    if report.get("ok"):
        report["hint"] = "Pass this absolute path inside the `images` list of generate_image."
    return JSONResponse(report, status_code=status)


async def handle_recent(request):
    """GET /recent — recent uploads as JSON, used by the page and by clients."""
    return JSONResponse({"ok": True, "files": uploads.recent_uploads(5)})


async def handle_health(request):
    return JSONResponse({"ok": True, "service": "ark-image-mcp"})


def register_routes(mcp) -> None:
    """Attach the upload page, upload POST, recent list and health route."""
    mcp.custom_route("/upload", methods=["GET"])(handle_upload_page)
    mcp.custom_route("/upload", methods=["POST"])(handle_upload)
    mcp.custom_route("/recent", methods=["GET"])(handle_recent)
    mcp.custom_route("/health", methods=["GET"])(handle_health)
