"""FastMCP 4 server for Volcano Ark Seedream image generation and vision.

Generation and editing call Seedream directly with all reference images. A
vision model is used only by the explicit ``inspect_image`` tool. The HTTP
transport keeps the phone/Chatbox flow: browser upload page, bearer token via
header or query, auto-deferred jobs and Markdown-ready hosted image links.
"""

import json
import os
import re
import tempfile
import time
from typing import Optional

from fastmcp import FastMCP
from fastmcp.tools import ToolResult
from mcp.types import TextContent, ToolAnnotations

from . import __version__, ark_api, config, hosting, jobs, media, upload_web, uploads
from .config import logger

# ---------------------------------------------------------------------------
# Tool output schemas (advertised as outputSchema; structuredContent matches)
# ---------------------------------------------------------------------------
_JOB_FIELDS = {
    "job_id": {"type": "string"},
    "status": {"type": "string"},
    "tool": {"type": "string"},
    "hint": {"type": "string"},
    "elapsed": {"type": "number"},
    "error_type": {"type": "string"},
    "error": {"type": "string"},
}

GENERATE_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "files": {"type": "array", "items": {"type": "string"}},
        "prompt": {"type": "string"},
        "model": {"type": "string"},
        "created": {"type": "integer"},
        "usage": {"type": "object"},
        "notes": {"type": "array", "items": {"type": "string"}},
        "urls": {"type": "array", "items": {"type": "string"}},
        "errors": {"type": "array", "items": {"type": "string"}},
        "share_urls": {"type": "array", "items": {"type": "string"}},
        "markdown": {"type": "array", "items": {"type": "string"}},
        "hosting": {"type": "object"},
        **_JOB_FIELDS,
    },
    "required": ["ok"],
}

INSPECT_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "answer": {"type": "string"},
        "model": {"type": "string"},
        **_JOB_FIELDS,
    },
    "required": ["ok"],
}

JOB_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "job_id": {"type": "string"},
        "status": {"type": "string"},
        "tool": {"type": "string"},
        "result": {"type": "object"},
        "error": {"type": "string"},
        "elapsed": {"type": "number"},
        "hint": {"type": "string"},
        "error_type": {"type": "string"},
    },
    "required": ["ok"],
}

SHOW_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "markdown": {"type": "string"},
        "url": {"type": "string"},
        "source": {"type": "string"},
        "bytes": {"type": "integer"},
        "note": {"type": "string"},
        "error_type": {"type": "string"},
        "error": {"type": "string"},
    },
    "required": ["ok"],
}

UPLOAD_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "ref": {"type": "string"},
        "bytes": {"type": "integer"},
        "filename": {"type": "string"},
        "pending": {"type": "boolean"},
        "upload_id": {"type": "string"},
        "received": {"type": "integer"},
        "total": {"type": "integer"},
        "next_index": {"type": "integer"},
        "hint": {"type": "string"},
        "error_type": {"type": "string"},
        "error": {"type": "string"},
    },
    "required": ["ok"],
}

RECENT_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "filename": {"type": "string"},
                    "bytes": {"type": "integer"},
                    "uploaded_at": {"type": "integer"},
                },
            },
        },
        "count": {"type": "integer"},
        "hint": {"type": "string"},
        "error_type": {"type": "string"},
        "error": {"type": "string"},
    },
    "required": ["ok"],
}

CHARACTER_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "identity_profile": {"type": "string"},
        "anchor_index": {"type": "integer"},
        "templates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "preset": {"type": "string"},
                    "ref": {"type": "string"},
                    "markdown": {"type": "array", "items": {"type": "string"}},
                    "share_urls": {"type": "array", "items": {"type": "string"}},
                    "error": {"type": "string"},
                },
            },
        },
        "total": {"type": "integer"},
        "model": {"type": "string"},
        "size": {"type": "string"},
        "markdown": {"type": "array", "items": {"type": "string"}},
        "share_urls": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
        **_JOB_FIELDS,
    },
    "required": ["ok"],
}

CHARACTER_PRESETS = [
    ("正面半身像", "front_half",
     "正面朝向镜头，构图裁到腰部（上半身完整入画），双臂自然垂放或自然摆放，左右手臂都不被切出画面"),
    ("四十五度侧面半身像", "side45_half",
     "四十五度侧面朝向镜头，构图裁到腰部（上半身完整入画），双臂自然垂放或自然摆放，左右手臂都不被切出画面"),
    ("正面微笑半身像", "front_smile",
     "正面朝向镜头自然微笑，构图裁到腰部（上半身完整入画），双臂自然垂放或自然摆放，左右手臂都不被切出画面"),
    ("四十五度侧面微笑半身像", "side45_smile",
     "四十五度侧面朝向镜头自然微笑，构图裁到腰部（上半身完整入画），双臂自然垂放或自然摆放，左右手臂都不被切出画面"),
    ("正面全身像", "full_body",
     "正面朝向镜头全身入画，自然站姿，双臂自然垂放，手臂完整不被切出画面"),
]


