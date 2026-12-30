"""engine.py — Programmatic Execution Engine connecting all six platform pieces.

Connects Input Validation -> Job Manager -> Stage Runner (with timeout & retries) ->
Schema/Artifact Verification -> Error Recovery -> Verifiable Evidence Report.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import config as C
from pipeline.evidence.report import build_stage_evidence, write_evidence_report
from pipeline.jobs.job_manager import Job, JobManager
from pipeline.orchestration import stages as S
from pipeline.recovery.recovery import RecoveryPolicy, classify_failure
from pipeline.validators import validate as V
from pipeline.validators.input_validator import validate_inputs

ROOT = Path(__file__).resolve().parents[2]

STAGE_ARTIFACTS: dict[str, tuple[str, str]] = {
    "s1": ("work", "01_probe.json"),
    "s2": ("work", "02_ocr.json"),
    "s3": ("work", "03_cards.json"),
    "s4": ("work", "04_lines.json"),
    "s5": ("work", "05_tts/index.json"),
    "s6": ("work", "06_stems/inst.wav"),
    "s7": ("work", "07_mix.wav"),
    "s8": ("output", "final_1080x1920.mp4"),
    "s9": ("output", "qc_report.json"),
}

STAGE_SCHEMAS: dict[str, str] = {
    "s1": "probe.schema.json",
    "s2": "ocr.schema.json",
    "s3": "cards.schema.json",
    "s4": "lines.schema.json",
    "s9": "qc.schema.json",
}


@dataclass
class StageRunOutcome:
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


StageRunner = Callable[[S.Stage, Job, dict[str, str], float], StageRunOutcome]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def artifact_path_for(job: Job, stage_key: str) -> Path:
    bucket, rel = STAGE_ARTIFACTS[stage_key]
    base = Path(job.work_dir) if bucket == "work" else Path(job.output_dir)
    return base / rel


def default_subprocess_runner(
    st: S.Stage,
    job: Job,
    env: dict[str, str],
    timeout_sec: float,
) -> StageRunOutcome:
    mod = ROOT / "skills" / st.skill / st.module
    if not mod.is_file():
        return StageRunOutcome(exit_code=127, stderr=f"missing stage script: {mod}")
    cmd = [sys.executable, str(mod)] + ([job.source_path] if st.needs_src else [])
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        return StageRunOutcome(exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
    except subprocess.TimeoutExpired as exc:
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return StageRunOutcome(exit_code=124, stderr=f"stage timed out after {timeout_sec}s\n{err}", timed_out=True)


@dataclass
class ExecutionResult:
    job: Job
    verdict: str  # PASS | FAIL | BLOCKED | PAUSED | CANCELLED
    exit_code: int
    evidence_report: dict[str, Any]
    reason: str | None = None


class ExecutionEngine:
    def __init__(
        self,
        job_manager: JobManager | None = None,
        cfg: Any = C,
        runner: StageRunner | None = None,
        recovery_policy: RecoveryPolicy | None = None,
        stage_timeout_sec: float = 300.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.job_manager = job_manager or JobManager()
        self.cfg = cfg
        self.runner = runner or default_subprocess_runner
        self.recovery_policy = recovery_policy or RecoveryPolicy()
        self.stage_timeout_sec = stage_timeout_sec
        self.sleep_fn = sleep_fn

    def _env_for_job(self, job: Job) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["DUB_WORK"] = job.work_dir
        env["DUB_OUT"] = job.output_dir
        return env

    def create_validated_job(
        self,
        source_path: str | Path,
        from_stage: str = "s1",
        check_ffprobe: bool = False,
    ) -> tuple[Job | None, Any]:
        validation = validate_inputs(source_path, self.cfg, check_ffprobe=check_ffprobe)
        if not validation.ok:
            return None, validation
        job = self.job_manager.create_job(
            source_path=validation.source_path,
            source_sha256=validation.source_sha256 or "",
            source_size_bytes=validation.source_size_bytes or 0,
            config_sha256=validation.config_sha256 or "",
            from_stage=from_stage,
        )
        return job, validation

    def run_job(
        self,
        job_id: str,
        *,
        from_stage: str | None = None,
        only_stage: str | None = None,
        allow_s4_warn: bool = False,
    ) -> ExecutionResult:
        job = self.job_manager.get_job(job_id)
        if job.status == "CANCELLED":
            report = write_evidence_report(
                job.evidence_report_path,
                job_id=job.job_id,
                source_path=job.source_path,
                source_sha256=job.source_sha256,
                source_size_bytes=job.source_size_bytes,
                config_sha256=job.config_sha256,
                overall_verdict="CANCELLED",
                stages=[],
                reason=job.last_error or "job was cancelled",
            )
            return ExecutionResult(job, "CANCELLED", 3, report, reason=report["reason"])

        if only_stage:
            todo = [S.get(only_stage)]
        else:
            start_key = from_stage or job.next_resume_stage or "s1"
            start_idx = S.KEYS.index(start_key)
            todo = list(S.STAGES[start_idx:])

        job = self.job_manager.transition(job_id, "RUNNING")
        env = self._env_for_job(job)
        prior_by_stage: dict[str, dict[str, Any]] = {}
        ev_path = Path(job.evidence_report_path)
        if ev_path.is_file() and ev_path.stat().st_size > 0 and not only_stage:
            import json
            try:
                old_ev = json.loads(ev_path.read_text(encoding="utf-8"))
                for rec in old_ev.get("stages") or []:
                    if rec.get("status") == "PASS" and rec.get("stage") in S.BY_KEY:
                        if S.KEYS.index(rec["stage"]) < S.KEYS.index(todo[0].key):
                            prior_by_stage[rec["stage"]] = rec
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
        stage_records: list[dict[str, Any]] = [
            prior_by_stage[k] for k in S.KEYS if k in prior_by_stage
        ]
        overall_verdict = "PASS"
        exit_code = 0
        final_reason: str | None = None

        for st in todo:
            # Check for external cancellation between stages.
            current = self.job_manager.get_job(job_id)
            if current.status == "CANCELLED":
                stage_records.append(
                    build_stage_evidence(st.key, "CANCELLED", attempts=1, duration_sec=0.0, error_message="cancelled")
                )
                overall_verdict = "CANCELLED"
                exit_code = 3
                final_reason = current.last_error or "job cancelled"
                job = current
                break

            art_path = artifact_path_for(job, st.key)
            started_at = _utc_now_iso()
            t0 = time.monotonic()
            attempts = 0
            last_outcome: StageRunOutcome | None = None

            while True:
                attempts += 1
                last_outcome = self.runner(st, job, env, self.stage_timeout_sec)
                if last_outcome.exit_code == 0:
                    break
                decision = classify_failure(
                    st.key,
                    last_outcome.exit_code,
                    stderr_text=last_outcome.stderr,
                    timed_out=last_outcome.timed_out,
                )
                if decision.retryable and attempts <= self.recovery_policy.max_retries:
                    delay = self.recovery_policy.compute_backoff(attempts)
                    if delay > 0:
                        self.sleep_fn(delay)
                    continue
                break

            duration = time.monotonic() - t0
            finished_at = _utc_now_iso()
            assert last_outcome is not None

            if last_outcome.exit_code != 0:
                decision = classify_failure(
                    st.key,
                    last_outcome.exit_code,
                    stderr_text=last_outcome.stderr,
                    timed_out=last_outcome.timed_out,
                )
                msg = (last_outcome.stderr or last_outcome.stdout).strip()[:400] or decision.action
                if st.key == "s4" and allow_s4_warn:
                    stage_records.append(
                        build_stage_evidence(
                            st.key,
                            "SKIPPED",
                            attempts=attempts,
                            duration_sec=duration,
                            exit_code=last_outcome.exit_code,
                            started_at=started_at,
                            finished_at=finished_at,
                            error_kind=decision.kind,
                            error_message=f"allowed warning: {msg}",
                        )
                    )
                    job = self.job_manager.record_stage_result(job_id, st.key, "PASS", attempts)
                    continue

                stage_status = "PAUSED" if decision.job_status == "PAUSED" else (
                    "BLOCKED" if decision.job_status == "BLOCKED" else "FAIL"
                )
                stage_records.append(
                    build_stage_evidence(
                        st.key,
                        stage_status,
                        attempts=attempts,
                        duration_sec=duration,
                        exit_code=last_outcome.exit_code,
                        started_at=started_at,
                        finished_at=finished_at,
                        artifact_path=art_path if art_path.exists() else None,
                        error_kind=decision.kind,
                        error_message=msg,
                    )
                )
                job = self.job_manager.record_stage_result(job_id, st.key, stage_status, attempts, error=decision.action)
                job = self.job_manager.transition(job_id, decision.job_status, reason=decision.action)
                overall_verdict = stage_status
                exit_code = 3 if stage_status == "BLOCKED" else (last_outcome.exit_code or 1)
                final_reason = decision.action
                break

            # Exit code 0 is not enough: artifact must exist and be non-empty.
            if not art_path.is_file() or art_path.stat().st_size == 0:
                decision = classify_failure(st.key, 0, artifact_missing=True)
                msg = f"stage exited 0 but artifact missing or empty: {art_path}"
                stage_records.append(
                    build_stage_evidence(
                        st.key,
                        "BLOCKED",
                        attempts=attempts,
                        duration_sec=duration,
                        exit_code=0,
                        started_at=started_at,
                        finished_at=finished_at,
                        artifact_path=art_path,
                        schema_ok=False,
                        error_kind=decision.kind,
                        error_message=msg,
                    )
                )
                job = self.job_manager.record_stage_result(job_id, st.key, "BLOCKED", attempts, error=msg)
                job = self.job_manager.transition(job_id, "BLOCKED", reason=msg)
                overall_verdict = "BLOCKED"
                exit_code = 3
                final_reason = msg
                break

            schema_ok: bool | None = None
            schema_name = STAGE_SCHEMAS.get(st.key)
            if schema_name:
                errs = V.check_file(art_path, schema_name)
                schema_ok = len(errs) == 0
                if errs:
                    decision = classify_failure(st.key, 0, schema_errors=errs)
                    msg = f"schema validation failed for {st.key}: {'; '.join(errs[:5])}"
                    stage_records.append(
                        build_stage_evidence(
                            st.key,
                            "BLOCKED",
                            attempts=attempts,
                            duration_sec=duration,
                            exit_code=0,
                            started_at=started_at,
                            finished_at=finished_at,
                            artifact_path=art_path,
                            schema_ok=False,
                            error_kind=decision.kind,
                            error_message=msg,
                        )
                    )
                    job = self.job_manager.record_stage_result(job_id, st.key, "BLOCKED", attempts, error=msg)
                    job = self.job_manager.transition(job_id, "BLOCKED", reason=msg)
                    overall_verdict = "BLOCKED"
                    exit_code = 3
                    final_reason = msg
                    break

            stage_records.append(
                build_stage_evidence(
                    st.key,
                    "PASS",
                    attempts=attempts,
                    duration_sec=duration,
                    exit_code=0,
                    started_at=started_at,
                    finished_at=finished_at,
                    artifact_path=art_path,
                    schema_ok=schema_ok,
                )
            )
            job = self.job_manager.record_stage_result(job_id, st.key, "PASS", attempts)

        if overall_verdict == "PASS":
            job = self.job_manager.transition(job_id, "COMPLETED")

        qc_summary = None
        qc_path = Path(job.output_dir) / "qc_report.json"
        if qc_path.is_file() and qc_path.stat().st_size > 0:
            import json
            try:
                qc_summary = json.loads(qc_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                qc_summary = None

        report = write_evidence_report(
            job.evidence_report_path,
            job_id=job.job_id,
            source_path=job.source_path,
            source_sha256=job.source_sha256,
            source_size_bytes=job.source_size_bytes,
            config_sha256=job.config_sha256,
            overall_verdict=overall_verdict,
            stages=stage_records,
            reason=final_reason,
            qc_summary=qc_summary,
        )
        return ExecutionResult(job, overall_verdict, exit_code, report, reason=final_reason)

    def resume_job(self, job_id: str, *, allow_s4_warn: bool = False) -> ExecutionResult:
        job = self.job_manager.get_job(job_id)
        if not job.next_resume_stage:
            raise ValueError(f"job {job_id} has no remaining stage to resume")
        return self.run_job(job_id, from_stage=job.next_resume_stage, allow_s4_warn=allow_s4_warn)
