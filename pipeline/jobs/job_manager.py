"""job_manager.py — Persistent, isolated job lifecycle management.

Each job gets its own workspace directory (<jobs_dir>/<job_id>/{work,output}),
an atomic job.json state file, and explicit state-transition guards.
"""
from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.orchestration import stages as S

VALID_STATUSES = (
    "PENDING",
    "RUNNING",
    "PAUSED",
    "COMPLETED",
    "FAILED",
    "BLOCKED",
    "CANCELLED",
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"RUNNING", "CANCELLED"},
    "RUNNING": {"COMPLETED", "FAILED", "BLOCKED", "PAUSED", "CANCELLED"},
    "PAUSED": {"RUNNING", "CANCELLED"},
    "FAILED": {"RUNNING", "CANCELLED"},
    "BLOCKED": {"RUNNING", "CANCELLED"},
    "COMPLETED": {"RUNNING"},  # explicit re-run from a chosen stage
    "CANCELLED": set(),
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


@dataclass
class Job:
    job_id: str
    status: str
    source_path: str
    source_sha256: str
    source_size_bytes: int
    config_sha256: str
    work_dir: str
    output_dir: str
    evidence_report_path: str
    created_at: str
    updated_at: str
    current_stage: str | None = None
    next_resume_stage: str | None = "s1"
    completed_stages: list[str] = field(default_factory=list)
    failed_stage: str | None = None
    last_error: str | None = None
    attempts_by_stage: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        return cls(
            job_id=data["job_id"],
            status=data["status"],
            source_path=data["source_path"],
            source_sha256=data["source_sha256"],
            source_size_bytes=int(data["source_size_bytes"]),
            config_sha256=data["config_sha256"],
            work_dir=data["work_dir"],
            output_dir=data["output_dir"],
            evidence_report_path=data["evidence_report_path"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            current_stage=data.get("current_stage"),
            next_resume_stage=data.get("next_resume_stage"),
            completed_stages=list(data.get("completed_stages") or []),
            failed_stage=data.get("failed_stage"),
            last_error=data.get("last_error"),
            attempts_by_stage=dict(data.get("attempts_by_stage") or {}),
        )


class JobStateError(RuntimeError):
    """Raised on invalid job state transition or missing job."""


class JobManager:
    def __init__(self, jobs_dir: str | Path | None = None) -> None:
        if jobs_dir is None:
            import config as C
            default_root = Path(os.environ.get("DUB_JOBS_DIR", C.ROOT / "jobs"))
            self.jobs_dir = default_root
        else:
            self.jobs_dir = Path(jobs_dir)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def _job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def _job_file(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _save(self, job: Job) -> Job:
        job.updated_at = utc_now_iso()
        _atomic_write_json(self._job_file(job.job_id), job.to_dict())
        return job

    def create_job(
        self,
        source_path: str,
        source_sha256: str,
        source_size_bytes: int,
        config_sha256: str,
        from_stage: str = "s1",
    ) -> Job:
        if from_stage not in S.BY_KEY:
            raise ValueError(f"unknown start stage: {from_stage}")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        job_id = f"dub-{stamp}-{secrets.token_hex(4)}"
        jdir = self._job_dir(job_id)
        work_dir = jdir / "work"
        out_dir = jdir / "output"
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        now = utc_now_iso()
        job = Job(
            job_id=job_id,
            status="PENDING",
            source_path=source_path,
            source_sha256=source_sha256,
            source_size_bytes=source_size_bytes,
            config_sha256=config_sha256,
            work_dir=str(work_dir),
            output_dir=str(out_dir),
            evidence_report_path=str(out_dir / "evidence_report.json"),
            created_at=now,
            updated_at=now,
            next_resume_stage=from_stage,
        )
        return self._save(job)

    def get_job(self, job_id: str) -> Job:
        jf = self._job_file(job_id)
        if not jf.is_file():
            raise JobStateError(f"job not found: {job_id}")
        return Job.from_dict(json.loads(jf.read_text(encoding="utf-8")))

    def list_jobs(self, status: str | None = None) -> list[Job]:
        if status is not None and status not in VALID_STATUSES:
            raise ValueError(f"invalid status filter: {status}")
        jobs: list[Job] = []
        for jf in sorted(self.jobs_dir.glob("*/job.json")):
            job = Job.from_dict(json.loads(jf.read_text(encoding="utf-8")))
            if status is None or job.status == status:
                jobs.append(job)
        return jobs

    def transition(self, job_id: str, new_status: str, reason: str | None = None) -> Job:
        if new_status not in VALID_STATUSES:
            raise JobStateError(f"invalid target status: {new_status}")
        job = self.get_job(job_id)
        allowed = ALLOWED_TRANSITIONS.get(job.status, set())
        if new_status not in allowed:
            raise JobStateError(f"cannot transition job {job_id} from {job.status} to {new_status}")
        job.status = new_status
        if reason is not None:
            job.last_error = reason
        return self._save(job)

    def record_stage_result(
        self,
        job_id: str,
        stage_key: str,
        status: str,
        attempts: int,
        error: str | None = None,
    ) -> Job:
        job = self.get_job(job_id)
        job.current_stage = stage_key
        job.attempts_by_stage[stage_key] = job.attempts_by_stage.get(stage_key, 0) + attempts
        if status == "PASS":
            if stage_key not in job.completed_stages:
                job.completed_stages.append(stage_key)
            idx = S.KEYS.index(stage_key)
            job.next_resume_stage = S.KEYS[idx + 1] if idx + 1 < len(S.KEYS) else None
            job.failed_stage = None
            job.last_error = None
        else:
            job.failed_stage = stage_key
            job.next_resume_stage = stage_key
            job.last_error = error
        return self._save(job)

    def cancel_job(self, job_id: str, reason: str = "cancelled by user") -> Job:
        job = self.get_job(job_id)
        if job.status == "CANCELLED":
            return job
        if job.status == "COMPLETED":
            raise JobStateError(f"cannot cancel completed job: {job_id}")
        job.status = "CANCELLED"
        job.last_error = reason
        return self._save(job)