# ---------------------------------------------------------------------------
# Instructions
# ---------------------------------------------------------------------------
def _build_instructions() -> str:
    return (
        "Volcano Ark Seedream image tools.\n"
        "TOOLS\n"
        "- generate_image(prompt, images?, size, model?, region?, watermark?, output_dir?): "
        "text-to-image, instruction-based edit, multi-image fusion, revision and portrait generation. "
        "`images` entries can be server upload refs (`upload:...` from ark_recent_uploads/"
        "ark_upload_image), local paths, public http(s) URLs or data URIs (up to ARK_MAX_REF_IMAGES). "
        "Pass refs exactly as returned; they are NOT filesystem paths and work only in ark_* image "
        "inputs. Refer to images as 图1, 图2... in the prompt. For an edit, put the image to edit "
        "first and be explicit about what changes and what must stay. For a revision, pass the previous "
        "result as image 1 and the original as image 2, and give only the issues to fix. For a portrait, "
        "pass the character template as image 1 and the style reference as image 2, and state which parts "
        "come from each. region='[x1,y1,x2,y2]' (0-1000) restricts an edit to that box via Seedream's "
        "<bbox> prompt tag.\n"
        "- create_character(images, count=3, size='1024x1536', model?): build a reusable character from "
        "1-10 photos of one person. The vision model extracts an identity profile and picks the best "
        "anchor photo; Seedream then makes up to 5 standard templates (front/side half-body, smiles, "
        "full body; use count for how many). Returns identity_profile + template refs (`upload:...`) and "
        "Markdown/share links. Use it when the user asks to create a character, 人物模板, or 角色; reuse a "
        "template ref as image 1 for later portraits.\n"
        "- inspect_image(images, question, max_tokens?): ask a vision model about 1-5 images "
        "(describe, locate, compare/verify, scene or identity profile). Put ALL sub-questions in ONE "
        "call; each call takes 30-70 s, so a second call is expensive.\n"
        "SLOW CALLS OVER HTTP: generate_image, inspect_image and create_character return {ok:true, job_id, "
        "status:'running'} "
        "immediately; poll ark_job_status(job_id, wait_seconds=25) until status is 'ok' or 'error', then "
        "read `result`. Use one long poll (25 s), not many short ones. This is normal, not a failure. "
        "Over stdio they return the real result directly.\n"
        "FILES THAT ONLY EXIST ON THE CLIENT (phone/Chatbox): open <UPLOAD_PAGE> in a browser, pick the "
        "photo, then call ark_recent_uploads() and pass files[0].ref inside the images list. If the user "
        "says they just uploaded or just shared a photo (e.g. '用刚上传的图'), call ark_recent_uploads() "
        "immediately and use the newest ref without asking for a path. Alternatives: a public http(s) "
        "URL, or ark_upload_image(data=<base64>) (use upload_id/index/total chunks when large). Refs and "
        "server paths cannot be opened by workspace/file tools; do not try to copy or download them into "
        "a workspace. If you need to show an uploaded image in chat, call ark_show_image(image=<ref>).\n"
        "RESULTS: {ok:true, files, prompt, ...} or {ok:false, error_type, error}. When image hosting is "
        "configured, results include share_urls and markdown lines. On phone/remote hosts use those "
        "Markdown lines for display instead of trying to move local files into a workspace. `files` are "
        "server-side paths and only work with ark_* tools on this server.\n"
        "SHOWING IMAGES: if a result contains markdown, repeat those lines verbatim. Desktop/stdio hosts "
        "that render MCP images already get the image inline. For Markdown-only clients call "
        "ark_show_image(image=<path or upload ref>) and repeat its markdown. The returned URL is for "
        "Markdown display only; do not try to fetch or copy it with workspace tools. Use output_dir when "
        "the server shares your filesystem. Keep prompts concise (roughly <=300 Chinese characters / 600 "
        "English words)."
    ).replace("<UPLOAD_PAGE>", config.upload_page_url())


mcp = FastMCP(
    "ark-image-gen",
    version=__version__,
    website_url="https://github.com/Hinahayata0224/ark-image-mcp",
    instructions=_build_instructions(),
)
upload_web.register_routes(mcp)


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------
def _error_payload(error_type: str, message: str) -> dict:
    return {"ok": False, "error_type": error_type, "error": message}


