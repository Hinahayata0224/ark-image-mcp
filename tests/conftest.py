"""Shared fixtures for offline tests (no real API calls)."""
import os
import sys

import pytest

# Make the package importable without installing it.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("ARK_API_KEY", "test-key-placeholder")
os.environ.setdefault("ARK_TRANSPORT", "stdio")

_HOSTING_ENV = [
    "ARK_UPLOAD_PROVIDER", "ARK_CLOUDINARY_PRESET", "ARK_CLOUDINARY_CLOUD",
    "ARK_SMMS_TOKEN", "ARK_OSS_ACCESS_KEY_ID", "ARK_OSS_ACCESS_KEY_SECRET",
    "ARK_OSS_BUCKET", "ARK_OSS_ENDPOINT", "ARK_OSS_PREFIX", "ARK_OSS_URL_TTL",
]

# Non-routable placeholder so an accidentally unmocked call fails fast instead
# of reaching the real Ark API.
_OFFLINE_API_BASE = "http://127.0.0.1:9/api/v3"


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch):
    from ark_image_mcp import config, jobs, uploads

    monkeypatch.setattr(config, "ARK_API_KEY", "test-key-placeholder")
    monkeypatch.setattr(config, "ARK_API_BASE", _OFFLINE_API_BASE)
    monkeypatch.setattr(config, "ARK_TRANSPORT", "stdio")
    monkeypatch.setattr(config, "ARK_OUTPUT_DIR", "")
    monkeypatch.setattr(config, "ARK_INLINE_IMAGES", True)
    for name in _HOSTING_ENV:
        monkeypatch.delenv(name, raising=False)
    jobs._JOBS.clear()
    uploads._PENDING_UPLOADS.clear()
    yield
    jobs._JOBS.clear()
    uploads._PENDING_UPLOADS.clear()
