"""tool_contract.py — Unified machine-readable Tool Contract for AI agents.

Exposes every pipeline control surface as an OpenAI/MCP-compatible function definition
with explicit side-effect metadata, exit-code contract, and fail-closed call validation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pipeline.orchestration import stages as S

EXIT_CODES: dict[int, str] = {
    0: "PASS",
    1: "FAIL",
    2: "USAGE_ERROR",
    3: "BLOCKED",
}


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    mutates_state: bool
    requires_approval: bool

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="dub_validate_inputs",
        description="Validate source video file and pipeline config before creating or running a dubbing job. Read-only.",
        parameters={
            "type": "object",
            "properties": {
                "source_path": {"type": "string", "description": "Path to source video file."},
                "check_ffprobe": {"type": "boolean", "description": "Run ffprobe if installed on the host."},
            },
            "required": ["source_path"],
        },
        mutates_state=False,
        requires_approval=False,
    ),
    ToolDefinition(
        name="dub_create_job",
        description="Create an isolated dubbing job with its own work/output directories and persisted state after validating inputs.",
        parameters={
            "type": "object",
            "properties": {
                "source_path": {"type": "string", "description": "Path to source video file."},
                "from_stage": {"type": "string", "enum": S.KEYS, "description": "Optional starting stage."},
            },
            "required": ["source_path"],
        },
        mutates_state=True,
        requires_approval=False,
    ),
    ToolDefinition(
        name="dub_get_job",
        description="Read the current persisted state and stage checkpoints for a single dubbing job. Read-only.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Unique job identifier."},
            },
            "required": ["job_id"],
        },
        mutates_state=False,
        requires_approval=False,
    ),
    ToolDefinition(
        name="dub_list_jobs",
        description="List persisted dubbing jobs and their statuses. Read-only.",
        parameters={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["PENDING", "RUNNING", "PAUSED", "COMPLETED", "FAILED", "BLOCKED", "CANCELLED"],
                    "description": "Optional status filter.",
                },
            },
            "required": [],
        },
        mutates_state=False,
        requires_approval=False,
    ),
    ToolDefinition(
        name="dub_run_job",
        description="Execute pipeline stages for an existing dubbing job with artifact checks, schema checks, retries, and evidence recording.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Unique job identifier."},
                "from_stage": {"type": "string", "enum": S.KEYS, "description": "Stage to start from."},
                "only_stage": {"type": "string", "enum": S.KEYS, "description": "Run exactly one stage."},
                "allow_s4_warn": {"type": "boolean", "description": "Continue past missing translations in s4."},
            },
            "required": ["job_id"],
        },
        mutates_state=True,
        requires_approval=True,
    ),
    ToolDefinition(
        name="dub_resume_job",
        description="Resume a paused, failed, or blocked job from its recorded next_resume_stage without repeating completed stages.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Unique job identifier."},
                "allow_s4_warn": {"type": "boolean", "description": "Continue past missing translations in s4."},
            },
            "required": ["job_id"],
        },
        mutates_state=True,
        requires_approval=True,
    ),
    ToolDefinition(
        name="dub_cancel_job",
        description="Cancel a pending, running, paused, failed, or blocked job and prevent further stage dispatch.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Unique job identifier."},
                "reason": {"type": "string", "description": "Human-readable cancellation reason."},
            },
            "required": ["job_id"],
        },
        mutates_state=True,
        requires_approval=True,
    ),
    ToolDefinition(
        name="dub_get_evidence",
        description="Load and verify the evidence report for a dubbing job, checking hashes, schema validity, and stage verdicts. Read-only.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Unique job identifier."},
                "verify_artifacts": {"type": "boolean", "description": "Re-hash recorded output artifacts on disk."},
            },
            "required": ["job_id"],
        },
        mutates_state=False,
        requires_approval=False,
    ),
)

TOOLS_BY_NAME: dict[str, ToolDefinition] = {t.name: t for t in TOOLS}


def export_openai_tools() -> list[dict[str, Any]]:
    """Return all pipeline tools in OpenAI/MCP function-calling JSON format."""
    return [t.to_openai_tool() for t in TOOLS]


def _check_json_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    return False


def validate_tool_call(name: str, arguments: Any) -> tuple[bool, str]:
    """Validate a proposed agent tool call with named refusal codes.

    Returns (True, "ok") or (False, "<refusal_code>: <reason>").
    """
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return False, f"refused_unregistered: unknown tool '{name}'"
    if not isinstance(arguments, dict):
        return False, "refused_shape: arguments must be a JSON object"

    props = tool.parameters.get("properties", {})
    required = tool.parameters.get("required", [])

    unknown = sorted(k for k in arguments if k not in props)
    if unknown:
        return False, f"refused_shape: unknown argument(s) {', '.join(unknown)}"

    for req in required:
        if req not in arguments:
            return False, f"refused_shape: missing required argument '{req}'"
        val = arguments[req]
        if props[req].get("type") == "string" and (not isinstance(val, str) or not val.strip()):
            return False, f"refused_shape: required string argument '{req}' must be non-empty"

    for key, val in arguments.items():
        spec = props[key]
        expected_type = spec.get("type")
        if expected_type and not _check_json_type(val, expected_type):
            return False, f"refused_type: argument '{key}' must be {expected_type}"
        if "enum" in spec and val not in spec["enum"]:
            return False, f"refused_enum: argument '{key}'={val!r} not in {spec['enum']}"

    return True, "ok"