def _project(data: dict, schema: dict) -> dict:
    """Keep only fields the advertised output schema knows, dropping None values."""
    props = schema.get("properties", {})
    out = {k: v for k, v in (data or {}).items() if k in props and v is not None}
    out.setdefault("ok", bool((data or {}).get("ok", True)))
    return out


def _json_text(data: dict) -> TextContent:
    return TextContent(type="text", text=json.dumps(data, ensure_ascii=False))


def _simple_result(data: dict, schema: Optional[dict] = None) -> ToolResult:
    if schema is not None:
        data = _project(data, schema)
    return ToolResult(content=[_json_text(data)], structured_content=data)


def _job_handle_result(handle: dict, schema: dict) -> ToolResult:
    return _simple_result(handle, schema)


def _generation_result(data: dict) -> ToolResult:
    data = _project(data, GENERATE_OUTPUT_SCHEMA)
    blocks = []
    if data.get("ok") and config.ARK_INLINE_IMAGES:
        blocks = media.inline_image_blocks(data.get("files") or [])
    return ToolResult(
        content=[_json_text(data), *blocks],
        structured_content=data,
    )


def _inspect_result(data: dict) -> ToolResult:
    data = _project(data, INSPECT_OUTPUT_SCHEMA)
    if data.get("ok") and data.get("answer") is not None:
        content = [TextContent(type="text", text=str(data["answer"]))]
    else:
        content = [_json_text(data)]
    return ToolResult(content=content, structured_content=data)


# ---------------------------------------------------------------------------
# Core logic (plain functions, usable by jobs and tests)
# ---------------------------------------------------------------------------
def _normalize_images(value) -> list:
    """Accept a list of sources, or the legacy comma-separated string form."""
    if value is None:
        return []
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return []
        if s.startswith(("data:", "b64:")):
            return [s]
        return [part.strip() for part in s.split(",") if part.strip()]
    return [str(v).strip() for v in value if v is not None and str(v).strip()]


def _resolve_image_refs(value) -> list:
    """Normalize image sources and resolve `upload:<filename>` refs to server files."""
    sources = _normalize_images(value)
    resolved = []
    for source in sources:
        if source.startswith(uploads.REF_PREFIX):
            resolved.append(uploads.resolve_ref(source))
        else:
            resolved.append(source)
    return resolved


def _pick_model(model: Optional[str], coordinate: bool = False) -> str:
    if model and model.strip():
        return model.strip()
    return config.ARK_COORD_MODEL if coordinate else config.ARK_MODEL


def _resolve_output_dir(output_dir: Optional[str]) -> str:
    raw = (output_dir or config.ARK_OUTPUT_DIR or "").strip()
    target = os.path.abspath(os.path.expanduser(raw)) if raw else os.getcwd()
    os.makedirs(target, exist_ok=True)
    return target


def generate_image_core(prompt: str, images=None, size: str = "2K",
                        model: Optional[str] = None, region: Optional[str] = None,
                        watermark: bool = False,
                        output_dir: Optional[str] = None) -> dict:
    """Generate or edit an image directly with Seedream."""
    if not config.ARK_API_KEY:
        return _error_payload("config", "ARK_API_KEY environment variable is not set.")
    if not prompt or not prompt.strip():
        return _error_payload("invalid_argument", "prompt must not be empty.")
    if not media.is_valid_size(size):
        return _error_payload(
            "invalid_argument",
            f"invalid size '{size}'. Valid options: square presets 1K/1.5K/2K/4K "
            f"or WIDTHxHEIGHT with each side 512-4096.")

    try:
        image_list = _resolve_image_refs(images)
    except ValueError as e:
        return _error_payload("invalid_argument", str(e))
    try:
        output_path = _resolve_output_dir(output_dir)
    except OSError as e:
        return _error_payload("invalid_argument", f"cannot create output_dir: {e}")

    notes = []
    try:
        refs = media.prepare_reference_images(image_list, notes)
    except Exception as e:  # noqa: BLE001 - surface a readable load error
        return _error_payload("load", str(e))

    bbox = None
    final_prompt = prompt.strip()
    if region and region.strip():
        if not refs:
            return _error_payload("invalid_argument",
                                  "region requires at least one reference image.")
        bbox = media.parse_region_bbox(region)
        if bbox is None:
            return _error_payload(
                "invalid_argument",
                f"invalid region '{region}'. Expected [x1,y1,x2,y2] (0-1000).")
        x1, y1, x2, y2 = bbox
        final_prompt = (
            "图1 是要编辑的参考图。\n"
            f"只修改图1中 <bbox>{x1} {y1} {x2} {y2}</bbox> 框选的区域：{prompt.strip()}\n"
            "该区域之外的画面内容、人物、服装、背景、光线与构图保持与图1完全一致。"
        )
        notes.append(f"Region -> <bbox>{' '.join(str(v) for v in bbox)}</bbox>")

    selected_model = _pick_model(model, coordinate=bbox is not None)
    payload = {
        "model": selected_model,
        "prompt": final_prompt,
        "response_format": "url",
        "size": size,
        "watermark": watermark,
    }
    if refs:
        payload["image"] = refs[0] if len(refs) == 1 else refs

    logger.info("Generating image: size=%s refs=%d bbox=%s model=%s",
                size, len(refs), bool(bbox), selected_model)
    return ark_api.generate_images(
        payload, output_path, notes, {"prompt": final_prompt})


