"""Ark API client tests with mocked HTTP (offline)."""
import base64
import io
import json

import pytest
from PIL import Image
import requests

from ark_image_mcp import ark_api, config, media


class _FakeResp:
    def __init__(self, json_body, status=200):
        self._json = json_body
        self.status_code = status
        self.text = json.dumps(json_body)

    def raise_for_status(self):
        if self.status_code >= 400:
            exc = requests.exceptions.HTTPError(f"HTTP {self.status_code}")
            exc.response = self
            raise exc

    def json(self):
        return self._json


def _png_bytes(size=(100, 80)):
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 200, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _img_resp(png):
    class R:
        content = png
        headers = {"Content-Type": "image/png"}

        def raise_for_status(self):
            pass
    return R()


def test_generate_images_url_download(monkeypatch, tmp_path):
    png = _png_bytes()
    calls = {"n": 0}

    def fake_post(*a, **k):
        calls["n"] += 1
        return _FakeResp({"model": "m", "created": 1,
                          "data": [{"url": "https://img/x.png"}],
                          "usage": {"generated_images": 1}})

    monkeypatch.setattr(ark_api.requests, "post", fake_post)
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: _img_resp(png))
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, str(tmp_path),
                                  extra_info={"prompt": "x"})
    assert out["ok"] is True
    assert len(out["files"]) == 1
    assert out["files"][0].endswith(".png")
    assert out["usage"]["generated_images"] == 1
    assert out["model"] == "m"
    assert out["prompt"] == "x"
    assert "urls" not in out and "notes" not in out and "errors" not in out
    assert calls["n"] == 1


def test_generate_images_b64_json(monkeypatch, tmp_path):
    b64 = base64.b64encode(_png_bytes()).decode()
    monkeypatch.setattr(ark_api.requests, "post",
                        lambda *a, **k: _FakeResp({"model": "m", "data": [{"b64_json": b64}]}))
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, str(tmp_path))
    assert out["ok"] is True
    assert out["files"][0].endswith(".png")


def test_generate_images_api_error_is_compact(monkeypatch):
    def fake_post(*a, **k):
        raise requests.exceptions.HTTPError("bad")

    # raise_for_status path needs a response with text
    def fake_post2(*a, **k):
        return _FakeResp({"error": "boom"}, status=400)

    monkeypatch.setattr(ark_api.requests, "post", fake_post2)
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, ".")
    assert out == {"ok": False, "error_type": "api", "error": '{"error": "boom"}'}


def test_generate_images_empty_data(monkeypatch):
    monkeypatch.setattr(ark_api.requests, "post", lambda *a, **k: _FakeResp({"data": []}))
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, ".")
    assert out["ok"] is False
    assert out["error_type"] == "api"
    assert "no images" in out["error"]


def test_generate_images_download_failure_keeps_url(monkeypatch, tmp_path):
    monkeypatch.setattr(ark_api.requests, "post",
                        lambda *a, **k: _FakeResp({"data": [{"url": "https://img/x.png"}]}))

    def fake_get(*a, **k):
        raise requests.exceptions.ConnectionError("dns fail")

    monkeypatch.setattr(media.requests, "get", fake_get)
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, str(tmp_path))
    assert out["ok"] is True
    assert out["files"] == []
    assert out["urls"] == ["https://img/x.png"]
    assert out["errors"]


def test_generate_images_retries_on_5xx(monkeypatch, tmp_path):
    png = _png_bytes()
    calls = {"n": 0}

    def fake_post(*a, **k):
        calls["n"] += 1
        if calls["n"] < 2:
            return _FakeResp({"error": "unavailable"}, status=503)
        return _FakeResp({"data": [{"url": "https://img/x.png"}]})

    monkeypatch.setattr(ark_api.requests, "post", fake_post)
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: _img_resp(png))
    monkeypatch.setattr(ark_api.time, "sleep", lambda s: None)
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, str(tmp_path))
    assert out["ok"] is True
    assert calls["n"] == 2


def test_hosting_adds_markdown_and_share_urls(monkeypatch, tmp_path):
    png = _png_bytes()
    monkeypatch.setattr(ark_api.requests, "post",
                        lambda *a, **k: _FakeResp({"model": "m", "data": [{"url": "https://img/x.png"}]}))
    monkeypatch.setattr(media.requests, "get", lambda *a, **k: _img_resp(png))
    monkeypatch.setattr(ark_api.hosting, "describe_config",
                        lambda: {"enabled": True, "provider": "aliyun", "ok": True})
    monkeypatch.setattr(ark_api.hosting, "upload_paths",
                        lambda paths, notes: (["https://share/a.png"], notes))
    out = ark_api.generate_images({"model": "m", "prompt": "x"}, str(tmp_path))
    assert out["share_urls"] == ["https://share/a.png"]
    assert out["markdown"] == ["![image](https://share/a.png)"]
    assert out["hosting"] == {"provider": "aliyun"}


def test_chat_with_images_sends_images_and_text(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return _FakeResp({"choices": [{"message": {"content": "it is a cat"}}]})

    monkeypatch.setattr(ark_api.requests, "post", fake_post)
    ans = ark_api.chat_with_images("what is it?",
                                   ["data:image/jpeg;base64,AAA"], max_tokens=333)
    assert ans == "it is a cat"
    assert seen["url"].endswith("/chat/completions")
    assert seen["body"]["model"] == config.ARK_VISION_MODEL
    assert seen["body"]["max_tokens"] == 333
    content = seen["body"]["messages"][0]["content"]
    assert content[0]["type"] == "image_url"
    assert content[-1]["text"] == "what is it?"


def test_chat_with_images_retries_once_on_429(monkeypatch):
    calls = {"n": 0}

    def fake_post(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResp({"error": "rate"}, status=429)
        return _FakeResp({"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(ark_api.requests, "post", fake_post)
    monkeypatch.setattr(ark_api.time, "sleep", lambda s: None)
    assert ark_api.chat_with_images("q", ["data:image/jpeg;base64,AAA"]) == "ok"
    assert calls["n"] == 2
