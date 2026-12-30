"""input_validator.py — Pre-flight validation for source video and pipeline config.

Validates both the input file and config invariants BEFORE any stage runs,
returning a structured result bound to source_sha256 and config_sha256.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_config_snapshot(cfg: Any) -> dict[str, Any]:
    """Extract serializable config sections from config module or dict."""
    keys = ("LANG", "VIDEO", "OCR", "CARDS", "LINES", "TTS", "SEPARATE", "MIX", "ENCODE", "QC")
    snap: dict[str, Any] = {}
    for k in keys:
        val = cfg.get(k) if isinstance(cfg, dict) else getattr(cfg, k, None)
        if isinstance(val, dict):
            snap[k] = _json_safe(val)
    return snap


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def config_sha256(cfg: Any) -> str:
    snap = extract_config_snapshot(cfg)
    payload = json.dumps(snap, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class InputValidationResult:
    ok: bool
    status: str  # PASS | FAIL | BLOCKED
    exit_code: int
    source_path: str
    source_sha256: str | None = None
    source_size_bytes: int | None = None
    config_sha256: str | None = None
    video_probe_status: str = "not_run"  # verified | skipped_no_ffprobe | failed | not_run
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _validate_config_dict(cfg: dict[str, Any], errors: list[str], warnings: list[str]) -> None:
    lang = cfg.get("LANG")
    if not isinstance(lang, dict):
        errors.append("config.LANG must be a dict")
    else:
        for k in ("source", "target"):
            if not isinstance(lang.get(k), str) or not lang[k].strip():
                errors.append(f"config.LANG.{k} must be a non-empty string")

    video = cfg.get("VIDEO")
    if not isinstance(video, dict):
        errors.append("config.VIDEO must be a dict")
    else:
        for k in ("target_w", "target_h", "fps"):
            v = video.get(k)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
                errors.append(f"config.VIDEO.{k} must be > 0")

    ocr = cfg.get("OCR")
    if isinstance(ocr, dict):
        if ocr.get("fps", 0) <= 0:
            errors.append("config.OCR.fps must be > 0")
        y0, y1 = ocr.get("y0", 0), ocr.get("y1", 0)
        if y0 < 0 or y1 <= y0:
            errors.append(f"config.OCR band invalid: require 0 <= y0 < y1 (got {y0}, {y1})")
        ms = ocr.get("min_score", 0.0)
        if not (0.0 <= ms <= 1.0):
            errors.append(f"config.OCR.min_score must be in [0, 1] (got {ms})")
        if ocr.get("min_dur_sec", 0.0) <= 0:
            errors.append("config.OCR.min_dur_sec must be > 0")

    cards = cfg.get("CARDS")
    if isinstance(cards, dict):
        if cards.get("max_card_sec", 0.0) <= 0:
            errors.append("config.CARDS.max_card_sec must be > 0")
        if cards.get("pad_sec", 0.0) < 0:
            errors.append("config.CARDS.pad_sec must be >= 0")

    lines = cfg.get("LINES")
    if isinstance(lines, dict):
        min_c = lines.get("min_chars", 0)
        max_c = lines.get("max_chars", 0)
        if min_c < 0 or max_c < min_c:
            errors.append(f"config.LINES char bounds invalid: min={min_c}, max={max_c}")
        rmin = lines.get("ratio_min")
        rmax = lines.get("ratio_max")
        if (rmin is None) != (rmax is None):
            errors.append("config.LINES.ratio_min and ratio_max must both be set or both None")
        elif rmin is not None and rmax is not None:
            if rmin <= 0 or rmax <= rmin:
                errors.append(f"config.LINES ratio bounds invalid: require 0 < ratio_min < ratio_max (got {rmin}, {rmax})")
        trans = lines.get("translation")
        if isinstance(trans, dict):
            mode = trans.get("mode")
            if mode not in ("supplied", "model"):
                errors.append(f"config.LINES.translation.mode must be 'supplied' or 'model' (got {mode!r})")
            if trans.get("timeout_sec", 0) <= 0:
                errors.append("config.LINES.translation.timeout_sec must be > 0")
            if trans.get("batch_size", 0) < 1:
                errors.append("config.LINES.translation.batch_size must be >= 1")

    tts = cfg.get("TTS")
    if isinstance(tts, dict):
        if tts.get("sample_rate", 0) <= 0:
            errors.append("config.TTS.sample_rate must be > 0")
        if tts.get("max_tempo", 0.0) < 1.0:
            errors.append("config.TTS.max_tempo must be >= 1.0")

    sep = cfg.get("SEPARATE")
    if isinstance(sep, dict):
        n_fft = sep.get("n_fft", 0)
        hop = sep.get("hop", 0)
        if n_fft <= 0 or hop <= 0 or hop >= n_fft:
            errors.append(f"config.SEPARATE FFT invalid: require 0 < hop < n_fft (got hop={hop}, n_fft={n_fft})")
        chunk = sep.get("chunk_sec", 0.0)
        overlap = sep.get("overlap_sec", 0.0)
        if overlap < 0 or chunk <= overlap:
            errors.append(f"config.SEPARATE chunking invalid: require 0 <= overlap < chunk (got {overlap}, {chunk})")

    mix = cfg.get("MIX")
    if isinstance(mix, dict):
        if mix.get("sample_rate", 0) <= 0:
            errors.append("config.MIX.sample_rate must be > 0")
        if mix.get("duck_attack_ms", 0) < 0 or mix.get("duck_release_ms", 0) < 0:
            errors.append("config.MIX ducking timings must be >= 0")

    enc = cfg.get("ENCODE")
    if isinstance(enc, dict):
        crf = enc.get("crf", 21)
        if not isinstance(crf, int) or isinstance(crf, bool) or not (0 <= crf <= 51):
            errors.append(f"config.ENCODE.crf must be an integer in [0, 51] (got {crf!r})")

    qc = cfg.get("QC")
    if isinstance(qc, dict):
        for k in ("min_coverage", "max_ratio_violation"):
            val = qc.get(k, 0.0)
            if not (0.0 <= val <= 1.0):
                errors.append(f"config.QC.{k} must be in [0, 1] (got {val})")
        if qc.get("max_av_drift_ms", 0.0) < 0:
            errors.append("config.QC.max_av_drift_ms must be >= 0")
        if qc.get("min_duration_sec", 0.0) <= 0:
            errors.append("config.QC.min_duration_sec must be > 0")

    if isinstance(video, dict) and isinstance(ocr, dict):
        target_h = video.get("target_h")
        y1 = ocr.get("y1")
        if isinstance(target_h, int) and isinstance(y1, int) and y1 > target_h:
            warnings.append(f"config.OCR.y1 ({y1}) exceeds config.VIDEO.target_h ({target_h})")


def _probe_video_stream(src: Path, errors: list[str], warnings: list[str]) -> str:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        warnings.append("ffprobe not installed; container/stream inspection skipped")
        return "skipped_no_ffprobe"
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(src)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        errors.append(f"ffprobe failed: {proc.stderr.strip()[:300]}")
        return "failed"
    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        errors.append(f"ffprobe returned invalid JSON: {exc}")
        return "failed"
    streams = info.get("streams") or []
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    if not has_video:
        errors.append("source file contains no video stream")
        return "failed"
    if not has_audio:
        warnings.append("source file has no audio stream; stem separation will have no input")
    return "verified"


def validate_inputs(
    source_path: str | Path,
    cfg: Any,
    check_ffprobe: bool = False,
) -> InputValidationResult:
    """Validate source video file and config snapshot before starting a job."""
    errors: list[str] = []
    warnings: list[str] = []

    raw_path = Path(source_path).expanduser()
    resolved = raw_path.resolve()
    snap = extract_config_snapshot(cfg)
    cfg_hash = config_sha256(snap)

    _validate_config_dict(snap, errors, warnings)

    if not raw_path.exists():
        errors.append(f"source file does not exist: {raw_path}")
        return InputValidationResult(
            ok=False,
            status="BLOCKED",
            exit_code=3,
            source_path=str(resolved),
            config_sha256=cfg_hash,
            errors=errors,
            warnings=warnings,
        )

    if not raw_path.is_file():
        errors.append(f"source path is not a regular file: {raw_path}")
        return InputValidationResult(
            ok=False,
            status="FAIL",
            exit_code=1,
            source_path=str(resolved),
            config_sha256=cfg_hash,
            errors=errors,
            warnings=warnings,
        )

    size = raw_path.stat().st_size
    if size <= 0:
        errors.append(f"source file is empty (0 bytes): {raw_path}")
        return InputValidationResult(
            ok=False,
            status="FAIL",
            exit_code=1,
            source_path=str(resolved),
            source_size_bytes=size,
            config_sha256=cfg_hash,
            errors=errors,
            warnings=warnings,
        )

    ext = raw_path.suffix.lower()
    if ext not in SUPPORTED_VIDEO_EXTENSIONS:
        errors.append(
            f"unsupported video extension {ext!r}; supported: {', '.join(sorted(SUPPORTED_VIDEO_EXTENSIONS))}"
        )

    src_hash = sha256_file(resolved)
    probe_status = "not_run"
    if check_ffprobe and not errors:
        probe_status = _probe_video_stream(resolved, errors, warnings)

    if errors:
        return InputValidationResult(
            ok=False,
            status="FAIL",
            exit_code=1,
            source_path=str(resolved),
            source_sha256=src_hash,
            source_size_bytes=size,
            config_sha256=cfg_hash,
            video_probe_status=probe_status,
            errors=errors,
            warnings=warnings,
        )

    return InputValidationResult(
        ok=True,
        status="PASS",
        exit_code=0,
        source_path=str(resolved),
        source_sha256=src_hash,
        source_size_bytes=size,
        config_sha256=cfg_hash,
        video_probe_status=probe_status,
        errors=errors,
        warnings=warnings,
    )