def inspect_image_core(images=None, question: str = "", max_tokens: int = 1600) -> dict:
    """Ask the vision model a question about 1..N images."""
    if not config.ARK_API_KEY:
        return _error_payload("config", "ARK_API_KEY environment variable is not set.")
    sources = _normalize_images(images)
    if not sources:
        return _error_payload("invalid_argument", "images must contain at least one image.")
    if len(sources) > max(1, int(config.ARK_MAX_VISION_IMAGES)):
        return _error_payload(
            "invalid_argument",
            f"at most {config.ARK_MAX_VISION_IMAGES} images can be inspected in one call "
            f"(got {len(sources)}); split the question or use fewer images.")
    try:
        sources = _resolve_image_refs(sources)
    except ValueError as e:
        return _error_payload("invalid_argument", str(e))
    if not question or not question.strip():
        return _error_payload("invalid_argument", "question must not be empty.")
    try:
        max_tokens = max(200, min(int(max_tokens or 1600), 4096))
    except (TypeError, ValueError):
        max_tokens = 1600
    try:
        uris = media.load_vision_uris(sources)
    except Exception as e:  # noqa: BLE001
        return _error_payload("load", str(e))
    try:
        answer = ark_api.chat_with_images(question.strip(), uris, max_tokens=max_tokens)
    except Exception as e:  # noqa: BLE001
        return _error_payload("api", f"vision request failed: {e}")
    return {"ok": True, "answer": (answer or "").strip(), "model": config.ARK_VISION_MODEL}


def _parse_json_object(text) -> dict:
    """Extract the first-{...last-} JSON object from a model answer."""
    if not isinstance(text, str):
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        value = json.loads(text[start:end + 1])
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _sample_indices(count: int, limit: int) -> list:
    if count <= limit:
        return list(range(count))
    step = count / float(limit)
    return [int(i * step) for i in range(limit)]


def _parse_anchor(value) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        match = re.search(r"\d+", value)
        if match:
            return int(match.group(0))
    return None


def _character_profile_question(count: int) -> str:
    return (
        f"下面是同一个人的 {count} 张照片。请只输出一个 JSON 对象："
        '{"profile": "...", "anchor": 1}\n'
        "1) profile: 用中文精炼描述此人的身份特征（约 200-400 字）：脸型、眼型/眼距、眉形、鼻型、"
        "嘴唇、下颌、发型发色、肤色、体态/肩型，以及标志性特征（痣、酒窝等）。如果有多张照片，"
        "综合共有的身份特征并补充独有细节。\n"
        f"2) anchor: 从这 {count} 张照片中选出最适合作为身份锚点的一张，返回 1 开始的序号"
        "（正面朝向镜头、面部清晰、光线好、表情自然、无遮挡）。\n"
        "不要输出 JSON 以外的内容。"
    )


def _character_template_prompt(desc: str, pose: str, profile: str, num_refs: int) -> str:
    if num_refs > 1:
        role = ("图1 是身份锚点照片；图2 起是同一个人的其他参考照片，用于补充五官、发型和体态细节。")
    else:
        role = "图1 是身份锚点照片。"
    return (
        f"生成一张{desc}：{pose}。\n"
        f"{role}\n"
        "只保留人物的面部与体态身份特征，严格按身份画像还原脸型、五官、发型、肤色与体态；"
        "忽略参考照片里的服装、背景、光线和色调。\n"
        "整体要像自然生活照，不要证件照：背景为柔和素色的室内或虚化自然光环境（无文字、图案或 logo）；"
        "穿着简约的自然色系便装（无图案无 logo，不要西装或制服）；表情自然放松。\n"
        f"身份画像：{profile[:1500]}"
    )


