"""recovery.py — Failure classification, bounded retry backoff, and resume guidance."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ErrorKind = Literal["TRANSIENT", "USER_ACTION", "BLOCKED", "FATAL"]

TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "temporarily unavailable",
    "connection reset",
    "rate limit",
    "429",
    "502",
    "503",
    "504",
)


@dataclass(frozen=True)
class RecoveryPolicy:
    max_retries: int = 2
    base_backoff_sec: float = 0.5
    max_backoff_sec: float = 8.0
    backoff_multiplier: float = 2.0

    def compute_backoff(self, attempt_index: int) -> float:
        """Compute bounded exponential backoff for a 1-based failed attempt."""
        delay = self.base_backoff_sec * (self.backoff_multiplier ** max(0, attempt_index - 1))
        return min(delay, self.max_backoff_sec)


@dataclass(frozen=True)
class RecoveryDecision:
    kind: ErrorKind
    retryable: bool
    job_status: str  # PAUSED | BLOCKED | FAILED
    action: str


def classify_failure(
    stage_key: str,
    exit_code: int | None,
    stderr_text: str = "",
    timed_out: bool = False,
    artifact_missing: bool = False,
    schema_errors: list[str] | None = None,
) -> RecoveryDecision:
    """Classify a stage failure into a deterministic recovery decision."""
    if timed_out:
        return RecoveryDecision(
            kind="TRANSIENT",
            retryable=True,
            job_status="FAILED",
            action=f"retry {stage_key} after timeout",
        )

    if artifact_missing or schema_errors:
        return RecoveryDecision(
            kind="BLOCKED",
            retryable=False,
            job_status="BLOCKED",
            action=f"fix {stage_key} output contract before resuming from {stage_key}",
        )

    if stage_key == "s4" and exit_code in (1, 2):
        return RecoveryDecision(
            kind="USER_ACTION",
            retryable=False,
            job_status="PAUSED",
            action="provide missing translations in work/04_trans.tsv (or API key for model mode), then resume from s4",
        )

    if exit_code == 3:
        return RecoveryDecision(
            kind="BLOCKED",
            retryable=False,
            job_status="BLOCKED",
            action=f"resolve missing prerequisite for {stage_key}, then resume from {stage_key}",
        )

    lowered = stderr_text.lower()
    if exit_code == -9 or any(marker in lowered for marker in TRANSIENT_MARKERS):
        return RecoveryDecision(
            kind="TRANSIENT",
            retryable=True,
            job_status="FAILED",
            action=f"retry {stage_key} after transient failure",
        )

    return RecoveryDecision(
        kind="FATAL",
        retryable=False,
        job_status="FAILED",
        action=f"inspect {stage_key} stderr and fix input/environment before resuming from {stage_key}",
    )
