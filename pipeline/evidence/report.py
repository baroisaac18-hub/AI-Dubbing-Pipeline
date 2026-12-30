"""report.py — Verifiable per-job Evidence Report builder and fail-closed verifier.

Binds job_id, source_sha256, config_sha256, per-stage execution records, artifact SHA-256
hashes, schema checks, and optional QC summary into one verifiable JSON document.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.validators import validate as V
from pipeline.validators.input_validator import sha256_file

SCHEMA_VERSION = "1.0"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_stage_evidence(
    stage: str,
    status: str,
    attempts: int,
    duration_sec: float,
    exit_code: int | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    artifact_path: Path | str | None = None,
    schema_ok: bool | None = None,
    error_kind: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    art_path_str: str | None = None
    art_hash: str | None = None
    art_size: int | None = None
    if artifact_path is not None:
        p = Path(artifact_path)
        art_path_str = str(p)
        if p.is_file():
            art_size = p.stat().st_size
            if art_size > 0:
                art_hash = sha256_file(p)
    return {
        "stage": stage,
        "status": status,
        "exit_code": exit_code,
        "attempts": attempts,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_sec": round(max(0.0, duration_sec), 3),
        "artifact_path": art_path_str,
        "artifact_sha256": art_hash,
        "artifact_size_bytes": art_size,
        "schema_ok": schema_ok,
        "error_kind": error_kind,
        "error_message": error_message,
    }


def write_evidence_report(
    out_path: str | Path,
    *,
    job_id: str,
    source_path: str,
    source_sha256: str,
    source_size_bytes: int,
    config_sha256: str,
    overall_verdict: str,
    stages: list[dict[str, Any]],
    reason: str | None = None,
    qc_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    report = {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "source_path": source_path,
        "source_sha256": source_sha256,
        "source_size_bytes": source_size_bytes,
        "config_sha256": config_sha256,
        "overall_verdict": overall_verdict,
        "reason": reason,
        "generated_at": _utc_now_iso(),
        "stages": stages,
        "qc_summary": qc_summary,
    }
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, p)
    return report


def verify_evidence_report(
    report_path: str | Path,
    *,
    expected_source_sha256: str | None = None,
    expected_config_sha256: str | None = None,
    verify_artifacts: bool = True,
) -> tuple[bool, list[str], dict[str, Any] | None]:
    """Fail-closed verifier for evidence_report.json.

    Returns (ok, problems, parsed_report_or_none).
    """
    p = Path(report_path)
    if not p.is_file():
        return False, [f"evidence report missing: {p}"], None
    if p.stat().st_size == 0:
        return False, [f"evidence report is empty: {p}"], None

    try:
        report = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return False, [f"evidence report is invalid JSON: {exc}"], None

    problems = V.validate(report, V.load_schema("evidence.schema.json"))
    if problems:
        return False, problems, report

    if expected_source_sha256 and report["source_sha256"] != expected_source_sha256:
        problems.append(
            f"source_sha256 mismatch: report={report['source_sha256']} expected={expected_source_sha256}"
        )
    if expected_config_sha256 and report["config_sha256"] != expected_config_sha256:
        problems.append(
            f"config_sha256 mismatch: report={report['config_sha256']} expected={expected_config_sha256}"
        )

    stages = report.get("stages") or []
    if report["overall_verdict"] == "PASS":
        if not stages:
            problems.append("overall_verdict is PASS but no stages were recorded")
        for st in stages:
            if st["status"] not in ("PASS", "SKIPPED"):
                problems.append(f"overall_verdict is PASS but stage {st['stage']} has status {st['status']}")
            if st.get("schema_ok") is False:
                problems.append(f"overall_verdict is PASS but stage {st['stage']} failed schema validation")

    if verify_artifacts:
        for st in stages:
            if st["status"] != "PASS":
                continue
            art_path = st.get("artifact_path")
            art_sha = st.get("artifact_sha256")
            if not art_path or not art_sha:
                problems.append(f"stage {st['stage']} passed without artifact path/sha256")
                continue
            ap = Path(art_path)
            if not ap.is_file() or ap.stat().st_size == 0:
                problems.append(f"stage {st['stage']} artifact missing or empty: {ap}")
                continue
            actual_sha = sha256_file(ap)
            if actual_sha != art_sha:
                problems.append(
                    f"stage {st['stage']} artifact tampered: actual={actual_sha} recorded={art_sha}"
                )

    return len(problems) == 0, problems, report