def create_character_core(images=None, count: int = 3, size: str = "1024x1536",
                          model: Optional[str] = None) -> dict:
    """Build a reusable character: identity profile + anchor + template images."""
    if not config.ARK_API_KEY:
        return _error_payload("config", "ARK_API_KEY environment variable is not set.")
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 0
    if not 1 <= count <= len(CHARACTER_PRESETS):
        return _error_payload(
            "invalid_argument", f"count must be between 1 and {len(CHARACTER_PRESETS)}.")
    if not media.is_valid_size(size):
        return _error_payload(
            "invalid_argument",
            f"invalid size '{size}'. Valid options: square presets 1K/1.5K/2K/4K "
            f"or WIDTHxHEIGHT with each side 512-4096.")

    try:
        sources = _resolve_image_refs(images)
    except ValueError as e:
        return _error_payload("invalid_argument", str(e))
    if not sources:
        return _error_payload("invalid_argument", "images must contain at least one photo.")

    notes = []
    ref_limit = max(1, int(config.ARK_MAX_REF_IMAGES))
    if len(sources) > ref_limit:
        notes.append(
            f"Too many photos ({len(sources)}); using the first {ref_limit} "
            f"(ARK_MAX_REF_IMAGES={ref_limit}).")
        sources = sources[:ref_limit]

    vision_limit = max(1, int(config.ARK_MAX_VISION_IMAGES))
    sample_indices = _sample_indices(len(sources), vision_limit)
    sampled = [sources[i] for i in sample_indices]
    if len(sample_indices) < len(sources):
        notes.append(
            f"Identity profile used {len(sampled)} uniformly sampled photos out of {len(sources)}; "
            "all photos are still sent to Seedream.")
    try:
        uris = media.load_vision_uris(sampled)
    except Exception as e:  # noqa: BLE001
        return _error_payload("load", str(e))
    try:
        answer = ark_api.chat_with_images(
            _character_profile_question(len(sampled)), uris, max_tokens=900)
    except Exception as e:  # noqa: BLE001
        return _error_payload("api", f"identity profile failed: {e}")

    parsed = _parse_json_object(answer)
    profile = str(parsed.get("profile") or "").strip()
    if not profile:
        profile = (answer or "").strip()
    if not profile:
        return _error_payload("api", "the vision model returned no identity profile")
    anchor_local = _parse_anchor(parsed.get("anchor"))
    if anchor_local is None or not 1 <= anchor_local <= len(sampled):
        anchor_local = 1
        notes.append("The vision model did not return a valid anchor index; using the first photo.")
    anchor_index = sample_indices[anchor_local - 1]
    anchor_source = sources[anchor_index]
    ordered_sources = [anchor_source] + [
        src for i, src in enumerate(sources) if i != anchor_index]

    try:
        refs = media.prepare_reference_images(ordered_sources, notes)
    except Exception as e:  # noqa: BLE001
        return _error_payload("load", str(e))
    if not refs:
        return _error_payload("load", "no reference images could be prepared.")

    upload_dir = uploads.input_dir()
    selected_model = _pick_model(model)
    templates = []
    all_markdown = []
    all_share_urls = []
    for desc, slug, pose in CHARACTER_PRESETS[:count]:
        prompt = _character_template_prompt(desc, pose, profile, len(refs))
        payload = {
            "model": selected_model,
            "prompt": prompt,
            "response_format": "url",
            "size": size,
            "watermark": False,
        }
        payload["image"] = refs[0] if len(refs) == 1 else refs
        template_notes = []
        try:
            out = ark_api.generate_images(
                payload, upload_dir, template_notes, {"prompt": prompt})
        except Exception as e:  # noqa: BLE001
            out = {"ok": False, "error": str(e)}
        notes.extend(template_notes)
        if out.get("ok") and out.get("files"):
            source_file = out["files"][0]
            ext = os.path.splitext(source_file)[1] or ".jpg"
            new_name = f"character_{slug}_{int(time.time() * 1000)}{ext}"
            new_path = os.path.join(upload_dir, new_name)
            try:
                os.replace(source_file, new_path)
                ref = uploads.make_ref(new_name)
            except OSError:
                ref = uploads.make_ref(os.path.basename(source_file))
            entry = {"preset": desc, "ref": ref}
            md = out.get("markdown") or []
            if md:
                entry["markdown"] = md
                all_markdown.extend(md)
            share = out.get("share_urls") or []
            if share:
                entry["share_urls"] = share
                all_share_urls.extend(share)
            templates.append(entry)
        else:
            reason = out.get("error") or "image generation failed"
            logger.warning("Character template %s failed: %s", desc, reason)
            templates.append({"preset": desc, "error": str(reason)[:500]})

    created = sum(1 for entry in templates if entry.get("ref"))
    if created == 0:
        return {"ok": False, "error_type": "api",
                "error": "all template generations failed; see templates for details",
                "templates": templates}
    result = {
        "ok": True,
        "identity_profile": profile[:2500],
        "anchor_index": anchor_index + 1,
        "templates": templates,
        "total": len(templates),
        "model": selected_model,
        "size": size,
    }
    if all_markdown:
        result["markdown"] = all_markdown
    if all_share_urls:
        result["share_urls"] = all_share_urls
    if notes:
        result["notes"] = notes
    return result


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------
@mcp.tool(
    annotations=ToolAnnotations(
        title="Generate or edit an image",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
    output_schema=GENERATE_OUTPUT_SCHEMA,
)
def generate_image(
    prompt: str,
    images: Optional[list[str] | str] = None,
    size: str = "2K",
    model: Optional[str] = None,
    region: Optional[str] = None,
    watermark: bool = False,
    output_dir: Optional[str] = None,
) -> ToolResult:
    """Generate or edit images with Doubao-Seedream on Volcano Ark.

    This sends your instruction and all reference images straight to Seedream;
    no intermediate vision-model prompt rewrite happens. Over HTTP the call
    returns a job handle immediately — poll ark_job_status(job_id,
    wait_seconds=25) until done; over stdio it returns the result (and the
    image content) directly.

    In phone/Chatbox sandboxes, server `files` paths and returned URLs cannot
    be opened by workspace tools. Use `markdown`/`share_urls` from the result
    for display, and pass upload refs (`upload:...`) in `images`; do not try to
    copy server files into a workspace.

    Args:
        prompt: Natural-language description of the image or the change. Be
            explicit about what to change and what to keep. Refer to reference
            images as 图1, 图2... For a revision, pass the previous result and
            the original as images, and list only the issues to fix.
        images: Ordered reference images: upload refs (`upload:...` from
            ark_recent_uploads/ark_upload_image), local paths, public http(s)
            URLs or data URIs. The first image is the main image to edit. Up to
            ARK_MAX_REF_IMAGES (10 by default for Seedream 5.5 / 5.0). Refs are
            server-side handles, not filesystem paths.
        size: Square presets "1K"/"1.5K"/"2K"/"4K" or explicit "WIDTHxHEIGHT"
            (each side 512-4096; area >= 921600 px).
        model: Optional Seedream model override (default ARK_MODEL: Seedream
            5.5; use "doubao-seedream-5-0-flash-260915" for faster drafts).
        region: Optional "[x1,y1,x2,y2]" (0-1000 normalized) to restrict the
            edit to that box. Converted into Seedream's official
            <bbox>x1 y1 x2 y2</bbox> prompt tag and routed to ARK_COORD_MODEL
            (Seedream 5.0 pro/flash supports coordinate editing).
        watermark: Whether to add the "AI generated" watermark.
        output_dir: Directory for generated files. Defaults to ARK_OUTPUT_DIR or
            the server's working directory.
    """
    args = {"prompt": prompt, "images": images, "size": size, "model": model,
            "region": region, "watermark": watermark, "output_dir": output_dir}
    handle = jobs.maybe_defer("generate_image", generate_image_core, args)
    if handle is not None:
        return _job_handle_result(handle, GENERATE_OUTPUT_SCHEMA)
    return _generation_result(generate_image_core(**args))


@mcp.tool(
    annotations=ToolAnnotations(
        title="Inspect images with a vision model",
        read_only_hint=True,
        open_world_hint=True,
    ),
    output_schema=INSPECT_OUTPUT_SCHEMA,
)
def inspect_image(
    images: list[str] | str,
    question: str,
    max_tokens: int = 1600,
) -> ToolResult:
    """Ask a vision model a question about one or more images.

    Use it to describe what an image shows, locate an object (ask for a JSON
    bbox in 0-1000 normalized coordinates), compare an edit against the original
    and the intent, or build a scene/identity profile. Over HTTP the call
    returns a job handle immediately — poll ark_job_status until done.

    Put ALL the details you need into ONE question (e.g. "return JSON with
    bbox, aspect ratio and outfit details"): each vision call takes ~30-70 s,
    so a follow-up question is expensive.

    Args:
        images: 1-5 images as upload refs (`upload:...`), local paths, URLs or
            data URIs.
        question: The question or instruction for the vision model. For strict
            JSON output, say so explicitly in the question.
        max_tokens: Maximum answer length (default 1600, clamped 200-4096).
    """
    args = {"images": images, "question": question, "max_tokens": max_tokens}
    handle = jobs.maybe_defer("inspect_image", inspect_image_core, args)
    if handle is not None:
        return _job_handle_result(handle, INSPECT_OUTPUT_SCHEMA)
    return _inspect_result(inspect_image_core(**args))


@mcp.tool(
    annotations=ToolAnnotations(
        title="Create a reusable character from photos",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
    output_schema=CHARACTER_OUTPUT_SCHEMA,
)
def create_character(
    images: list[str] | str,
    count: int = 3,
    size: str = "1024x1536",
    model: Optional[str] = None,
) -> ToolResult:
    """Create a reusable character from photos of one person.

    Server-side two-stage flow: the vision model extracts an identity profile
    and picks the best anchor photo; Seedream then generates `count` standard
    templates with a neutral background and plain clothing. Template order:
    1 front half-body, 2 45-degree side half-body, 3 front smile, 4 45-degree
    smile, 5 full body. Returns the identity profile and template refs
    (`upload:...`) plus Markdown/share links. Use a template ref as image 1 and
    a style reference as image 2 in generate_image for portraits. Photos may be
    upload refs, local paths, public URLs or data URIs (up to
    ARK_MAX_REF_IMAGES; the vision profile samples at most
    ARK_MAX_VISION_IMAGES of them, while Seedream still receives all).

    Over HTTP this takes 1-3 minutes and returns a job handle; poll
    ark_job_status with wait_seconds=25.
    """
    args = {"images": images, "count": count, "size": size, "model": model}
    handle = jobs.maybe_defer("create_character", create_character_core, args)
    if handle is not None:
        return _job_handle_result(handle, CHARACTER_OUTPUT_SCHEMA)
    return _simple_result(create_character_core(**args), CHARACTER_OUTPUT_SCHEMA)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Check a background job",
        read_only_hint=True,
        open_world_hint=False,
    ),
    output_schema=JOB_OUTPUT_SCHEMA,
)
def ark_job_status(job_id: str, wait_seconds: int = 25) -> ToolResult:
    """Check a background job started by an HTTP tool call.

    Over HTTP, slow calls return {"ok": true, "job_id": ..., "status":
    "running"} in milliseconds. Call this with wait_seconds=25 (the default and
    the cap over HTTP); one long poll is far cheaper than several short ones.
    When status is "ok" the `result` field is the tool's normal output; when
    "error", read `error`/`result`.
    """
    data = _project(jobs.job_status(job_id, wait_seconds), JOB_OUTPUT_SCHEMA)
    return _simple_result(data)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Show an image in chat",
        read_only_hint=True,
        open_world_hint=True,
    ),
    output_schema=SHOW_OUTPUT_SCHEMA,
)
def ark_show_image(image: str, max_dim: int = 1024, mode: str = "markdown") -> ToolResult:
    """Get a Markdown line that makes an image visible in a Markdown chat UI.

    Uploads a chat-sized copy through the configured image host and returns
    `markdown` plus a public `url`. Repeat the Markdown line verbatim in your
    reply (this is the Chatbox/phone path). The returned URL is for Markdown
    display only — do not try to fetch or copy it with workspace/file tools.
    Desktop hosts that render images already receive generated images inline.
    The old base64 image-block mode was removed (Chatbox truncated it); the
    `mode` argument is accepted only for backward compatibility and ignored.

    Args:
        image: Upload ref (`upload:...` from ark_recent_uploads), a local path
            on the server, or an http(s) URL.
        max_dim: Longest side in pixels for the uploaded copy.
        mode: Ignored legacy argument; the tool always returns Markdown.
    """
    try:
        max_dim = max(256, min(int(max_dim or 1024), 2048))
    except (TypeError, ValueError):
        max_dim = 1024

    source_text = (image or "").strip()
    if source_text.startswith(("http://", "https://")):
        data = {
            "ok": True,
            "markdown": f"![image]({source_text})",
            "url": source_text,
            "source": source_text[:200],
            "note": "Repeat the markdown field verbatim in your reply. The URL is for "
                    "Markdown display only; do not try to download it with workspace tools.",
        }
        return _simple_result(data)

    if source_text.startswith(uploads.REF_PREFIX):
        try:
            source_text = uploads.resolve_ref(source_text)
        except ValueError as e:
            return _simple_result(_error_payload("invalid_argument", str(e)))

    try:
        data_bytes, label = media.load_input_image(source_text)
    except Exception as e:  # noqa: BLE001
        return _simple_result(_error_payload("load", f"failed to load image: {e}"))

    host = hosting.describe_config()
    if not host["enabled"]:
        return _simple_result(_error_payload(
            "config",
            "no image host configured, so no public URL is available to embed. "
            "Set ARK_UPLOAD_PROVIDER (e.g. aliyun) or pass an http(s) URL."))

    try:
        payload = media.to_display_jpeg(data_bytes, max_dim=max_dim)
    except Exception as e:  # noqa: BLE001
        return _simple_result(_error_payload("load", f"failed to re-encode image: {e}"))

    tmpdir = tempfile.mkdtemp(prefix="ark_show_")
    tmp_path = os.path.join(tmpdir, "show.jpg")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
        notes = []
        urls, notes = hosting.upload_paths([tmp_path], notes)
    finally:
        try:
            os.remove(tmp_path)
            os.rmdir(tmpdir)
        except OSError:
            pass

    if not urls:
        return _simple_result(_error_payload(
            "api", "upload failed: " + ("; ".join(notes) if notes else "no URL returned")))
    data = {
        "ok": True,
        "markdown": f"![image]({urls[0]})",
        "url": urls[0],
        "source": image[:200] if image else label[:200],
        "bytes": len(payload),
        "note": "Repeat the markdown field verbatim in your reply so the client renders "
                "the picture. The URL is for Markdown display only; do not try to fetch or "
                "copy it with workspace tools.",
    }
    return _simple_result(data)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Upload an image from the client",
        read_only_hint=False,
        destructive_hint=False,
        open_world_hint=False,
    ),
    output_schema=UPLOAD_OUTPUT_SCHEMA,
)
def ark_upload_image(data: str, filename: str = "", upload_id: str = "",
                     index: int = 0, total: int = 1) -> dict:
    """Store an image that exists only on the client so other tools can use it.

    Use this when a phone/remote client cannot reach this server's /upload page.
    For large images, send the same base64 string in slices with the same
    upload_id, increasing index and total=N; split at a multiple of 4 characters.
    Each intermediate reply returns {"ok": true, "pending": true, "received": n};
    the final reply returns {"ok": true, "ref": "upload:..."}. Pass that `ref`
    inside the `images` list of generate_image or inspect_image. A ref is a
    server-side handle, not a filesystem path; do not use it with workspace/file
    tools. A pre-uploaded file is also available via ark_recent_uploads after
    using the browser page.
    """
    result = uploads.handle_mcp_upload(data, filename, upload_id, index, total)
    if isinstance(result, dict) and "path" in result:
        result = dict(result)
        result.pop("path", None)
    return result


