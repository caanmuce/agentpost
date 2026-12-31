from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4

JobStatus = Literal["running", "succeeded", "failed", "canceled"]


@dataclass
class AuthJob:
    id: str
    kind: str
    status: JobStatus = "running"
    message: str = "Starting..."
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)


class AuthJobRegistry:
    """Tracks interactive browser/OAuth/installer background jobs outside FastAPI's event loop."""

    def __init__(self, *, default_timeout_seconds: float = 300.0) -> None:
        self._default_timeout = default_timeout_seconds
        self._lock = threading.Lock()
        self._jobs: dict[str, AuthJob] = {}

    def start(
        self,
        kind: str,
        target: Callable[[threading.Event], str | None],
        *,
        timeout_seconds: float | None = None,
    ) -> AuthJob:
        job = AuthJob(id=str(uuid4()), kind=kind, status="running", message="In progress...")
        timeout = timeout_seconds if timeout_seconds is not None else self._default_timeout

        with self._lock:
            self._jobs[job.id] = job

        def _on_timeout() -> None:
            with self._lock:
                if job.status == "running":
                    job.cancel_event.set()
                    job.status = "failed"
                    job.message = f"Timed out after {int(timeout)}s."

        timer = threading.Timer(timeout, _on_timeout)
        timer.daemon = True
        timer.start()

        def _runner() -> None:
            try:
                result_msg = target(job.cancel_event)
                with self._lock:
                    if job.status == "running":
                        if job.cancel_event.is_set():
                            job.status = "canceled"
                            job.message = result_msg or "Canceled."
                        else:
                            job.status = "succeeded"
                            job.message = result_msg or "Completed."
            except Exception as exc:
                with self._lock:
                    if job.status == "running":
                        if job.cancel_event.is_set():
                            job.status = "canceled"
                            job.message = "Canceled."
                        else:
                            job.status = "failed"
                            job.message = str(exc)
            finally:
                timer.cancel()

        worker = threading.Thread(target=_runner, name=f"agentpost-job-{job.id[:8]}", daemon=True)
        worker.start()
        return job

    def get(self, job_id: str) -> AuthJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "running":
                return False
            job.cancel_event.set()
            job.status = "canceled"
            job.message = "Canceled by user."
            return True
