"""Upload storage shared by the HTTP upload page and the MCP upload tool."""

import base64
import io
import os
import re
import tempfile
import time
import uuid

from . import config, media
from .config import logger
from .media import HAS_PIL, PILImage


def _err(error_type: str, message: str) -> dict:
    return {"ok": False, "error_type": error_type, "error": message}


def _ok(**fields) -> dict:
    return {"ok": True, **fields}


REF_PREFIX = "upload:"


def input_dir() -> str:
    d = config.ARK_INPUT_DIR or os.path.join(tempfile.gettempdir(), "ark-image-inputs")
    os.makedirs(d, exist_ok=True)
    return d


def make_ref(filename: str) -> str:
    """Opaque server-side reference returned instead of a machine-specific path."""
    return REF_PREFIX + os.path.basename(filename)


def resolve_ref(ref: str) -> str:
    """Resolve an ``upload:<filename>`` reference to the local input file path."""
    if not isinstance(ref, str) or not ref.startswith(REF_PREFIX):
        raise ValueError(f"not an upload reference: {ref!r}")
    name = ref[len(REF_PREFIX):].strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError(f"invalid upload reference: {ref!r}")
    path = os.path.join(input_dir(), name)
    if not os.path.isfile(path):
        raise ValueError(
            f"upload reference {ref!r} was not found; call ark_recent_uploads to get a "
            "current reference, or upload the image again")
    return path


