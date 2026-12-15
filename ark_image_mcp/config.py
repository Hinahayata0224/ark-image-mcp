"""Environment-driven configuration and logging for ark-image-mcp."""

import logging
import os
import urllib.parse

# ---------------------------------------------------------------------------
# Logging (stderr only so the stdio MCP protocol stays clean)
# ---------------------------------------------------------------------------
logger = logging.getLogger("ark-image-gen")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

# ---------------------------------------------------------------------------
# Transport settings
# ---------------------------------------------------------------------------
ARK_TRANSPORT = os.environ.get("ARK_TRANSPORT", "stdio").strip().lower()
ARK_HOST = os.environ.get("ARK_HOST", "127.0.0.1").strip()
ARK_PORT = int(os.environ.get("ARK_PORT", "8765"))
ARK_HTTP_PATH = os.environ.get("ARK_HTTP_PATH", "/mcp").strip() or "/mcp"
# Bearer token required by the HTTP transport. Without it the server refuses to
# start in http mode: an open endpoint would let anyone spend your Ark credits.
ARK_MCP_TOKEN = os.environ.get("ARK_MCP_TOKEN", "").strip()
# Where images pushed to POST /upload are written. Defaults to a temp dir.
ARK_INPUT_DIR = os.environ.get("ARK_INPUT_DIR", "").strip()
# Public base URL of this server, used only to word instructions for remote
# clients (e.g. https://mcp.example.com). Optional.
ARK_PUBLIC_BASE_URL = os.environ.get("ARK_PUBLIC_BASE_URL", "").strip().rstrip("/")
# Hard cap for /upload bodies.
ARK_MAX_UPLOAD_MB = int(os.environ.get("ARK_MAX_UPLOAD_MB", "25"))
# Separate credential for POST /upload, so remote clients (whose model cannot
# see the MCP session's headers) can be told a token without handing over the
# main one. Its blast radius is limited to writing image files into a temp dir;
# it cannot call tools or spend Ark credits. Falls back to ARK_MCP_TOKEN.
ARK_UPLOAD_TOKEN = os.environ.get("ARK_UPLOAD_TOKEN", "").strip()
# FastMCP's Host/Origin guard is off by default so a Cloudflare Tunnel or other
# reverse proxy can forward a phone client's request. Set to 1 to enable it.
ARK_ORIGIN_PROTECTION = os.environ.get("ARK_ORIGIN_PROTECTION", "0").strip().lower() in (
    "1", "true", "yes", "on",
)

# ---------------------------------------------------------------------------
# Ark API
# ---------------------------------------------------------------------------
ARK_API_BASE = os.environ.get(
    "ARK_API_BASE", "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
ARK_API_KEY = os.environ.get("ARK_API_KEY", "")
# Current Seedream flagship (2026-10). Generation/editing goes to this model
# directly with all reference images; no vision-model prompt rewrite.
ARK_MODEL = os.environ.get("ARK_MODEL", "doubao-seedream-5-5-261028")
# Coordinate-scoped edits (<bbox>/<point> prompt tags) are a Seedream 5.0
# pro/flash capability. Region edits route here unless the caller passes `model`.
ARK_COORD_MODEL = os.environ.get("ARK_COORD_MODEL", "doubao-seedream-5-0-pro-260628")
# Only used by the explicit inspect_image tool.
ARK_VISION_MODEL = os.environ.get("ARK_VISION_MODEL", "doubao-seed-2-1-pro-260915")
ARK_TIMEOUT = int(os.environ.get("ARK_TIMEOUT", "300"))
# Reference-image ceiling for a generation call. Seedream 5.5 / 5.0 pro /
# 5.0 flash accept 10; Seedream 4.0 accepts 14 (raise via env for that model).
ARK_MAX_REF_IMAGES = int(os.environ.get("ARK_MAX_REF_IMAGES", "10"))
# Reference-image ceiling for one vision call.
ARK_MAX_VISION_IMAGES = int(os.environ.get("ARK_MAX_VISION_IMAGES", "5"))
# Server-side concurrency limit for Ark API requests. Concurrent tool calls are
# fine; this keeps us under the upstream rate limit.
ARK_API_CONCURRENCY = int(os.environ.get("ARK_API_CONCURRENCY", "2"))
# Default directory for generated images. Empty means the server's cwd.
ARK_OUTPUT_DIR = os.environ.get("ARK_OUTPUT_DIR", "").strip()

# ---------------------------------------------------------------------------
# MCP behaviour
# ---------------------------------------------------------------------------
# Include MCP image content blocks in synchronous generation results.
ARK_INLINE_IMAGES = os.environ.get("ARK_INLINE_IMAGES", "1").strip().lower() not in (
    "0", "false", "no", "off",
)
# How long one poll of a background job may block. Mobile Chatbox clients were
# measured cutting a silent HTTP request near 40 s, so HTTP polls stay short.
ARK_JOB_POLL_MAX_HTTP = int(os.environ.get("ARK_JOB_POLL_MAX", "25"))
ARK_JOB_POLL_MAX_STDIO = 60
JOB_TTL = 3600
JOB_MAX = 32


def is_http_transport() -> bool:
    return ARK_TRANSPORT != "stdio"


def public_base_url() -> str:
    if ARK_PUBLIC_BASE_URL:
        return ARK_PUBLIC_BASE_URL
    if ARK_HOST in ("127.0.0.1", "localhost"):
        return f"http://127.0.0.1:{ARK_PORT}"
    if ARK_HOST == "0.0.0.0":
        return "http://<this-server>"
    return f"http://{ARK_HOST}:{ARK_PORT}"


def upload_hint(source: str = "<local file>") -> str:
    """Return a ready-to-run upload command for the current configuration.

    Embedded in the MCP instructions and in load errors, so a client that hits
    an unreadable path is told exactly what to run.
    """
    token = ARK_UPLOAD_TOKEN or ARK_MCP_TOKEN or "<upload-token>"
    return (f"curl -sS -X POST '{public_base_url()}/upload' "
            f"-H 'Authorization: Bearer {token}' "
            f"--data-binary '@{source}'")


def upload_page_url() -> str:
    """The browser upload page URL, with the upload token embedded for convenience."""
    token = ARK_UPLOAD_TOKEN or ARK_MCP_TOKEN
    base = public_base_url()
    return f"{base}/upload?token={urllib.parse.quote(token)}" if token else f"{base}/upload"
