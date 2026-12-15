"""Volcano Ark API client: Seedream image generation and vision chat."""

import threading
import time

import requests

from . import config, hosting, media
from .config import logger

# Concurrent MCP tool calls are allowed; this keeps Ark requests below the
# upstream rate limit without making the model serialize its calls.
_API_SEMAPHORE = threading.BoundedSemaphore(max(1, int(config.ARK_API_CONCURRENCY)))


def _headers() -> dict:
    return {"Content-Type": "application/json", "Authorization": f"Bearer {config.ARK_API_KEY}"}


def _post_with_retry(url: str, headers: dict, json_body: dict, timeout: int) -> requests.Response:
    """POST with exponential backoff on connection errors and 429/5xx responses."""
    backoff = [2, 4, 8]
    last_exc = None
    resp = None
    for attempt in range(len(backoff) + 1):
        try:
            with _API_SEMAPHORE:
                resp = requests.post(url, headers=headers, json=json_body, timeout=timeout)
        except requests.exceptions.RequestException as e:
            last_exc = e
            resp = None
            logger.warning("Request attempt %d/%d failed: %s", attempt + 1, len(backoff) + 1, e)
        else:
            if resp.status_code != 429 and not (500 <= resp.status_code < 600):
                return resp
            last_exc = None
            logger.warning(
                "Request attempt %d/%d got HTTP %s, backing off",
                attempt + 1, len(backoff) + 1, resp.status_code,
            )
        if attempt < len(backoff):
            delay = backoff[attempt]
            if resp is not None and resp.status_code == 429:
                try:
                    retry_after = float(resp.headers.get("Retry-After", ""))
                    delay = max(delay, min(60.0, retry_after))
                except (TypeError, ValueError):
                    pass
            time.sleep(delay)
    if last_exc is not None:
        raise last_exc
    return resp


def chat_with_images(user_text: str, image_uris: list, max_tokens: int = 1600,
                     timeout: int = 300) -> str:
    """Call the multimodal vision model with text and one or more images.

    Retries once on timeout / 429 because the vision service occasionally fails.
    """
    body = {
        "model": config.ARK_VISION_MODEL,
        "messages": [{
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": u}} for u in image_uris]
                     + [{"type": "text", "text": user_text}],
        }],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }
    last_exc = None
    for attempt in range(2):
        try:
            with _API_SEMAPHORE:
                resp = requests.post(f"{config.ARK_API_BASE}/chat/completions",
                                     headers=_headers(), json=body, timeout=(30, timeout))
        except requests.exceptions.RequestException as e:
            last_exc = e
            if attempt == 0:
                time.sleep(3)
                continue
            raise
        if resp.status_code == 429 and attempt == 0:
            time.sleep(5)
            continue
        try:
            resp.raise_for_status()
        except requests.exceptions.HTTPError as e:
            last_exc = e
            if attempt == 0 and 500 <= getattr(resp, "status_code", 0) < 600:
                time.sleep(3)
                continue
            raise
        payload = resp.json()
        content = payload["choices"][0]["message"]["content"]
        return content if isinstance(content, str) else str(content or "")
    raise last_exc if last_exc is not None else RuntimeError("vision chat failed after retries")


def generate_images(payload: dict, output_dir: str, notes=None,
                    extra_info=None) -> dict:
    """Call the Seedream generations API, save results, return a compact result.

    All result fields are optional except `ok`; absent values are omitted so the
    response stays small. Errors are reported as ``{"ok": false, ...}``.
    """
    notes = list(notes or [])
    try:
        resp = _post_with_retry(
            f"{config.ARK_API_BASE}/images/generations",
            headers=_headers(),
            json_body=payload,
            timeout=config.ARK_TIMEOUT,
        )
        resp.raise_for_status()
        result = resp.json()
    except requests.exceptions.RequestException as e:
        detail = e.response.text if e.response is not None else str(e)
        logger.error("Image generation API request failed: %s", detail[:2000])
        return {"ok": False, "error_type": "api", "error": detail[:2000]}

    data_list = result.get("data", [])
    if not data_list:
        out = {"ok": False, "error_type": "api", "error": "the API returned no images"}
        if result.get("usage"):
            out["usage"] = result["usage"]
        return out

    local_paths = []
    urls = []
    errors = []
    for i, item in enumerate(data_list):
        url = item.get("url", "")
        if url:
            try:
                local_paths.append(media.download_image(url, output_dir))
            except Exception as e:  # noqa: BLE001 - keep the URL reachable
                errors.append(f"Image {i} download failed: {e}")
                urls.append(url)
            continue
        b64 = item.get("b64_json", "")
        if b64:
            try:
                local_paths.append(media.save_b64_data(b64, output_dir))
            except Exception as e:  # noqa: BLE001
                errors.append(f"Image {i} base64 decode failed: {e}")
            continue
        errors.append(f"Image {i} has neither url nor b64_json")

    info = {"files": local_paths}
    if result.get("model"):
        info["model"] = result["model"]
    if result.get("created") is not None:
        info["created"] = result["created"]
    if result.get("usage"):
        info["usage"] = result["usage"]
    if urls:
        info["urls"] = urls

    # Optional image hosting (Chatbox/phone rendering). Disabled unless configured.
    host = hosting.describe_config()
    if host["enabled"] and local_paths:
        share_urls, notes = hosting.upload_paths(local_paths, notes)
        if share_urls:
            info["share_urls"] = share_urls
            info["markdown"] = [f"![image]({u})" for u in share_urls]
        info["hosting"] = {"provider": host["provider"]}
    elif host["enabled"]:
        info["hosting"] = {"provider": host["provider"], "detail": "no local files to upload"}

    if notes:
        info["notes"] = notes
    if errors:
        info["errors"] = errors
    if extra_info:
        for key, value in extra_info.items():
            if value is not None:
                info[key] = value
    return {"ok": True, **info}