def decode_image_payload(raw: str) -> bytes:
    """Decode a data: URL, b64: payload, or bare base64 (whitespace tolerated)."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("payload is empty")
    if raw.startswith(("data:", "b64:")):
        img_data, _ = media.load_input_image(raw)
        return img_data
    return base64.b64decode(re.sub(r"\s+", "", raw), validate=False)


def _guess_ext(img_data: bytes, verify: bool = True):
    """Return (ext, error). Validates that the bytes are a decodable image."""
    if not HAS_PIL:
        return ".jpg", None
    try:
        probe = PILImage.open(io.BytesIO(img_data))
        if verify:
            probe.verify()
        fmt = (probe.format or "JPEG").upper()
        ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp",
               "GIF": ".gif", "BMP": ".bmp"}.get(fmt, ".jpg")
        return ext, None
    except Exception as e:  # noqa: BLE001
        return ".jpg", f"payload is not a decodable image: {e}"


def save_upload_bytes(body: bytes, prefix: str = "input") -> dict:
    """Validate image bytes and write them under the input dir.

    Returns a report dict; HTTP callers use ``_status`` for the response code.
    """
    limit = config.ARK_MAX_UPLOAD_MB * 1024 * 1024
    if len(body) > limit:
        return {"ok": False, "error": f"payload exceeds {config.ARK_MAX_UPLOAD_MB} MB",
                "_status": 413}
    if not body:
        return {"ok": False, "error": "empty body", "_status": 400}

    ext, err = _guess_ext(body)
    if err:
        return {"ok": False, "error": err, "_status": 400}

    name = f"{prefix}_{uuid.uuid4().hex}{ext}"
    path = os.path.join(input_dir(), name)
    try:
        with open(path, "wb") as fh:
            fh.write(body)
    except OSError as e:
        return {"ok": False, "error": f"could not write upload: {e}", "_status": 500}

    logger.info("Received upload: %s (%d bytes)", name, len(body))
    return {"ok": True, "path": path, "ref": make_ref(name),
            "bytes": len(body), "filename": name}


def recent_uploads(limit: int = 5) -> list:
    """Newest uploaded images on disk, newest first."""
    try:
        names = os.listdir(input_dir())
    except OSError:
        return []
    entries = []
    for name in names:
        full = os.path.join(input_dir(), name)
        try:
            st = os.stat(full)
        except OSError:
            continue
        if not os.path.isfile(full):
            continue
        entries.append({"path": full, "ref": make_ref(name), "filename": name,
                        "bytes": st.st_size, "uploaded_at": int(st.st_mtime)})
    entries.sort(key=lambda e: e["uploaded_at"], reverse=True)
    return entries[:max(1, min(int(limit or 5), 20))]


def recent_uploads_public(limit: int = 5) -> list:
    """Recent uploads with opaque refs only (no server filesystem paths)."""
    out = []
    for entry in recent_uploads(limit):
        out.append({"ref": entry["ref"], "filename": entry["filename"],
                    "bytes": entry["bytes"], "uploaded_at": entry["uploaded_at"]})
    return out


def store_image_bytes(img_data: bytes, filename: str) -> dict:
    """Validate image bytes, write them under the input dir, return the report."""
    if not img_data:
        return _err("invalid_argument", "payload decoded to 0 bytes")

    limit = config.ARK_MAX_UPLOAD_MB * 1024 * 1024
    if len(img_data) > limit:
        return _err("invalid_argument",
                    f"image is {len(img_data)} bytes, over the {config.ARK_MAX_UPLOAD_MB} MB limit. "
                    "Downscale it on the client before uploading.")

    ext, err = _guess_ext(img_data)
    if err:
        return _err("invalid_argument", err)

    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(os.path.basename(filename or ""))[0])[:40]
    name = f"{(stem or 'upload')}_{uuid.uuid4().hex[:12]}{ext}"
    path = os.path.join(input_dir(), name)
    try:
        with open(path, "wb") as fh:
            fh.write(img_data)
    except OSError as e:
        return _err("load", f"could not write upload: {e}")

    logger.info("Received MCP upload: %s (%d bytes)", name, len(img_data))
    return _ok(path=path, ref=make_ref(name), bytes=len(img_data), filename=name)


# In-flight chunked uploads: upload_id -> {"chunks": {index: str}, "total": n,
# "filename": str, "updated": epoch}. Bounded so an abandoned upload cannot grow
# this forever.
_PENDING_UPLOADS: dict = {}
_PENDING_TTL = 1800  # seconds
_PENDING_MAX = 32


def _sweep_pending(now=None) -> None:
    now = time.time() if now is None else now
    for key, entry in list(_PENDING_UPLOADS.items()):
        if now - entry["updated"] > _PENDING_TTL:
            _PENDING_UPLOADS.pop(key, None)
    while len(_PENDING_UPLOADS) > _PENDING_MAX:
        oldest = min(_PENDING_UPLOADS, key=lambda k: _PENDING_UPLOADS[k]["updated"])
        _PENDING_UPLOADS.pop(oldest, None)


def handle_mcp_upload(data: str, filename: str = "", upload_id: str = "",
                      index: int = 0, total: int = 1) -> dict:
    """Store an image that exists only on the client (single or chunked base64)."""
    try:
        total = max(1, int(total or 1))
        index = max(0, int(index or 0))
    except (TypeError, ValueError):
        return _err("invalid_argument", "index and total must be integers")

    if total == 1:
        try:
            img_data = decode_image_payload(data)
        except Exception as e:  # noqa: BLE001
            return _err("invalid_argument", f"could not decode base64 payload: {e}")
        return store_image_bytes(img_data, filename)

    if not upload_id.strip():
        return _err("invalid_argument",
                    "upload_id is required when total > 1; pick a unique id and reuse "
                    "it for every slice of this image")
    if index >= total:
        return _err("invalid_argument", f"index {index} is out of range for total {total}")

    _sweep_pending()
    entry = _PENDING_UPLOADS.setdefault(
        upload_id.strip(),
        {"chunks": {}, "total": total, "filename": filename, "updated": time.time()},
    )
    _sweep_pending()  # the insertion above may have pushed past the cap
    if entry["total"] != total:
        return _err("invalid_argument",
                    f"upload_id {upload_id!r} was started with total={entry['total']}, "
                    f"got total={total}")
    if filename:
        entry["filename"] = filename

    slice_data = re.sub(r"\s+", "", data or "")
    if not slice_data:
        return _err("invalid_argument", f"slice {index} is empty")
    entry["chunks"][index] = slice_data
    entry["updated"] = time.time()

    received = len(entry["chunks"])
    if received < total:
        return _ok(pending=True, upload_id=upload_id.strip(), received=received,
                   total=total, next_index=sorted(set(range(total)) - set(entry["chunks"]))[0],
                   hint=f"Send the remaining slices with the same upload_id; "
                        f"{total - received} left.")

    missing = sorted(set(range(total)) - set(entry["chunks"]))
    if missing:
        return _err("invalid_argument", f"missing slices: {missing}")

    joined = "".join(entry["chunks"][i] for i in range(total))
    _PENDING_UPLOADS.pop(upload_id.strip(), None)
    try:
        img_data = base64.b64decode(joined, validate=False)
    except Exception as e:  # noqa: BLE001
        return _err("invalid_argument", f"assembled payload does not decode: {e}")
    return store_image_bytes(img_data, entry["filename"] or filename)