@mcp.tool(
    annotations=ToolAnnotations(
        title="List recent uploads",
        read_only_hint=True,
        open_world_hint=False,
    ),
    output_schema=RECENT_OUTPUT_SCHEMA,
)
def ark_recent_uploads(limit: int = 5) -> dict:
    """List recent images uploaded to this server, newest first.

    Use after the user uploads a photo through the browser page. Each entry has
    an opaque server ref such as "upload:input_ab12.jpg"; pass files[0].ref in
    the `images` list of generate_image or inspect_image. These refs are NOT
    filesystem paths and cannot be opened with workspace/file tools; do not try
    to copy them into a workspace.
    """
    files = uploads.recent_uploads_public(limit)
    return {"ok": True, "files": files, "count": len(files),
            "hint": "Pass files[0].ref inside the images list (not a workspace path)." if files
            else "No uploads yet. Open the /upload page in a browser to add one."}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    transport = config.ARK_TRANSPORT
    if transport == "stdio":
        mcp.run(transport="stdio", show_banner=False)
        return

    if transport not in ("http", "streamable-http", "sse"):
        raise SystemExit(
            f"unsupported ARK_TRANSPORT '{transport}' (expected stdio|http|sse)")
    if not config.ARK_MCP_TOKEN:
        raise SystemExit(
            "ARK_MCP_TOKEN is required when serving over HTTP: an unauthenticated "
            "endpoint would let anyone spend your Ark credits.")

    import uvicorn

    from .http_auth import BearerAuthMiddleware

    http_transport = "sse" if transport == "sse" else "http"
    path = "/sse" if http_transport == "sse" else config.ARK_HTTP_PATH
    app_kwargs = {
        "path": path,
        "transport": http_transport,
        "host_origin_protection": config.ARK_ORIGIN_PROTECTION,
    }
    if http_transport == "http":
        app_kwargs["stateless_http"] = True
    app = mcp.http_app(**app_kwargs)
    logger.info("Serving MCP over %s at http://%s:%s%s (bearer auth required)",
                transport, config.ARK_HOST, config.ARK_PORT, path)
    if http_transport != "sse":
        logger.info("Upload page: GET http://%s:%s/upload", config.ARK_HOST, config.ARK_PORT)
    uvicorn.run(BearerAuthMiddleware(app, config.ARK_MCP_TOKEN, config.ARK_UPLOAD_TOKEN),
                host=config.ARK_HOST, port=config.ARK_PORT, log_level="info")


if __name__ == "__main__":
    main()
