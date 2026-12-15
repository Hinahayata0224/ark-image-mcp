"""Tests for identity templates tool (offline; no API calls for validation paths)."""
import server


def test_identity_presets():
    assert len(server.IDENTITY_TEMPLATE_PRESETS) == 5
    assert server.IDENTITY_TEMPLATE_PRESETS[0][0] == "正面半身像"
    assert "腰部" in server.IDENTITY_TEMPLATE_PRESETS[0][1]
    assert "手臂" in server.IDENTITY_TEMPLATE_PRESETS[0][1]
    assert "四十五度" in server.IDENTITY_TEMPLATE_PRESETS[1][0]


def test_count_validation():
    out = server.ark_generate_identity_templates("x.jpg", count=0)
    assert out["ok"] is False
    assert out["error_type"] == "invalid_argument"
    out2 = server.ark_generate_identity_templates("x.jpg", count=6)
    assert out2["ok"] is False


def test_empty_images():
    out = server.ark_generate_identity_templates("")
    assert out["ok"] is False
    assert out["error_type"] == "invalid_argument"


def test_load_failure():
    out = server.ark_generate_identity_templates(r"Z:\nonexistent\a.jpg,Z:\nonexistent\b.jpg")
    assert out["ok"] is False
    assert out["error_type"] == "load"


def test_vision_images_sampling():
    items = list(range(22))
    sampled = server._sample_images(items, 5)
    assert len(sampled) == 5
    # evenly spread: first, last-ish, and middle represented
    assert sampled[0] == 0
    assert len(set(sampled)) == 5
    # no sampling when under limit
    assert server._sample_images(list(range(3)), 5) == [0, 1, 2]


def test_template_presets_waist_and_arms():
    # presets must include waist-framing and full-arms requirement
    assert "腰部" in server.IDENTITY_TEMPLATE_PRESETS[0][1]
    assert "手臂" in server.IDENTITY_TEMPLATE_PRESETS[0][1]
    assert "四十五度" in server.IDENTITY_TEMPLATE_PRESETS[1][0]


def test_portrait_roles_are_explicit():
    # The prompt must assign image roles: image1 = identity template, image2 = style reference.
    prompt = server._portrait_prompt("身份画像：鹅蛋脸", "微笑")
    assert "图1（身份模板）" in prompt
    assert "图2（风格参考图）" in prompt
    assert "绝不要变成其他任何人的脸" in prompt
    assert "身份画像：鹅蛋脸" in prompt
    assert "额外要求：微笑" in prompt


def test_edit_prompt_passes_intent_and_profile_verbatim():
    prompt = server._edit_prompt("把背景换成海边", num_refs=3, scene_profile="白裙女孩")
    assert "图1 是要编辑的参考图" in prompt
    assert "图2 起" in prompt
    assert "把背景换成海边" in prompt
    assert "白裙女孩" in prompt


def test_revise_prompt_roles():
    prompt = server._revise_prompt("把手指修好", has_reference=True, scene_profile="白裙女孩")
    assert "图1 是上一轮生成的结果" in prompt
    assert "图2 是原始参考照片" in prompt
    assert "把手指修好" in prompt
    assert "白裙女孩" in prompt
