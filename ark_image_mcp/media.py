"""Image loading, normalisation and MCP content helpers."""

import base64
import io
import json
import os
import re
import time
import urllib.parse
import uuid

import requests
from mcp.types import ImageContent

from . import config
from .config import logger

try:
    from PIL import Image as PILImage
    from PIL import ImageOps
    HAS_PIL = True
except ImportError:  # pragma: no cover
    PILImage = None
    ImageOps = None
    HAS_PIL = False

VALID_SIZES = {"1K", "1.5K", "2K", "4K"}
_SIZE_RE = re.compile(r"^\d{3,4}x\d{3,4}$")
MIN_AREA = 921600  # Seedream image editing requires area >= 921600 px
MAX_INPUT_DIM = 5000
MAX_REMOTE_BYTES = 30 * 1024 * 1024  # Seedream's per-image limit
UA_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def is_valid_size(size: str) -> bool:
    if size in VALID_SIZES:
        return True
    if _SIZE_RE.match(size):
        w, h = (int(p) for p in size.split("x"))
        return 512 <= w <= 4096 and 512 <= h <= 4096 and w * h >= MIN_AREA
    return False


def unique_path(output_dir: str, ext: str) -> str:
    ts = int(time.time())
    token = uuid.uuid4().hex[:6]
    return os.path.join(output_dir, f"ark_img_{ts}_{token}.{ext}")


def sniff_ext(img_data: bytes, ct: str = "") -> str:
    """Guess file extension from Content-Type, falling back to PIL and then png."""
    ct_lower = ct.lower()
    if "jpeg" in ct_lower or "jpg" in ct_lower:
        return "jpg"
    if "png" in ct_lower:
        return "png"
    if "webp" in ct_lower:
        return "webp"
    if HAS_PIL:
        try:
            fmt = (PILImage.open(io.BytesIO(img_data)).format or "").lower()
            if fmt == "jpeg":
                return "jpg"
            if fmt in ("png", "webp"):
                return fmt
        except Exception:
            pass
    return "png"


def download_image(url: str, output_dir: str) -> str:
    last_exc = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=UA_HEADERS, timeout=120)
            resp.raise_for_status()
            content = resp.content
            if len(content) > MAX_REMOTE_BYTES:
                raise ValueError("image download exceeds the size limit")
            ext = sniff_ext(content, resp.headers.get("Content-Type", ""))
            filepath = unique_path(output_dir, ext)
            with open(filepath, "wb") as f:
                f.write(content)
            return filepath
        except Exception as e:  # noqa: BLE001 - retried with backoff
            last_exc = e
            logger.warning("Download attempt %d/3 failed for %s: %s", attempt + 1, url[:80], e)
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc


def save_b64_data(b64_str: str, output_dir: str) -> str:
    """Decode a base64-encoded image (optionally a data URI) and save it."""
    data = b64_str.strip()
    if data.startswith("data:"):
        data = data.split(",", 1)[-1]
    raw = base64.b64decode(data)
    ext = sniff_ext(raw)
    filepath = unique_path(output_dir, ext)
    with open(filepath, "wb") as f:
        f.write(raw)
    return filepath


def load_input_image(source: str) -> tuple:
    """Load an image from a local path, http(s) URL, data: URL or b64: payload.

    Returns (img_data, source_label). The data:/b64: forms exist for remote
    clients whose files are not readable on this machine.
    """
    s = (source or "").strip()
    if not s:
        raise ValueError("empty image source")

    if s.startswith("data:"):
        m = re.match(r"^data:([^;,]*)(;base64)?,(.*)$", s, re.S)
        if not m:
            raise ValueError("malformed data URL (expected data:<mime>;base64,<payload>)")
        mime, is_b64, payload = m.group(1), m.group(2), m.group(3)
        data = base64.b64decode(payload, validate=False) if is_b64 \
            else urllib.parse.unquote_to_bytes(payload)
        if not data:
            raise ValueError("data URL decoded to 0 bytes")
        return data, f"data:{mime or 'image/*'} ({len(data)} bytes)"

    if s.startswith("b64:"):
        data = base64.b64decode(s[4:], validate=False)
        if not data:
            raise ValueError("b64: payload decoded to 0 bytes")
        return data, f"base64 payload ({len(data)} bytes)"

    # Local file? Reject obviously relative paths early with an actionable error,
    # instead of letting requests.get() fail with a confusing URL error.
    try:
        with open(s, "rb") as f:
            img_data = f.read()
        return img_data, os.path.abspath(s)
    except OSError:
        pass
    if not s.startswith(("http://", "https://")):
        raise ValueError(
            f"not a readable local path on this machine and not an http(s) URL: {s!r}. "
            "This server may run on a DIFFERENT machine than your client, so a file your client "
            "can see does not exist here. Do one of these instead:\n"
            "  * pass a public http(s) URL for the image, or\n"
            "  * call ark_upload_image(data=<base64 of the file>) and use the returned `path`, or\n"
            "  * if you have a shell with internet access: " + config.upload_hint() + "\n"
            "Reserve raw data:/b64: payloads for images under ~100 KB; anything larger is far "
            "cheaper to upload once than to inline in every tool call."
        )
    resp = requests.get(s, headers=UA_HEADERS, timeout=(10, 60))
    resp.raise_for_status()
    content = resp.content
    if len(content) > MAX_REMOTE_BYTES:
        raise ValueError(f"remote image exceeds {MAX_REMOTE_BYTES // (1024 * 1024)} MB")
    return content, s


