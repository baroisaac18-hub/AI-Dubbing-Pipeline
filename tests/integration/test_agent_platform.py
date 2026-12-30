"""Offline tests covering all six agent-platform components:
1. Tool Contract (pipeline/contracts/tool_contract.py)
2. Input Validation (pipeline/validators/input_validator.py)
3. Job Manager (pipeline/jobs/job_manager.py)
4. Execution Engine (pipeline/orchestration/engine.py)
5. Evidence Report (pipeline/evidence/report.py)
6. Error Recovery (pipeline/recovery/recovery.py)
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import config as C  # noqa: E402
from pipeline.contracts import (  # noqa: E402
    TOOLS_BY_NAME,
    export_openai_tools,
    validate_tool_call,
)
from pipeline.evidence import verify_evidence_report  # noqa: E402
from pipeline.jobs import JobManager, JobStateError  # noqa: E402
from pipeline.orchestration.engine import (  # noqa: E402
    ExecutionEngine,
    StageRunOutcome,
    artifact_path_for,
)
from pipeline.recovery import RecoveryPolicy, classify_failure  # noqa: E402
from pipeline.validators import validate as V  # noqa: E402
from pipeline.validators.input_validator import validate_inputs  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))


def _valid_stage_payload(stage_key: str, source_sha: str) -> str:
    if stage_key == "s1":
        return json.dumps({
            "src": "source.mp4",
            "source_sha256": source_sha,
            "source_size_bytes": 128,
            "duration": 5.0,
            "video": {"codec": "h264", "width": 1080, "height": 1920, "fps": 30.0, "pix_fmt": "yuv420p"},
            "audio": {"codec": "aac", "sample_rate": 48000, "channels": 2},
            "is_target_size": True,
        })
    if stage_key == "s2":
        return json.dumps([{"start": 0.0, "end": 1.0, "text": "你好", "score": 0.9}])
    if stage_key == "s3":
        return json.dumps({
            "stats": {"count": 1, "total_text_chars": 2, "total_speech_sec": 1.0, "avg_dur": 1.0},
            "cards": [{"id": "C001", "start": 0.0, "end": 1.0, "dur": 1.0, "text": "你好"}],
        })
    if stage_key == "s4":
        return json.dumps([{
            "id": "C001", "start": 0.0, "end": 1.0, "dur": 1.0,
            "zh": "你好", "ar": "مرحبا", "dubtable": True,
            "ratio": 2.5, "ratio_ok": True, "ready": True,
            "src_lang": "zh", "tgt_lang": "ar", "dir": "rtl", "trans_source": "supplied",
        }])
    if stage_key == "s9":
        return json.dumps({
            "identity": {
                "source_sha256": source_sha,
                "config_sha256": "c" * 64,
                "generated_at": "2026-12-30T20:00:00Z",
                "versions": {"python": "3.12", "ffmpeg": "unavailable", "tesseract": "unavailable"},
            },
            "overall": "PASS",
            "gates": [{"name": "G01_exists", "value": 1, "threshold": ">=0.1", "pass": True}],
        })
    return "artifact-bytes"


def test_tool_contract() -> None:
    print("\n[platform] 1 Tool Contract")
    exported = export_openai_tools()
    errs = V.validate(exported, V.load_schema("tool_contract.schema.json"))
    check("exported OpenAI tools pass schema", not errs, str(errs))
    check("contains core lifecycle tools", {
        "dub_validate_inputs", "dub_create_job", "dub_get_job",
        "dub_list_jobs", "dub_run_job", "dub_resume_job",
        "dub_cancel_job", "dub_get_evidence",
    }.issubset(TOOLS_BY_NAME))
    ok, msg = validate_tool_call("dub_create_job", {"source_path": "video.mp4"})
    check("valid call accepted", ok and msg == "ok", msg)
    ok, msg = validate_tool_call("run_shell", {})
    check("unregistered tool refused by name", not ok and msg.startswith("refused_unregistered"), msg)
    ok, msg = validate_tool_call("dub_create_job", {"source_path": "   "})
    check("empty required string refused", not ok and msg.startswith("refused_shape"), msg)
    ok, msg = validate_tool_call("dub_create_job", {"source_path": "v.mp4", "extra": 1})
    check("unknown argument refused", not ok and msg.startswith("refused_shape"), msg)
    ok, msg = validate_tool_call("dub_run_job", {"job_id": "j1", "from_stage": "s99"})
    check("invalid enum refused", not ok and msg.startswith("refused_enum"), msg)
    ok, msg = validate_tool_call("dub_get_evidence", {"job_id": "j1", "verify_artifacts": "yes"})
    check("wrong argument type refused", not ok and msg.startswith("refused_type"), msg)


def test_input_validation(tmp: Path) -> Path:
    print("\n[platform] 2 Input Validation")
    missing = validate_inputs(tmp / "nope.mp4", C)
    check("missing source file is BLOCKED (exit 3)", not missing.ok and missing.status == "BLOCKED" and missing.exit_code == 3)

    empty = tmp / "empty.mp4"
    empty.write_bytes(b"")
    res_empty = validate_inputs(empty, C)
    check("empty source file fails (exit 1)", not res_empty.ok and res_empty.exit_code == 1)

    bad_ext = tmp / "notes.txt"
    bad_ext.write_text("not video", encoding="utf-8")
    res_ext = validate_inputs(bad_ext, C)
    check("unsupported extension fails", not res_ext.ok and any("extension" in e for e in res_ext.errors), str(res_ext.errors))

    good = tmp / "sample.mp4"
    good.write_bytes(b"fake-mp4-payload-for-offline-test")
    res_ok = validate_inputs(good, C, check_ffprobe=False)
    check("valid file + config passes with hashes", res_ok.ok and len(res_ok.source_sha256 or "") == 64 and len(res_ok.config_sha256 or "") == 64)

    bad_cfg = {
        "LANG": {"source": "", "target": "ar"},
        "VIDEO": {"target_w": 0, "target_h": 1920, "fps": 30},
        "OCR": {"fps": 2.0, "y0": 1500, "y1": 1000, "min_score": 1.5, "min_dur_sec": 0.3},
        "LINES": {"ratio_min": 1.0, "ratio_max": None, "translation": {"mode": "magic", "timeout_sec": 0, "batch_size": 0}},
        "ENCODE": {"crf": 99},
    }
    res_cfg = validate_inputs(good, bad_cfg)
    check("invalid config rejected with multiple errors", not res_cfg.ok and len(res_cfg.errors) >= 6, str(res_cfg.errors))
    return good


def test_job_manager_and_recovery(tmp: Path, src: Path) -> None:
    print("\n[platform] 3 Job Manager & Error Recovery")
    jm = JobManager(tmp / "jobs")
    j1 = jm.create_job(str(src), "a" * 64, 32, "b" * 64)
    j2 = jm.create_job(str(src), "a" * 64, 32, "b" * 64)
    check("two jobs have unique ids and isolated work dirs", j1.job_id != j2.job_id and j1.work_dir != j2.work_dir)
    check("list_jobs finds both PENDING jobs", len(jm.list_jobs("PENDING")) == 2)

    jm.cancel_job(j2.job_id, "test cancel")
    check("cancelled job status persisted", jm.get_job(j2.job_id).status == "CANCELLED")
    try:
        jm.transition(j2.job_id, "RUNNING")
        check("cancelled job cannot transition to RUNNING", False)
    except JobStateError:
        check("cancelled job cannot transition to RUNNING", True)

    policy = RecoveryPolicy(max_retries=3, base_backoff_sec=0.5, max_backoff_sec=1.5, backoff_multiplier=2.0)
    check("backoff grows and caps", policy.compute_backoff(1) == 0.5 and policy.compute_backoff(2) == 1.0 and policy.compute_backoff(4) == 1.5)
    check("timeout classified as TRANSIENT retryable", classify_failure("s6", 124, timed_out=True).kind == "TRANSIENT")
    check("s4 exit 1 classified as USER_ACTION PAUSED", classify_failure("s4", 1).job_status == "PAUSED")
    check("missing artifact classified as BLOCKED", classify_failure("s2", 0, artifact_missing=True).job_status == "BLOCKED")
    check("exit 1 on s2 classified as FATAL", classify_failure("s2", 1, "boom").kind == "FATAL")


def test_engine_retry_resume_and_evidence(tmp: Path, src: Path) -> None:
    print("\n[platform] 4 Execution Engine + Evidence Report + Resume")
    jm = JobManager(tmp / "engine_jobs")
    call_counts: dict[str, int] = {}
    sleeps: list[float] = []
    fail_s4_once = {"flag": True}

    def fake_runner(st, job, env, timeout_sec):
        call_counts[st.key] = call_counts.get(st.key, 0) + 1
        # Simulate transient failure once on s2 -> engine should auto-retry and succeed.
        if st.key == "s2" and call_counts["s2"] == 1:
            return StageRunOutcome(exit_code=1, stderr="HTTP 503 temporarily unavailable")
        # Simulate user-action pause on s4 first time -> engine pauses with next_resume_stage=s4.
        if st.key == "s4" and fail_s4_once["flag"]:
            fail_s4_once["flag"] = False
            return StageRunOutcome(exit_code=1, stderr="missing translations")
        art = artifact_path_for(job, st.key)
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_text(_valid_stage_payload(st.key, job.source_sha256), encoding="utf-8")
        return StageRunOutcome(exit_code=0, stdout="ok")

    engine = ExecutionEngine(
        job_manager=jm,
        cfg=C,
        runner=fake_runner,
        recovery_policy=RecoveryPolicy(max_retries=2, base_backoff_sec=0.1, max_backoff_sec=0.2),
        sleep_fn=sleeps.append,
    )
    job, val = engine.create_validated_job(src)
    check("validated job created", job is not None and val.ok)
    assert job is not None

    first = engine.run_job(job.job_id)
    check("s2 auto-retried after transient failure", call_counts.get("s2") == 2 and len(sleeps) == 1, str(call_counts))
    check("job paused at s4 for user action", first.verdict == "PAUSED" and first.job.next_resume_stage == "s4", str(first.verdict))
    ok, probs, _ = verify_evidence_report(job.evidence_report_path, expected_source_sha256=job.source_sha256)
    check("paused evidence report passes schema and artifact verification", ok, str(probs))

    resumed = engine.resume_job(job.job_id)
    check("resumed job completes all 9 stages", resumed.verdict == "PASS" and resumed.job.status == "COMPLETED", str(resumed.verdict))
    check("resume did not re-run s1/s2/s3", call_counts.get("s1") == 1 and call_counts.get("s2") == 2 and call_counts.get("s3") == 1, str(call_counts))

    ok, probs, report = verify_evidence_report(
        job.evidence_report_path,
        expected_source_sha256=job.source_sha256,
        expected_config_sha256=job.config_sha256,
        verify_artifacts=True,
    )
    check("completed evidence report verifies with all 9 stages", ok and report is not None and len(report["stages"]) == 9, str(probs))

    # Tamper with an artifact and confirm evidence verification fails closed!
    s3_art = artifact_path_for(job, "s3")
    s3_art.write_text('{"tampered": true}', encoding="utf-8")
    ok_tampered, probs_tampered, _ = verify_evidence_report(job.evidence_report_path, verify_artifacts=True)
    check("tampered artifact fails evidence verification", not ok_tampered and any("tampered" in p for p in probs_tampered), str(probs_tampered))

    # Wrong source SHA must fail closed!
    ok_sha, probs_sha, _ = verify_evidence_report(
        job.evidence_report_path,
        expected_source_sha256="0" * 64,
        verify_artifacts=False,
    )
    check("mismatched source_sha256 fails evidence verification", not ok_sha and any("source_sha256" in p for p in probs_sha), str(probs_sha))

    # Missing artifact after exit 0 must BLOCK (exit 3)!
    job_miss, _ = engine.create_validated_job(src)
    assert job_miss is not None
    miss_engine = ExecutionEngine(
        job_manager=jm,
        cfg=C,
        runner=lambda st, j, env, t: StageRunOutcome(exit_code=0),
        sleep_fn=lambda _: None,
    )
    miss_res = miss_engine.run_job(job_miss.job_id)
    check("exit 0 without artifact is BLOCKED (exit 3)", miss_res.verdict == "BLOCKED" and miss_res.exit_code == 3)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        test_tool_contract()
        src = test_input_validation(tmp)
        test_job_manager_and_recovery(tmp, src)
        test_engine_retry_resume_and_evidence(tmp, src)
    print(f"\n[platform] 通过 {PASS} / 失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
