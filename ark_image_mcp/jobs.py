"""In-process background jobs for long HTTP tool calls.

Chatbox/phone clients cut a silent HTTP request after ~40 s, so over HTTP the
slow tools return a job handle immediately and the caller polls
``ark_job_status``. State is in-process (single worker); that is fine for the
intended one-machine setup behind a tunnel.
"""

import threading
import time
import uuid

from . import config
from .config import logger

_JOBS: dict = {}

_JOB_HINT = (
    "Running as a background job: poll ark_job_status(job_id, wait_seconds=25) — one long "
    "poll is cheaper than many short ones — until status is 'ok' or 'error'. Its `result` "
    "field is the tool's normal output."
)


def poll_cap() -> int:
    if config.ARK_TRANSPORT == "stdio":
        return config.ARK_JOB_POLL_MAX_STDIO
    return config.ARK_JOB_POLL_MAX_HTTP


def sweep_jobs(now=None) -> None:
    now = time.time() if now is None else now
    for key, job in list(_JOBS.items()):
        if job["done"] and now - job["updated"] > config.JOB_TTL:
            _JOBS.pop(key, None)
    while len(_JOBS) > config.JOB_MAX:
        done = [k for k, j in _JOBS.items() if j["done"]]
        if not done:
            break
        oldest = min(done, key=lambda k: _JOBS[k]["updated"])
        _JOBS.pop(oldest, None)


def _spawn_job(tool_name: str, fn, kwargs: dict, hint: str = _JOB_HINT) -> dict:
    """Run ``fn(**kwargs)`` on a daemon thread and return the job handle."""
    job_id = uuid.uuid4().hex[:16]
    job = {"id": job_id, "tool": tool_name, "status": "running", "done": False,
           "result": None, "error": None, "started": time.time(), "updated": time.time()}
    _JOBS[job_id] = job

    def _run():
        try:
            result = fn(**kwargs)
            job["result"] = result
            if isinstance(result, dict) and result.get("ok") is False:
                job["error"] = result.get("error") or "tool returned ok=false"
                job["status"] = "error"
            else:
                job["status"] = "ok"
        except Exception as exc:  # noqa: BLE001 - surface the failure on the job
            logger.exception("Background job %s (%s) failed", job_id, tool_name)
            job["error"] = f"{type(exc).__name__}: {exc}"
            job["status"] = "error"
        finally:
            job["done"] = True
            job["updated"] = time.time()

    threading.Thread(target=_run, name=f"ark-job-{job_id}", daemon=True).start()
    logger.info("Started background job %s for %s", job_id, tool_name)
    return {"ok": True, "job_id": job_id, "tool": tool_name, "status": "running", "hint": hint}


def maybe_defer(tool_name: str, fn, kwargs: dict, hint: str = _JOB_HINT):
    """Spawn a background job in HTTP mode; return None under stdio."""
    if config.ARK_TRANSPORT == "stdio":
        return None
    sweep_jobs()
    return _spawn_job(tool_name, fn, kwargs, hint)


def job_status(job_id: str, wait_seconds: int = 25) -> dict:
    job = _JOBS.get((job_id or "").strip())
    if job is None:
        return {"ok": False, "error_type": "invalid_argument",
                "error": f"unknown job_id {job_id!r}; it may have expired "
                         f"({config.JOB_TTL}s after completion)"}

    cap = poll_cap()
    try:
        wait = int(wait_seconds or 0)
    except (TypeError, ValueError):
        wait = 0
    wait = max(0, min(wait, cap))
    deadline = time.time() + wait
    while not job["done"] and time.time() < deadline:
        time.sleep(0.25)

    if not job["done"]:
        return {"ok": True, "job_id": job_id, "status": "running", "tool": job["tool"],
                "elapsed": round(time.time() - job["started"], 1),
                "hint": f"Not finished yet. Call ark_job_status again with "
                        f"wait_seconds={cap} — short polls are expected."}

    sweep_jobs()
    elapsed = round(job["updated"] - job["started"], 1)
    if job["status"] == "ok":
        return {"ok": True, "job_id": job_id, "status": "ok", "tool": job["tool"],
                "result": job["result"], "elapsed": elapsed}
    return {"ok": True, "job_id": job_id, "status": "error", "tool": job["tool"],
            "result": job["result"], "error": job["error"], "elapsed": elapsed}
