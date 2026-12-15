"""Background job tests (HTTP Chatbox timeout workaround)."""
import asyncio
import time

from fastmcp import Client

from ark_image_mcp import ark_api, config, jobs, server


def _wait(job_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = jobs.job_status(job_id, 0)
        if out.get("status") != "running":
            return out
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_no_defer_under_stdio(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "stdio")
    handle = jobs.maybe_defer("generate_image", lambda: {"ok": True}, {})
    assert handle is None


def test_defer_under_http_returns_handle_and_result(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    handle = jobs.maybe_defer("generate_image",
                              lambda value: {"ok": True, "echo": value}, {"value": 42})
    assert handle["ok"] is True
    assert handle["status"] == "running"
    assert handle["job_id"] and handle["tool"] == "generate_image"
    final = _wait(handle["job_id"])
    assert final["status"] == "ok"
    assert final["result"]["echo"] == 42


def test_job_exception_is_reported(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")

    def boom(**kw):
        raise RuntimeError("model exploded")

    handle = jobs.maybe_defer("generate_image", boom, {})
    final = _wait(handle["job_id"])
    assert final["status"] == "error"
    assert "model exploded" in final["error"]


def test_job_tool_error_marks_status_error(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    handle = jobs.maybe_defer(
        "generate_image", lambda: {"ok": False, "error_type": "api", "error": "bad"}, {})
    final = _wait(handle["job_id"])
    assert final["status"] == "error"
    assert final["error"] == "bad"
    assert final["result"]["ok"] is False


def test_unknown_job_is_reported():
    out = jobs.job_status("does-not-exist")
    assert out["ok"] is False
    assert out["error_type"] == "invalid_argument"
    assert "unknown job_id" in out["error"]


def test_poll_caps(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    assert jobs.poll_cap() == config.ARK_JOB_POLL_MAX_HTTP
    assert jobs.poll_cap() >= 20
    monkeypatch.setattr(config, "ARK_TRANSPORT", "stdio")
    assert jobs.poll_cap() == config.ARK_JOB_POLL_MAX_STDIO


def test_wait_seconds_is_capped(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    monkeypatch.setattr(config, "ARK_JOB_POLL_MAX_HTTP", 1)
    jobs._JOBS["slow"] = {"id": "slow", "tool": "spare", "status": "running",
                          "done": False, "result": None, "error": None,
                          "started": time.time(), "updated": time.time()}
    started = time.time()
    out = jobs.job_status("slow", 40)
    assert time.time() - started < 5
    assert out["status"] == "running"
    assert "wait_seconds=1" in out["hint"]


def test_sweep_expired_and_bounded(monkeypatch):
    monkeypatch.setattr(config, "JOB_MAX", 2)
    jobs._JOBS.clear()
    jobs._JOBS["old"] = {"id": "old", "tool": "t", "status": "ok", "done": True,
                         "result": {}, "error": None, "started": 0,
                         "updated": time.time() - config.JOB_TTL - 10}
    jobs.sweep_jobs()
    assert "old" not in jobs._JOBS
    for i in range(5):
        jobs._JOBS[f"done{i}"] = {"id": f"d{i}", "tool": "t", "status": "ok",
                                  "done": True, "result": {}, "error": None,
                                  "started": 0, "updated": time.time() + i}
    jobs.sweep_jobs()
    assert len(jobs._JOBS) <= 2
    jobs._JOBS.clear()


def test_mcp_http_auto_defer_and_poll(monkeypatch):
    monkeypatch.setattr(config, "ARK_TRANSPORT", "http")
    monkeypatch.setattr(ark_api, "generate_images",
                        lambda payload, output_dir, notes=None, extra_info=None:
                        {"ok": True, "files": [], "prompt": payload["prompt"]})

    async def run():
        async with Client(server.mcp) as client:
            res = await client.call_tool("generate_image", {"prompt": "a cat"})
            handle = res.structured_content
            assert handle["ok"] is True
            assert handle["status"] == "running" and handle["job_id"]
            for _ in range(100):
                poll = await client.call_tool(
                    "ark_job_status", {"job_id": handle["job_id"], "wait_seconds": 1})
                body = poll.structured_content
                if body["status"] != "running":
                    return body
                await asyncio.sleep(0.05)
            raise AssertionError("job did not finish")

    final = asyncio.run(run())
    assert final["status"] == "ok"
    assert final["result"]["ok"] is True
    assert final["result"]["prompt"] == "a cat"


def test_instructions_describe_http_job_workflow():
    text = server.mcp.instructions
    assert "ark_job_status" in text
    assert "job_id" in text
    assert "SLOW CALLS OVER HTTP" in text
    assert "status is 'ok' or 'error'" in text
