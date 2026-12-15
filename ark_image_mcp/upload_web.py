"""HTTP side routes for the phone/Chatbox upload flow.

Registered on the FastMCP server with ``custom_route`` so they share the MCP
endpoint's host, port and (via the ASGI middleware) bearer auth.

Besides the upload page itself, these routes make that page installable on
Android as a PWA with a share target. A photo can then be shared straight from
the gallery to ``/share``; the bytes land in the server's input directory and
the user returns to Chatbox and says "use the photo I just uploaded".
"""

import functools
import io
import json
import urllib.parse

from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import config, uploads
from .upload_page import UPLOAD_PAGE

# A minimal passthrough worker. Installability no longer requires a service
# worker, but some Chrome builds still look for a fetch handler before they
# mint the WebAPK that carries the share target.
_SERVICE_WORKER = """\
self.addEventListener('install', () => { self.skipWaiting(); });
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', () => { /* network passthrough */ });
"""


def _with_token(path: str, token: str) -> str:
    return f"{path}?token={urllib.parse.quote(token, safe='')}" if token else path


def _token_from_request(request) -> str:
    token = ""
    if request is not None and hasattr(request, "query_params"):
        token = request.query_params.get("token") or ""
    return token or config.ARK_UPLOAD_TOKEN or config.ARK_MCP_TOKEN


async def handle_upload_page(request):
    """GET /upload — a phone-friendly page that uploads with the real browser."""
    token = config.ARK_UPLOAD_TOKEN or config.ARK_MCP_TOKEN
    body = (UPLOAD_PAGE
            .replace("__TOKEN_URL__", urllib.parse.quote(token, safe=""))
            .replace("__TOKEN__", json.dumps(token)))
    return HTMLResponse(body)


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
    report.pop("path", None)
    if report.get("ok"):
        report["hint"] = ("Pass this ref inside the `images` list of generate_image or "
                          "inspect_image; it is a server handle, not a file path.")
    return JSONResponse(report, status_code=status)


async def handle_recent(request):
    """GET /recent — recent uploads as JSON, used by the page and by clients."""
    return JSONResponse({"ok": True, "files": uploads.recent_uploads_public(5)})


async def handle_health(request):
    return JSONResponse({"ok": True, "service": "ark-image-mcp"})


# ---------------------------------------------------------------------------
# PWA: manifest, icons, service worker, share target
# ---------------------------------------------------------------------------

async def handle_manifest(request):
    """GET /manifest.webmanifest — installable page + Android share target."""
    token = _token_from_request(request)
    manifest = {
        "id": "/upload",
        "name": "ark-image 上传",
        "short_name": "上传图片",
        "description": "把照片传到 ark-image-mcp；从相册分享到这里，回到 Chatbox 说「用刚上传的图」。",
        "start_url": _with_token("/upload", token),
        "scope": "/",
        "display": "standalone",
        "background_color": "#15171c",
        "theme_color": "#15171c",
        "icons": [
            {"src": _with_token("/icon-192.png", token), "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": _with_token("/icon-512.png", token), "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
        ],
        "share_target": {
            "action": _with_token("/share", token),
            "method": "POST",
            "enctype": "multipart/form-data",
            "params": {
                "title": "title",
                "text": "text",
                "url": "url",
                "files": [{"name": "files", "accept": ["image/*"]}],
            },
        },
    }
    return Response(json.dumps(manifest, ensure_ascii=False),
                    media_type="application/manifest+json")


@functools.lru_cache(maxsize=4)
def _icon_png(size: int) -> bytes:
    """A plain blue tile with a white upload arrow (drawn, no font needed)."""
    from PIL import Image as PILImage, ImageDraw

    img = PILImage.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size // 5,
                        fill=(47, 111, 237, 255))
    cx = size // 2
    d.polygon(
        [(cx, size * 0.20),
         (size * 0.72, size * 0.50), (size * 0.57, size * 0.50),
         (size * 0.57, size * 0.80), (size * 0.43, size * 0.80),
         (size * 0.43, size * 0.50), (size * 0.28, size * 0.50)],
        fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def handle_icon_192(request):
    return Response(_icon_png(192), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


async def handle_icon_512(request):
    return Response(_icon_png(512), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


async def handle_service_worker(request):
    return Response(_SERVICE_WORKER, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"})


def _share_error_page(message: str) -> str:
    token = config.ARK_UPLOAD_TOKEN or config.ARK_MCP_TOKEN
    back = _with_token("/upload", token)
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>分享上传失败</title></head>"
        "<body style=\"font:16px/1.5 -apple-system,sans-serif;background:#15171c;"
        "color:#e7e9ee;padding:28px 20px\">"
        f"<h1 style=\"font-size:19px\">没收到图片</h1><p>{message}</p>"
        f"<p><a href=\"{back}\" style=\"color:#7fb0ff\">打开上传页面</a></p>"
        "</body></html>"
    )


async def handle_share(request):
    """POST /share — Android share-target endpoint (multipart form data).

    The installed PWA receives the photo from the system share sheet here. We
    store every image, then redirect to the upload page with ``uploaded=N`` so
    it can show the success message and the user can go straight back to
    Chatbox.
    """
    token = _token_from_request(request)
    if request.method == "GET":
        return RedirectResponse(_with_token("/upload", token), status_code=303)

    limit = config.ARK_MAX_UPLOAD_MB * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1024 * 1024:
        return HTMLResponse(
            _share_error_page(f"分享内容超过 {config.ARK_MAX_UPLOAD_MB} MB"),
            status_code=413)

    try:
        form = await request.form()
    except Exception as e:  # noqa: BLE001 — malformed or non-multipart body
        return HTMLResponse(_share_error_page(f"无法解析分享内容：{e}"), status_code=400)

    items = []
    for key, value in form.multi_items():
        if isinstance(value, str):
            continue
        reader = getattr(value, "read", None)
        if reader is None:
            continue
        data = await value.read(limit + 1)
        if len(data) > limit:
            return HTMLResponse(
                _share_error_page(f"图片超过 {config.ARK_MAX_UPLOAD_MB} MB"),
                status_code=413)
        if data:
            items.append((getattr(value, "filename", None) or key, data))

    if not items:
        return HTMLResponse(_share_error_page("没有收到图片。请从相册选一张照片再分享过来。"),
                            status_code=400)

    saved = 0
    errors = []
    for name, data in items:
        report = uploads.save_upload_bytes(data)
        if report.get("ok"):
            saved += 1
        else:
            errors.append(f"{name}: {report.get('error')}")

    if not saved:
        return HTMLResponse(_share_error_page("；".join(errors) or "上传失败"), status_code=400)

    target = _with_token("/upload", token) + f"&uploaded={saved}"
    return RedirectResponse(target, status_code=303)


def register_routes(mcp) -> None:
    """Attach the upload page, upload POST, recent list, health and PWA routes."""
    mcp.custom_route("/upload", methods=["GET"])(handle_upload_page)
    mcp.custom_route("/upload", methods=["POST"])(handle_upload)
    mcp.custom_route("/recent", methods=["GET"])(handle_recent)
    mcp.custom_route("/health", methods=["GET"])(handle_health)
    mcp.custom_route("/manifest.webmanifest", methods=["GET"])(handle_manifest)
    mcp.custom_route("/icon-192.png", methods=["GET"])(handle_icon_192)
    mcp.custom_route("/icon-512.png", methods=["GET"])(handle_icon_512)
    mcp.custom_route("/sw.js", methods=["GET"])(handle_service_worker)
    mcp.custom_route("/share", methods=["GET", "POST"])(handle_share)