def to_base64_data_uri(img_data: bytes) -> str:
    fmt = "PNG"
    try:
        img = PILImage.open(io.BytesIO(img_data))
        fmt = img.format or "PNG"
    except Exception:
        pass
    mime = "image/png"
    if fmt.upper() in ("JPEG", "JPG"):
        mime = "image/jpeg"
    elif fmt.upper() == "WEBP":
        mime = "image/webp"
    b64 = base64.b64encode(img_data).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def flatten_to_rgb(img):
    """Convert any PIL image to RGB, compositing transparency onto white."""
    if img.mode == "RGB":
        return img
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = PILImage.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


def maybe_compress(img_data: bytes) -> tuple:
    """Fix EXIF orientation and halve images at/over MAX_INPUT_DIM.

    Returns (img_data, modified). Untouched images keep their original bytes.
    """
    if not HAS_PIL:
        return img_data, False
    try:
        img = PILImage.open(io.BytesIO(img_data))
        orientation = img.getexif().get(0x0112, 1)
        need_transpose = orientation != 1
        if need_transpose:
            img = ImageOps.exif_transpose(img)
        w, h = img.size
        if not need_transpose and w < MAX_INPUT_DIM and h < MAX_INPUT_DIM:
            return img_data, False  # untouched
        if w >= MAX_INPUT_DIM or h >= MAX_INPUT_DIM:
            w, h = w // 2, h // 2
            img = img.resize((w, h), PILImage.LANCZOS)
            need_transpose = True
        buf = io.BytesIO()
        flatten_to_rgb(img).save(buf, format="JPEG", quality=92)
        return buf.getvalue(), need_transpose
    except Exception:
        return img_data, False


def downscale_uri(img_data: bytes, max_dim: int = 1024, quality: int = 85) -> str:
    """Encode image bytes as a downscaled JPEG data URI (for vision-model calls)."""
    img = PILImage.open(io.BytesIO(img_data))
    img = ImageOps.exif_transpose(img)
    img.thumbnail((max_dim, max_dim), PILImage.LANCZOS)
    img = flatten_to_rgb(img)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"


def to_display_jpeg(img_data: bytes, max_dim: int = 1024, quality: int = 82) -> bytes:
    """Re-encode as a chat-sized JPEG."""
    if not HAS_PIL:
        return img_data
    img = PILImage.open(io.BytesIO(img_data))
    img = ImageOps.exif_transpose(img)
    img = flatten_to_rgb(img)
    img.thumbnail((max_dim, max_dim), PILImage.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def parse_bbox(text: str):
    """Parse a [x1,y1,x2,y2] bbox from text (0-1000 normalized)."""
    if not text:
        return None
    try:
        arr = json.loads(text.strip())
        if isinstance(arr, list) and len(arr) == 4 and all(isinstance(v, (int, float)) for v in arr):
            return [int(v) for v in arr]
    except (ValueError, TypeError):
        pass
    m = re.search(r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\]", text)
    if not m:
        return None
    return [int(m.group(i)) for i in range(1, 5)]


def parse_region_bbox(region: str):
    """Parse a '[x1,y1,x2,y2]' (0-1000) region and clamp it to Seedream's 0-999 space."""
    bbox = parse_bbox(region)
    if not bbox:
        return None
    x1, y1, x2, y2 = bbox
    clamp = lambda v: max(0, min(999, int(v)))  # noqa: E731
    x1, y1, x2, y2 = clamp(x1), clamp(y1), clamp(x2), clamp(y2)
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def prepare_reference_images(sources, notes) -> list:
    """Turn image sources into Ark `image` entries.

    Public http(s) URLs are passed straight through (the Ark API fetches them),
    local files / data URIs / b64 payloads become base64 data URIs. The list is
    capped at ARK_MAX_REF_IMAGES with a note when trimmed.
    """
    refs = []
    for src in sources or []:
        s = (src or "").strip()
        if not s:
            continue
        if s.startswith(("http://", "https://")):
            refs.append(s)
            continue
        data, label = load_input_image(s)
        compressed, was_compressed = maybe_compress(data)
        if was_compressed:
            short = label[:60] + "..." if len(label) > 60 else label
            notes.append(
                f"Input modified (orientation fixed or dim >= {MAX_INPUT_DIM}px resized): {short}")
        refs.append(to_base64_data_uri(compressed))
    limit = max(1, int(config.ARK_MAX_REF_IMAGES))
    if len(refs) > limit:
        notes.append(
            f"Too many reference images ({len(refs)}); using the first {limit} "
            f"(ARK_MAX_REF_IMAGES={limit}).")
        refs = refs[:limit]
    return refs


def load_vision_uris(sources) -> list:
    """Load 1..ARK_MAX_VISION_IMAGES images as downscaled JPEG data URIs."""
    sources = [s for s in (sources or []) if s and str(s).strip()]
    limit = max(1, int(config.ARK_MAX_VISION_IMAGES))
    if len(sources) > limit:
        raise ValueError(
            f"at most {limit} images can be inspected in one call (got {len(sources)}); "
            "split the question or use fewer images")
    uris = []
    for src in sources:
        data, _ = load_input_image(str(src))
        uris.append(downscale_uri(data))
    return uris


def inline_image_blocks(files, max_images: int = 4, max_dim: int = 1024) -> list:
    """Re-encode local result files as chat-sized MCP image content blocks."""
    blocks = []
    for path in (files or [])[:max_images]:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            payload = to_display_jpeg(data, max_dim=max_dim)
            if HAS_PIL:
                mime = "image/jpeg"
            else:
                ext = sniff_ext(data)
                mime = {"jpg": "image/jpeg", "png": "image/png",
                        "webp": "image/webp"}.get(ext, "image/jpeg")
            blocks.append(ImageContent(
                type="image", data=base64.b64encode(payload).decode(), mime_type=mime))
        except Exception as e:  # noqa: BLE001 - display is best effort
            logger.warning("Could not inline image %s: %s", path, e)
    return blocks
