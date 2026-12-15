"""ark_show_image tests (Chatbox markdown path and native blocks)."""
import io

from PIL import Image

from ark_image_mcp import server


def _jpeg(tmp_path):
    p = tmp_path / "x.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (1, 2, 3)).save(buf, format="JPEG")
    p.write_bytes(buf.getvalue())
    return p


def test_show_image_url_returns_markdown():
    res = server.ark_show_image("https://example.com/a.jpg")
    assert res.structured_content["ok"] is True
    assert res.structured_content["markdown"] == "![image](https://example.com/a.jpg)"


def test_show_image_local_uploads_when_hosting_enabled(monkeypatch, tmp_path):
    p = _jpeg(tmp_path)
    monkeypatch.setattr(server.hosting, "describe_config",
                        lambda: {"enabled": True, "provider": "aliyun", "ok": True})
    monkeypatch.setattr(server.hosting, "upload_paths",
                        lambda paths, notes: (["https://share/x.jpg"], notes))
    res = server.ark_show_image(str(p))
    assert res.structured_content["ok"] is True
    assert res.structured_content["markdown"] == "![image](https://share/x.jpg)"
    assert res.structured_content["url"] == "https://share/x.jpg"


def test_show_image_without_hosting_is_config_error(monkeypatch, tmp_path):
    p = _jpeg(tmp_path)
    monkeypatch.setattr(server.hosting, "describe_config",
                        lambda: {"enabled": False, "provider": None, "ok": True})
    res = server.ark_show_image(str(p))
    assert res.structured_content["ok"] is False
    assert res.structured_content["error_type"] == "config"


def test_show_image_accepts_upload_ref(tmp_path, monkeypatch):
    p = _jpeg(tmp_path)
    monkeypatch.setattr(server.hosting, "describe_config",
                        lambda: {"enabled": True, "provider": "aliyun", "ok": True})
    monkeypatch.setattr(server.hosting, "upload_paths",
                        lambda paths, notes: (["https://share/ref.jpg"], notes))
    monkeypatch.setattr(server.uploads, "input_dir", lambda: str(tmp_path))
    # Refs are validated server-side and are not treated as filesystem paths.
    res = server.ark_show_image("upload:missing.jpg")
    assert res.structured_content["error_type"] == "invalid_argument"
    res = server.ark_show_image("upload:x.jpg")
    assert res.structured_content["ok"] is True
    assert res.structured_content["markdown"] == "![image](https://share/ref.jpg)"


def test_show_image_mode_argument_is_ignored_for_compatibility():
    res = server.ark_show_image("https://example.com/a.jpg", mode="block")
    assert res.structured_content["ok"] is True
    assert res.structured_content["markdown"] == "![image](https://example.com/a.jpg)"
    assert all(c.type == "text" for c in res.content)


def test_show_image_missing_file():
    res = server.ark_show_image("/definitely/not/here.jpg")
    assert res.structured_content["ok"] is False
    assert res.structured_content["error_type"] == "load"
