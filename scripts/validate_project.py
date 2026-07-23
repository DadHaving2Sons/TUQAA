#!/usr/bin/env python3
"""Validate a TV UI QA project without third-party dependencies."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
KEY_RE = re.compile(r"^[A-Z0-9_-]+$")
TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
EVIDENCE_ROOT_RE = re.compile(r"^(?!/)(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/-]*$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
JSON_SCHEMA_DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
PINNED_CONTROL_SCHEMA_SHA256 = {
    "schemas/control-commands.schema.json": (
        "21cc8e21e407e9f0809c79bf9ecb4d292b7c6605b72edab849c329ce6a176bb8"
    ),
    "schemas/remote-input.request.schema.json": (
        "13f7a551b61445fb3eaa8c9ca0f91b23180e6163350872c9e8ef1d0191eb36d6"
    ),
    "schemas/remote-input.response.schema.json": (
        "69531c13197d193f626d68ee6f24b88a1354883519eda9608d8d9ddb7dcb3e15"
    ),
    "schemas/capture-screen.request.schema.json": (
        "c489f6600e4632b354ff177bd553210958811fa0d316de4334fcd60b115ff1d7"
    ),
    "schemas/capture-screen.response.schema.json": (
        "8ca34636d8614580be9f4348a05a59171a0cc1c4e75af27eaa296217afb3f736"
    ),
}
REQUIRED_OUTCOMES = {
    "PASS",
    "FAIL_CONFIRMED",
    "INCONCLUSIVE_VISUAL",
    "INCONCLUSIVE_TIMING",
    "INFRA_ERROR",
    "SAFETY_ABORT",
    "CLEANUP_REQUIRED",
}
ALLOWED_CHANNELS = {
    "layout",
    "template",
    "feature",
    "ocr",
    "focus",
    "value",
    "ssim",
}
ASSERTION_TYPES = {
    "state",
    "evidence-present",
    "forbidden-evidence-absent",
    "value",
    "value-range",
    "persistence",
}
INTRINSIC_HIGH_RISK_KEYS = {
    "POWER",
    "FACTORY_RESET",
    "PURCHASE",
    "DELETE",
    "ACCOUNT",
}
INTRINSIC_HIGH_RISK_EFFECTS = {
    "power",
    "factory-reset",
    "purchase",
    "delete",
    "account",
}
INTRINSIC_HIGH_RISK_TOKENS = {
    "power",
    "reset",
    "factory",
    "initialize",
    "purchase",
    "delete",
    "account",
}


class Report:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.errors: list[str] = []
        self.blockers: list[str] = []
        self.warnings: list[str] = []

    def _path(self, path: Path | str) -> str:
        if isinstance(path, str):
            return path
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def error(self, path: Path | str, message: str) -> None:
        self.errors.append(f"{self._path(path)}: {message}")

    def warn(self, path: Path | str, message: str) -> None:
        self.warnings.append(f"{self._path(path)}: {message}")

    def block(self, path: Path | str, message: str) -> None:
        self.blockers.append(f"{self._path(path)}: {message}")

    def emit(self, device_ready: bool = False) -> int:
        for message in self.errors:
            print(f"[ERROR] {message}")
        for message in self.blockers:
            print(f"[BLOCK] {message}")
        for message in self.warnings:
            print(f"[WARN]  {message}")
        print(
            f"Validation complete: {len(self.errors)} error(s), "
            f"{len(self.blockers)} execution blocker(s), "
            f"{len(self.warnings)} warning(s)"
        )
        if device_ready and self.blockers:
            print("Device-ready validation failed: resolve every [BLOCK] item.")
        return 1 if self.errors or device_ready and self.blockers else 0


def reject_nonfinite_json(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


def load_json(path: Path, report: Report) -> dict[str, Any] | None:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=reject_nonfinite_json,
        )
    except FileNotFoundError:
        report.error(path, "file does not exist")
        return None
    except (OSError, UnicodeError) as exc:
        report.error(path, f"cannot read file: {exc}")
        return None
    except json.JSONDecodeError as exc:
        report.error(path, f"invalid JSON at line {exc.lineno}, column {exc.colno}")
        return None
    except ValueError as exc:
        report.error(path, f"invalid JSON value: {exc}")
        return None
    if not isinstance(value, dict):
        report.error(path, "top-level JSON value must be an object")
        return None
    return value


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def is_intrinsic_high_risk(key: Any, effect: Any) -> bool:
    values = [value for value in (key, effect) if isinstance(value, str)]
    for value in values:
        tokens = {token for token in re.split(r"[-_.]+", value.lower()) if token}
        if tokens & INTRINSIC_HIGH_RISK_TOKENS:
            return True
    return key in INTRINSIC_HIGH_RISK_KEYS or effect in INTRINSIC_HIGH_RISK_EFFECTS


def has_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        lowered = value.lower()
        return "replace-with-" in lowered or "__ui_id__" in lowered
    if isinstance(value, dict):
        return any(has_placeholder(item) for item in value.values())
    if isinstance(value, list):
        return any(has_placeholder(item) for item in value)
    return False


def resolve_relative(
    root: Path, value: Any, path: Path, field: str, report: Report
) -> Path | None:
    if not isinstance(value, str) or not value:
        report.error(path, f"{field} must be a non-empty relative path")
        return None
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        report.error(path, f"{field} must stay inside the project")
        return None
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        report.error(path, f"{field} resolves outside the project")
        return None
    return candidate


def require_schema_version(data: dict[str, Any], path: Path, report: Report) -> None:
    if data.get("schema_version") != 1:
        report.error(path, "schema_version must be 1")


def require_fields(
    data: dict[str, Any],
    fields: set[str],
    path: Path | str,
    report: Report,
) -> None:
    missing = sorted(fields - set(data))
    if missing:
        report.error(path, "missing required fields: " + ", ".join(missing))


def allow_only_fields(
    data: dict[str, Any],
    fields: set[str],
    path: Path | str,
    report: Report,
) -> None:
    unsupported = sorted(set(data) - fields)
    if unsupported:
        report.error(path, "unsupported fields: " + ", ".join(unsupported))


def positive_number(
    value: Any, path: Path, field: str, report: Report, allow_zero: bool = False
) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        report.error(path, f"{field} must be numeric")
        return None
    if not math.isfinite(value):
        report.error(path, f"{field} must be finite")
        return None
    if value < 0 or (value == 0 and not allow_zero):
        report.error(
            path, f"{field} must be {'non-negative' if allow_zero else 'positive'}"
        )
        return None
    return float(value)


def ratio(value: Any, path: Path, field: str, report: Report) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        report.error(path, f"{field} must be a number from 0 to 1")
        return None
    if not math.isfinite(value):
        report.error(path, f"{field} must be finite")
        return None
    if not 0 <= value <= 1:
        report.error(path, f"{field} must be a number from 0 to 1")
        return None
    return float(value)


def validate_device(
    data: dict[str, Any], path: Path, report: Report
) -> dict[str, float]:
    require_schema_version(data, path, report)
    require_fields(
        data,
        {"schema_version", "device", "internal_processing", "calibration"},
        path,
        report,
    )
    allow_only_fields(
        data,
        {
            "$schema",
            "schema_version",
            "device",
            "internal_processing",
            "calibration",
        },
        path,
        report,
    )
    device = data.get("device")
    if not isinstance(device, dict):
        report.error(path, "device must be an object")
    else:
        require_fields(
            device,
            {"id", "model", "firmware", "locale", "theme", "resolution"},
            path,
            report,
        )
        allow_only_fields(
            device,
            {"id", "model", "firmware", "locale", "theme", "resolution"},
            path,
            report,
        )
        for field in ("id", "model", "firmware", "locale", "theme"):
            if not isinstance(device.get(field), str) or not device[field]:
                report.error(path, f"device.{field} must be a non-empty string")
        resolution = device.get("resolution")
        if not isinstance(resolution, dict):
            report.error(path, "device.resolution must be an object")
        else:
            allow_only_fields(
                resolution,
                {"width", "height"},
                path,
                report,
            )
            for dimension in ("width", "height"):
                value = resolution.get(dimension)
                if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                    report.error(
                        path,
                        f"device.resolution.{dimension} must be a positive integer",
                    )
        if has_placeholder(device):
            report.block(path, "device identity still contains template placeholders")

    latencies: dict[str, float] = {}
    internal_processing = data.get("internal_processing")
    if not isinstance(internal_processing, dict):
        report.error(path, "internal_processing must be an object")
    else:
        require_fields(
            internal_processing,
            {"perception_p99_latency_ms"},
            path,
            report,
        )
        allow_only_fields(
            internal_processing,
            {"perception_p99_latency_ms"},
            path,
            report,
        )
        perception_latency = positive_number(
            internal_processing.get("perception_p99_latency_ms"),
            path,
            "internal_processing.perception_p99_latency_ms",
            report,
        )
        if perception_latency is not None:
            latencies["perception"] = perception_latency

    calibration = data.get("calibration")
    if not isinstance(calibration, dict):
        report.error(path, "calibration must be an object")
    else:
        require_fields(
            calibration,
            {"measured_at", "sample_count", "render_settle_p99_ms"},
            path,
            report,
        )
        allow_only_fields(
            calibration,
            {"measured_at", "sample_count", "render_settle_p99_ms"},
            path,
            report,
        )
        sample_count = calibration.get("sample_count")
        if not isinstance(sample_count, int) or isinstance(sample_count, bool):
            report.error(path, "calibration.sample_count must be an integer")
        elif sample_count < 30:
            report.block(
                path,
                "fewer than 30 latency samples; p99 timing is not yet trustworthy",
            )
        measured_at = calibration.get("measured_at")
        if measured_at is not None and (
            not isinstance(measured_at, str) or not measured_at.strip()
        ):
            report.error(
                path,
                "calibration.measured_at must be null or a non-empty string",
            )
        elif (
            isinstance(sample_count, int) and sample_count >= 30 and measured_at is None
        ):
            report.block(
                path,
                "calibration.measured_at is required for a calibrated device run",
            )
        settle = positive_number(
            calibration.get("render_settle_p99_ms"),
            path,
            "calibration.render_settle_p99_ms",
            report,
        )
        if settle is not None:
            latencies["render"] = settle
    return latencies


def validate_control_commands(
    data: dict[str, Any],
    path: Path,
    root: Path,
    report: Report,
) -> dict[str, Any]:
    require_schema_version(data, path, report)
    require_fields(
        data,
        {"$schema", "schema_version", "contract_version", "commands"},
        path,
        report,
    )
    allow_only_fields(
        data,
        {"$schema", "schema_version", "contract_version", "commands"},
        path,
        report,
    )
    if data.get("contract_version") != "tv-control-v1":
        report.error(path, "contract_version must be tv-control-v1")
    if data.get("$schema") != "../schemas/control-commands.schema.json":
        report.error(
            path,
            "$schema must be ../schemas/control-commands.schema.json",
        )

    for relative_path, expected_hash in PINNED_CONTROL_SCHEMA_SHA256.items():
        schema_path = root / relative_path
        try:
            actual_hash = hashlib.sha256(schema_path.read_bytes()).hexdigest()
        except OSError as exc:
            report.error(schema_path, f"cannot verify pinned schema: {exc}")
            continue
        if actual_hash != expected_hash:
            report.error(
                schema_path,
                "control contract schema differs from the pinned tv-control-v1 "
                "definition",
            )

    commands = data.get("commands")
    if not isinstance(commands, dict):
        report.error(path, "commands must be an object")
        return {"latencies": {}, "keys": {}}
    require_fields(commands, {"remote_input", "capture_screen"}, path, report)
    allow_only_fields(commands, {"remote_input", "capture_screen"}, path, report)

    latencies: dict[str, float] = {}
    schema_fields = ("request_schema", "response_schema")
    command_specs = {
        "remote_input": {
            "command_id",
            "tool",
            "enabled",
            "timeout_ms",
            "p99_latency_ms",
            "request_schema",
            "response_schema",
            "supports_deadline",
            "key_catalog",
        },
        "capture_screen": {
            "command_id",
            "tool",
            "enabled",
            "timeout_ms",
            "p99_latency_ms",
            "request_schema",
            "response_schema",
            "evidence_root",
            "default_burst",
            "provides_frame_id",
            "provides_acquired_at",
            "supports_buffer_flush",
        },
    }
    expected_contract_schemas = {
        "remote_input": {
            "request_schema": "schemas/remote-input.request.schema.json",
            "response_schema": "schemas/remote-input.response.schema.json",
        },
        "capture_screen": {
            "request_schema": "schemas/capture-screen.request.schema.json",
            "response_schema": "schemas/capture-screen.response.schema.json",
        },
    }
    loaded_commands: dict[str, dict[str, Any]] = {}
    tools: dict[str, str] = {}
    for command_name, required in command_specs.items():
        command = commands.get(command_name)
        if not isinstance(command, dict):
            report.error(path, f"commands.{command_name} must be an object")
            continue
        loaded_commands[command_name] = command
        require_fields(command, required, path, report)
        allow_only_fields(command, required, path, report)
        if command.get("command_id") != command_name:
            report.error(
                path,
                f"commands.{command_name}.command_id must be {command_name}",
            )
        tool = command.get("tool")
        if not isinstance(tool, str) or not tool.strip() or not TOOL_RE.fullmatch(tool):
            report.error(
                path,
                f"commands.{command_name}.tool must be a valid registry identifier",
            )
        else:
            tools[command_name] = tool
            if command.get("enabled") is True and has_placeholder(tool):
                report.error(
                    path,
                    f"commands.{command_name} cannot be enabled with a "
                    "placeholder tool binding",
                )
        enabled = command.get("enabled")
        if not isinstance(enabled, bool):
            report.error(path, f"commands.{command_name}.enabled must be boolean")
        elif not enabled:
            report.block(
                path,
                f"commands.{command_name} is disabled; device execution is blocked",
            )
        timeout_value = command.get("timeout_ms")
        if (
            not isinstance(timeout_value, int)
            or isinstance(timeout_value, bool)
            or timeout_value <= 0
        ):
            report.error(
                path,
                f"commands.{command_name}.timeout_ms must be a positive integer",
            )
            timeout = None
        else:
            timeout = float(timeout_value)
        latency = positive_number(
            command.get("p99_latency_ms"),
            path,
            f"commands.{command_name}.p99_latency_ms",
            report,
        )
        if timeout is not None and latency is not None and timeout < latency:
            report.error(
                path,
                f"commands.{command_name}.timeout_ms must be at least p99_latency_ms",
            )
        if latency is not None:
            latency_name = "remote" if command_name == "remote_input" else "capture"
            latencies[latency_name] = latency
        for schema_field in schema_fields:
            expected_schema = expected_contract_schemas[command_name][schema_field]
            if command.get(schema_field) != expected_schema:
                report.error(
                    path,
                    f"commands.{command_name}.{schema_field} must be {expected_schema}",
                )
            schema_path = resolve_relative(
                root,
                command.get(schema_field),
                path,
                f"commands.{command_name}.{schema_field}",
                report,
            )
            if schema_path is not None:
                load_json(schema_path, report)

    if (
        "remote_input" in tools
        and "capture_screen" in tools
        and tools["remote_input"] == tools["capture_screen"]
    ):
        report.error(path, "the two TV commands must use distinct tool bindings")

    keys: dict[str, dict[str, Any]] = {}
    remote = loaded_commands.get("remote_input")
    if remote is not None:
        if not isinstance(remote.get("supports_deadline"), bool):
            report.error(
                path, "commands.remote_input.supports_deadline must be boolean"
            )
        elif not remote["supports_deadline"]:
            report.block(
                path,
                "remote_input cannot reject commands after a monotonic deadline",
            )
        key_catalog = remote.get("key_catalog")
        if not isinstance(key_catalog, list) or not key_catalog:
            report.error(
                path,
                "commands.remote_input.key_catalog must be a non-empty array",
            )
        else:
            for index, key_entry in enumerate(key_catalog):
                location = f"{path}#commands.remote_input.key_catalog[{index}]"
                if not isinstance(key_entry, dict):
                    report.error(location, "key entry must be an object")
                    continue
                require_fields(
                    key_entry,
                    {"id", "description", "risk", "enabled"},
                    location,
                    report,
                )
                allow_only_fields(
                    key_entry,
                    {"id", "description", "risk", "enabled"},
                    location,
                    report,
                )
                key_id = key_entry.get("id")
                if not isinstance(key_id, str) or not KEY_RE.fullmatch(key_id):
                    report.error(location, "id must be one uppercase atomic key")
                    continue
                if key_id in keys:
                    report.error(location, f"duplicate key id {key_id}")
                    continue
                keys[key_id] = key_entry
                if (
                    not isinstance(key_entry.get("description"), str)
                    or not key_entry["description"].strip()
                ):
                    report.error(location, "description must be a non-empty string")
                risk = key_entry.get("risk")
                if risk not in {
                    "reversible-navigation",
                    "setting-change",
                    "commit",
                    "destructive",
                }:
                    report.error(location, f"invalid key risk {risk}")
                if not isinstance(key_entry.get("enabled"), bool):
                    report.error(location, "enabled must be boolean")
                if is_intrinsic_high_risk(key_id, key_id) and risk != "destructive":
                    report.error(
                        location,
                        "intrinsically high-risk key must use risk=destructive",
                    )

    capture = loaded_commands.get("capture_screen")
    evidence_root: Path | None = None
    if capture is not None:
        capability_fields = (
            "provides_frame_id",
            "provides_acquired_at",
            "supports_buffer_flush",
        )
        for field in capability_fields:
            if not isinstance(capture.get(field), bool):
                report.error(
                    path,
                    f"commands.capture_screen.{field} must be boolean",
                )
        if not capture.get("provides_frame_id") or not capture.get(
            "provides_acquired_at"
        ):
            report.warn(
                path,
                "capture_screen lacks trusted frame ID or acquisition time; "
                "causality must use weaker visual freshness checks",
            )
        if not capture.get("supports_buffer_flush"):
            report.warn(path, "capture_screen cannot confirm buffer flush")
        evidence_value = capture.get("evidence_root")
        if not isinstance(evidence_value, str) or not EVIDENCE_ROOT_RE.fullmatch(
            evidence_value
        ):
            report.error(
                path,
                "commands.capture_screen.evidence_root must match the pinned "
                "project-relative path grammar",
            )
        else:
            evidence_root = resolve_relative(
                root,
                evidence_value,
                path,
                "commands.capture_screen.evidence_root",
                report,
            )
        if evidence_root is not None:
            relative_evidence = Path(evidence_value)
            if relative_evidence.as_posix() != evidence_value:
                report.error(
                    path,
                    "commands.capture_screen.evidence_root must be a normalized "
                    "relative path",
                )
            if evidence_root == root:
                report.error(
                    path,
                    "commands.capture_screen.evidence_root cannot be the project root",
                )
            unresolved = root
            for part in relative_evidence.parts:
                unresolved /= part
                if unresolved.is_symlink():
                    report.error(
                        path,
                        "commands.capture_screen.evidence_root cannot contain "
                        "symbolic links",
                    )
                    break
            if evidence_root.exists() and not evidence_root.is_dir():
                report.error(
                    path,
                    "commands.capture_screen.evidence_root must resolve to a directory",
                )
        burst = capture.get("default_burst")
        if not isinstance(burst, dict):
            report.error(
                path, "commands.capture_screen.default_burst must be an object"
            )
        else:
            require_fields(
                burst,
                {"count", "interval_ms", "flush_before"},
                path,
                report,
            )
            allow_only_fields(
                burst,
                {"count", "interval_ms", "flush_before"},
                path,
                report,
            )
            count = burst.get("count")
            if (
                not isinstance(count, int)
                or isinstance(count, bool)
                or not 2 <= count <= 10
            ):
                report.error(path, "default_burst.count must be from 2 to 10")
            interval = burst.get("interval_ms")
            if (
                not isinstance(interval, int)
                or isinstance(interval, bool)
                or not 0 <= interval <= 5000
            ):
                report.error(path, "default_burst.interval_ms must be from 0 to 5000")
            flush_before = burst.get("flush_before")
            if not isinstance(flush_before, bool):
                report.error(path, "default_burst.flush_before must be boolean")
            elif flush_before and capture.get("supports_buffer_flush") is not True:
                report.error(
                    path,
                    "default_burst.flush_before requires supports_buffer_flush=true",
                )

    return {
        "latencies": latencies,
        "keys": keys,
        "evidence_root": evidence_root,
    }


def validate_policy(data: dict[str, Any], path: Path, report: Report) -> dict[str, Any]:
    require_schema_version(data, path, report)
    require_fields(
        data,
        {"schema_version", "thresholds", "timing", "execution", "risk", "result"},
        path,
        report,
    )
    allow_only_fields(
        data,
        {
            "$schema",
            "schema_version",
            "thresholds",
            "timing",
            "execution",
            "risk",
            "result",
        },
        path,
        report,
    )
    thresholds = data.get("thresholds")
    if not isinstance(thresholds, dict):
        report.error(path, "thresholds must be an object")
        thresholds = {}
    else:
        require_fields(
            thresholds,
            {
                "min_state_confidence",
                "min_action_confidence",
                "min_assertion_confidence",
                "min_candidate_margin",
                "required_distinct_evidence_channels",
                "consensus_frames",
                "consensus_window",
            },
            path,
            report,
        )
        allow_only_fields(
            thresholds,
            {
                "min_state_confidence",
                "min_action_confidence",
                "min_assertion_confidence",
                "min_candidate_margin",
                "required_distinct_evidence_channels",
                "consensus_frames",
                "consensus_window",
            },
            path,
            report,
        )
    for field in (
        "min_state_confidence",
        "min_action_confidence",
        "min_assertion_confidence",
        "min_candidate_margin",
    ):
        ratio(thresholds.get(field), path, f"thresholds.{field}", report)

    required_channels = thresholds.get("required_distinct_evidence_channels")
    if not isinstance(required_channels, int) or isinstance(required_channels, bool):
        report.error(
            path, "thresholds.required_distinct_evidence_channels must be an integer"
        )
        required_channels = 2
    elif required_channels < 2:
        report.error(
            path, "thresholds.required_distinct_evidence_channels must be at least 2"
        )

    frames = thresholds.get("consensus_frames")
    window = thresholds.get("consensus_window")
    if (
        not isinstance(frames, int)
        or isinstance(frames, bool)
        or frames < 2
        or not isinstance(window, int)
        or isinstance(window, bool)
        or window < frames
    ):
        report.error(
            path,
            "consensus must require at least 2 frames and a window no smaller "
            "than the required frame count",
        )

    timing = data.get("timing")
    if not isinstance(timing, dict):
        report.error(path, "timing must be an object")
        timing = {}
    else:
        require_fields(
            timing,
            {
                "max_observation_age_ms",
                "min_safety_margin_ms",
                "max_recaptures_without_action",
                "max_reentry_attempts",
                "max_same_transition_attempts",
                "max_total_commands",
            },
            path,
            report,
        )
        allow_only_fields(
            timing,
            {
                "max_observation_age_ms",
                "min_safety_margin_ms",
                "max_recaptures_without_action",
                "max_reentry_attempts",
                "max_same_transition_attempts",
                "max_total_commands",
            },
            path,
            report,
        )
    for field in (
        "max_observation_age_ms",
        "min_safety_margin_ms",
        "max_recaptures_without_action",
        "max_reentry_attempts",
        "max_same_transition_attempts",
        "max_total_commands",
    ):
        positive_number(timing.get(field), path, f"timing.{field}", report)

    execution = data.get("execution")
    if not isinstance(execution, dict):
        report.error(path, "execution must be an object")
        execution = {}
    else:
        require_fields(
            execution,
            {
                "max_in_flight_commands",
                "auto_retry_on_unknown_effect",
                "allow_unverified_key_sequences",
                "bounded_navigation_sequence",
            },
            path,
            report,
        )
        allow_only_fields(
            execution,
            {
                "max_in_flight_commands",
                "auto_retry_on_unknown_effect",
                "allow_unverified_key_sequences",
                "bounded_navigation_sequence",
            },
            path,
            report,
        )
    if execution.get("max_in_flight_commands") != 1:
        report.error(path, "execution.max_in_flight_commands must be exactly 1")
    if execution.get("auto_retry_on_unknown_effect") is not False:
        report.error(path, "automatic retry on unknown effect must be false")
    if execution.get("allow_unverified_key_sequences") is not False:
        report.error(path, "unverified key sequences must be disabled")

    bounded = execution.get("bounded_navigation_sequence")
    if not isinstance(bounded, dict):
        report.error(path, "bounded_navigation_sequence must be an object")
    else:
        allow_only_fields(
            bounded,
            {"enabled", "max_keys", "forbidden_keys"},
            path,
            report,
        )
    if isinstance(bounded, dict) and bounded.get("enabled"):
        max_keys = bounded.get("max_keys")
        if not isinstance(max_keys, int) or isinstance(max_keys, bool) or max_keys > 2:
            report.error(path, "enabled bounded navigation must allow at most 2 keys")
        forbidden_items = bounded.get("forbidden_keys")
        if not isinstance(forbidden_items, list) or not all(
            isinstance(item, str) for item in forbidden_items
        ):
            report.error(
                path,
                "bounded_navigation_sequence.forbidden_keys must be a string array",
            )
        else:
            missing = {"OK", "ENTER", "POWER", "BACK", "HOME"} - set(forbidden_items)
            if missing:
                report.error(
                    path,
                    "enabled bounded navigation is missing forbidden keys: "
                    + ", ".join(sorted(missing)),
                )

    risk = data.get("risk")
    if not isinstance(risk, dict):
        report.error(path, "risk must be an object")
        risk = {}
    else:
        require_fields(
            risk,
            {"blocked_keys", "explicit_authorization_effects"},
            path,
            report,
        )
        allow_only_fields(
            risk,
            {"blocked_keys", "explicit_authorization_effects"},
            path,
            report,
        )
    blocked_keys = risk.get("blocked_keys", [])
    if not isinstance(blocked_keys, list) or not all(
        isinstance(item, str) for item in blocked_keys
    ):
        report.error(path, "risk.blocked_keys must be a string array")
        blocked_keys = []
    authorization_effects = risk.get("explicit_authorization_effects", [])
    if not isinstance(authorization_effects, list) or not all(
        isinstance(item, str) for item in authorization_effects
    ):
        report.error(path, "risk.explicit_authorization_effects must be a string array")
        authorization_effects = []

    result = data.get("result")
    if not isinstance(result, dict):
        report.error(path, "result must be an object")
    else:
        require_fields(
            result,
            {
                "allowed_outcomes",
                "low_quality_capture",
                "unknown_command_effect",
            },
            path,
            report,
        )
        allow_only_fields(
            result,
            {
                "allowed_outcomes",
                "low_quality_capture",
                "unknown_command_effect",
            },
            path,
            report,
        )
        outcomes = result.get("allowed_outcomes")
        if not isinstance(outcomes, list) or not all(
            isinstance(item, str) for item in outcomes
        ):
            report.error(path, "result.allowed_outcomes must be a string array")
        else:
            missing = REQUIRED_OUTCOMES - set(outcomes)
            if missing:
                report.error(
                    path,
                    "result.allowed_outcomes is missing: " + ", ".join(sorted(missing)),
                )
        if result.get("low_quality_capture") != "INCONCLUSIVE_VISUAL":
            report.error(path, "low-quality captures must map to INCONCLUSIVE_VISUAL")
        if result.get("unknown_command_effect") != "INCONCLUSIVE_TIMING":
            report.error(
                path, "unknown command effects must map to INCONCLUSIVE_TIMING"
            )

    return {
        "thresholds": thresholds,
        "timing": timing,
        "blocked_keys": set(blocked_keys),
        "authorization_effects": set(authorization_effects),
    }


def validate_perception_policy(
    data: dict[str, Any],
    path: Path,
    policy: dict[str, Any],
    report: Report,
) -> None:
    require_schema_version(data, path, report)
    require_fields(
        data,
        {"schema_version", "normalization", "quality_gate", "freshness", "fusion"},
        path,
        report,
    )
    allow_only_fields(
        data,
        {
            "$schema",
            "schema_version",
            "normalization",
            "quality_gate",
            "freshness",
            "fusion",
        },
        path,
        report,
    )
    normalization = data.get("normalization")
    if not isinstance(normalization, dict):
        report.error(path, "normalization must be an object")
    else:
        require_fields(
            normalization,
            {
                "require_tv_panel_detection",
                "correct_perspective",
                "canonical_resolution",
                "mask_dynamic_regions",
            },
            path,
            report,
        )
        allow_only_fields(
            normalization,
            {
                "require_tv_panel_detection",
                "correct_perspective",
                "canonical_resolution",
                "mask_dynamic_regions",
            },
            path,
            report,
        )
        if normalization.get("require_tv_panel_detection") is not True:
            report.error(path, "TV panel detection must be required")
        if not isinstance(normalization.get("correct_perspective"), bool):
            report.error(path, "correct_perspective must be boolean")
        if normalization.get("mask_dynamic_regions") is not True:
            report.error(path, "dynamic-region masking must be required")
        resolution = normalization.get("canonical_resolution")
        if (
            not isinstance(resolution, list)
            or len(resolution) != 2
            or any(
                not isinstance(item, int) or isinstance(item, bool) or item <= 0
                for item in resolution
            )
        ):
            report.error(
                path, "canonical_resolution must contain two positive integers"
            )

    quality_gate = data.get("quality_gate")
    if not isinstance(quality_gate, dict):
        report.error(path, "quality_gate must be an object")
    else:
        require_fields(
            quality_gate,
            {"calibrated", "metrics", "on_failure"},
            path,
            report,
        )
        allow_only_fields(
            quality_gate,
            {"calibrated", "metrics", "on_failure"},
            path,
            report,
        )
        calibrated = quality_gate.get("calibrated")
        if not isinstance(calibrated, bool):
            report.error(path, "quality_gate.calibrated must be boolean")
        elif not calibrated:
            report.block(
                path,
                "image-quality thresholds are not calibrated; device execution "
                "must remain blocked",
            )
        metrics = quality_gate.get("metrics")
        metric_names = {
            "panel_coverage_min",
            "sharpness_min",
            "underexposed_fraction_max",
            "overexposed_fraction_max",
            "glare_fraction_max",
        }
        if not isinstance(metrics, dict):
            report.error(path, "quality_gate.metrics must be an object")
        else:
            require_fields(metrics, metric_names, path, report)
            allow_only_fields(metrics, metric_names, path, report)
            for name in metric_names:
                value = metrics.get(name)
                if value is None and not calibrated:
                    continue
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value < 0
                    or name == "panel_coverage_min"
                    and value > 1
                    or name.endswith("_fraction_max")
                    and value > 1
                ):
                    report.error(path, f"quality metric {name} is invalid")
        if quality_gate.get("on_failure") != "INCONCLUSIVE_VISUAL":
            report.error(path, "quality-gate failure must be INCONCLUSIVE_VISUAL")

    freshness = data.get("freshness")
    if not isinstance(freshness, dict):
        report.error(path, "freshness must be an object")
    else:
        require_fields(
            freshness,
            {
                "require_distinct_hashes",
                "prefer_frame_id",
                "prefer_acquired_at",
                "minimum_distinct_frames",
                "on_untrusted_causality",
            },
            path,
            report,
        )
        allow_only_fields(
            freshness,
            {
                "require_distinct_hashes",
                "prefer_frame_id",
                "prefer_acquired_at",
                "minimum_distinct_frames",
                "on_untrusted_causality",
            },
            path,
            report,
        )
        if freshness.get("require_distinct_hashes") is not True:
            report.error(path, "distinct frame hashes must be required")
        for field in ("prefer_frame_id", "prefer_acquired_at"):
            if not isinstance(freshness.get(field), bool):
                report.error(path, f"freshness.{field} must be boolean")
        minimum_frames = freshness.get("minimum_distinct_frames")
        if (
            not isinstance(minimum_frames, int)
            or isinstance(minimum_frames, bool)
            or minimum_frames < 2
        ):
            report.error(path, "minimum_distinct_frames must be at least 2")
        policy_frames = policy.get("thresholds", {}).get("consensus_frames")
        if (
            isinstance(minimum_frames, int)
            and not isinstance(minimum_frames, bool)
            and isinstance(policy_frames, int)
            and minimum_frames < policy_frames
        ):
            report.error(
                path,
                "minimum_distinct_frames is below the global consensus policy",
            )
        if freshness.get("on_untrusted_causality") != "INCONCLUSIVE_TIMING":
            report.error(
                path, "untrusted capture causality must be INCONCLUSIVE_TIMING"
            )

    fusion = data.get("fusion")
    if not isinstance(fusion, dict):
        report.error(path, "fusion must be an object")
    else:
        require_fields(
            fusion,
            {
                "minimum_distinct_channels",
                "require_forbidden_absence",
                "use_vlm_as_execution_oracle",
            },
            path,
            report,
        )
        allow_only_fields(
            fusion,
            {
                "minimum_distinct_channels",
                "require_forbidden_absence",
                "use_vlm_as_execution_oracle",
            },
            path,
            report,
        )
        channels = fusion.get("minimum_distinct_channels")
        policy_channels = policy.get("thresholds", {}).get(
            "required_distinct_evidence_channels"
        )
        if not isinstance(channels, int) or isinstance(channels, bool) or channels < 2:
            report.error(path, "minimum_distinct_channels must be at least 2")
        elif isinstance(policy_channels, int) and channels < policy_channels:
            report.error(
                path,
                "minimum_distinct_channels is below the global safety policy",
            )
        if fusion.get("require_forbidden_absence") is not True:
            report.error(path, "forbidden-evidence absence must be required")
        if fusion.get("use_vlm_as_execution_oracle") is not False:
            report.error(path, "a VLM must not be the execution oracle")


def validate_menu(
    data: dict[str, Any],
    path: Path,
    policy: dict[str, Any],
    latencies: dict[str, float],
    registered_keys: dict[str, dict[str, Any]],
    report: Report,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    require_schema_version(data, path, report)
    require_fields(data, {"schema_version", "states", "transitions"}, path, report)
    allow_only_fields(
        data,
        {"$schema", "schema_version", "states", "transitions"},
        path,
        report,
    )
    state_items = data.get("states")
    transition_items = data.get("transitions")
    if not isinstance(state_items, list):
        report.error(path, "states must be an array")
        state_items = []
    if not isinstance(transition_items, list):
        report.error(path, "transitions must be an array")
        transition_items = []

    states: dict[str, dict[str, Any]] = {}
    for index, state in enumerate(state_items):
        location = f"{path}#states[{index}]"
        if not isinstance(state, dict):
            report.error(location, "state must be an object")
            continue
        require_fields(
            state,
            {"id", "ui_id", "stable_anchor", "ephemeral", "recognition_id"},
            location,
            report,
        )
        allow_only_fields(
            state,
            {
                "id",
                "ui_id",
                "stable_anchor",
                "ephemeral",
                "conservative_timeout_ms",
                "expiry_state",
                "recognition_id",
            },
            location,
            report,
        )
        state_id = state.get("id")
        if not valid_id(state_id):
            report.error(location, "invalid state id")
            continue
        if state_id in states:
            report.error(location, f"duplicate state id {state_id}")
            continue
        states[state_id] = state
        if not valid_id(state.get("ui_id")):
            report.error(location, "ui_id must be a valid id")
        recognition_id = state.get("recognition_id")
        if not valid_id(recognition_id):
            report.error(location, "recognition_id must be a valid id")
        elif recognition_id != state_id:
            report.error(
                location,
                "recognition_id must equal the atomic state id in schema version 1",
            )
        if not isinstance(state.get("stable_anchor"), bool):
            report.error(location, "stable_anchor must be boolean")
        if not isinstance(state.get("ephemeral"), bool):
            report.error(location, "ephemeral must be boolean")
        if state.get("ephemeral"):
            positive_number(
                state.get("conservative_timeout_ms"),
                path,
                f"{state_id}.conservative_timeout_ms",
                report,
            )
            if not valid_id(state.get("expiry_state")):
                report.error(location, "ephemeral state requires expiry_state")

    for state_id, state in states.items():
        expiry = state.get("expiry_state")
        if expiry is not None and (not valid_id(expiry) or expiry not in states):
            report.error(path, f"state {state_id} has unknown expiry_state {expiry}")

    transitions: dict[str, dict[str, Any]] = {}
    outgoing: dict[str, list[dict[str, Any]]] = {state_id: [] for state_id in states}
    blocked_keys = policy.get("blocked_keys", set())
    authorization_effects = policy.get("authorization_effects", set())
    risk_rank = {
        "reversible-navigation": 1,
        "setting-change": 2,
        "commit": 3,
        "destructive": 4,
    }
    for index, transition in enumerate(transition_items):
        location = f"{path}#transitions[{index}]"
        if not isinstance(transition, dict):
            report.error(location, "transition must be an object")
            continue
        require_fields(
            transition,
            {
                "id",
                "from",
                "key",
                "to",
                "effect",
                "risk",
                "settle_ms",
                "deadline_ms",
                "retry",
                "starts_or_renews_lease",
                "recovery",
            },
            location,
            report,
        )
        allow_only_fields(
            transition,
            {
                "id",
                "from",
                "key",
                "to",
                "effect",
                "risk",
                "settle_ms",
                "deadline_ms",
                "retry",
                "starts_or_renews_lease",
                "recovery",
                "requires_explicit_authorization",
            },
            location,
            report,
        )
        transition_id = transition.get("id")
        if not valid_id(transition_id):
            report.error(location, "invalid transition id")
            continue
        if transition_id in transitions:
            report.error(location, f"duplicate transition id {transition_id}")
            continue
        transitions[transition_id] = transition
        source = transition.get("from")
        target = transition.get("to")
        if not valid_id(source):
            report.error(location, "from must be a valid state id")
        elif source not in states:
            report.error(location, f"unknown source state {source}")
        else:
            outgoing[source].append(transition)
        if not valid_id(target):
            report.error(location, "to must be a valid state id")
        elif target not in states:
            report.error(location, f"unknown target state {target}")
        key = transition.get("key")
        if not isinstance(key, str) or not KEY_RE.fullmatch(key):
            report.error(location, "key must be one atomic uppercase key")
        elif key not in registered_keys:
            report.error(
                location,
                f"key {key} is not registered in commands.remote_input.key_catalog",
            )
        elif registered_keys[key].get("enabled") is not True:
            report.error(location, f"registered key {key} is disabled")
        elif key in blocked_keys:
            report.error(location, f"key {key} is blocked by safety policy")

        settle = transition.get("settle_ms")
        if not isinstance(settle, dict):
            report.error(location, "settle_ms must be an object")
            settle_max = None
        else:
            require_fields(settle, {"min", "max"}, location, report)
            allow_only_fields(settle, {"min", "max"}, location, report)
            settle_min = positive_number(
                settle.get("min"),
                path,
                f"{transition_id}.settle_ms.min",
                report,
                allow_zero=True,
            )
            settle_max = positive_number(
                settle.get("max"),
                path,
                f"{transition_id}.settle_ms.max",
                report,
            )
            if (
                settle_min is not None
                and settle_max is not None
                and settle_min > settle_max
            ):
                report.error(location, "settle_ms.min must not exceed max")
        calibrated_render = latencies.get("render")
        effective_settle = (
            max(settle_max, calibrated_render)
            if settle_max is not None
            and isinstance(calibrated_render, (int, float))
            and not isinstance(calibrated_render, bool)
            and math.isfinite(calibrated_render)
            else settle_max
        )
        deadline = positive_number(
            transition.get("deadline_ms"),
            path,
            f"{transition_id}.deadline_ms",
            report,
        )
        if (
            deadline is not None
            and effective_settle is not None
            and deadline < effective_settle
        ):
            report.error(
                location,
                "deadline_ms must cover the larger of transition settle and "
                "calibrated render p99",
            )
        atomic_budget_values = [
            latencies.get("remote"),
            effective_settle,
            latencies.get("capture"),
            latencies.get("perception"),
        ]
        if deadline is not None and all(
            isinstance(item, (int, float))
            and not isinstance(item, bool)
            and math.isfinite(item)
            for item in atomic_budget_values
        ):
            atomic_budget = sum(float(item) for item in atomic_budget_values)
            if deadline < atomic_budget:
                report.error(
                    location,
                    f"deadline_ms must cover the calibrated atomic budget of "
                    f"{math.ceil(atomic_budget)} ms",
                )

        retry = transition.get("retry")
        if not isinstance(retry, str) or retry not in {
            "never",
            "source-reconfirmed-only",
        }:
            report.error(location, "retry must be never or source-reconfirmed-only")
        risk = transition.get("risk")
        effect = transition.get("effect")
        risk_is_valid = isinstance(risk, str) and risk in risk_rank
        if not risk_is_valid:
            report.error(location, f"invalid risk {risk}")
        elif isinstance(key, str) and key in registered_keys:
            key_risk = registered_keys[key].get("risk")
            if key_risk in risk_rank and risk_rank[risk] < risk_rank[key_risk]:
                report.error(
                    location,
                    f"transition risk {risk} is below registered key risk {key_risk}",
                )
        effect_is_valid = valid_id(effect)
        if not effect_is_valid:
            report.error(location, "effect must be a valid id")
        if not isinstance(transition.get("starts_or_renews_lease"), bool):
            report.error(location, "starts_or_renews_lease must be boolean")
        if not isinstance(transition.get("recovery"), bool):
            report.error(location, "recovery must be boolean")
        if "requires_explicit_authorization" in transition and not isinstance(
            transition["requires_explicit_authorization"], bool
        ):
            report.error(location, "requires_explicit_authorization must be boolean")
        intrinsic_high_risk = is_intrinsic_high_risk(key, effect)
        if intrinsic_high_risk and risk != "destructive":
            report.error(
                location,
                "intrinsically high-risk key/effect must use risk=destructive",
            )
        needs_authorization = (
            intrinsic_high_risk
            or (risk_is_valid and risk in {"commit", "destructive"})
            or (effect_is_valid and effect in authorization_effects)
        )
        if (
            needs_authorization
            and transition.get("requires_explicit_authorization") is not True
        ):
            report.error(
                location,
                "high-risk transition must require explicit authorization",
            )
        activation_key = isinstance(key, str) and key in {"OK", "ENTER"}
        state_changing_risk = risk_is_valid and risk in {
            "setting-change",
            "commit",
            "destructive",
        }
        if (activation_key or state_changing_risk) and retry != "never":
            report.error(
                location,
                "activation or state-changing transition must use retry=never",
            )
        if transition.get("recovery") is True and risk != "reversible-navigation":
            report.error(
                location,
                "recovery transitions must be reversible-navigation",
            )

    anchors = {
        state_id for state_id, state in states.items() if state.get("stable_anchor")
    }
    if not anchors:
        report.error(path, "at least one stable anchor is required")
    reachable = set(anchors)
    queue: deque[str] = deque(anchors)
    while queue:
        source = queue.popleft()
        for transition in outgoing.get(source, []):
            target = transition.get("to")
            if valid_id(target) and target in states and target not in reachable:
                reachable.add(target)
                queue.append(target)
    for state_id in states:
        if state_id not in reachable:
            report.warn(path, f"state {state_id} is not reachable from a stable anchor")

    recovery_outgoing: dict[str, list[str]] = {state_id: [] for state_id in states}
    for transition in transitions.values():
        source = transition.get("from")
        target = transition.get("to")
        if (
            transition.get("recovery") is True
            and valid_id(source)
            and valid_id(target)
            and source in states
            and target in states
        ):
            recovery_outgoing[source].append(target)

    def recovery_reaches_anchor(start: str) -> bool:
        pending: deque[str] = deque([start])
        visited: set[str] = set()
        while pending:
            current = pending.popleft()
            if current in visited:
                continue
            visited.add(current)
            if current in anchors and current != start:
                return True
            pending.extend(recovery_outgoing.get(current, []))
        return False

    safety_margin = policy.get("timing", {}).get("min_safety_margin_ms")
    for state_id, state in states.items():
        if not state.get("ephemeral"):
            continue
        if not recovery_reaches_anchor(state_id):
            report.error(
                path,
                f"ephemeral state {state_id} has no finite recovery path to a "
                "stable anchor",
            )
        timeout = state.get("conservative_timeout_ms")
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool):
            for transition in outgoing.get(state_id, []):
                settle = transition.get("settle_ms", {})
                transition_settle = (
                    settle.get("max") if isinstance(settle, dict) else None
                )
                calibrated_render = latencies.get("render")
                effective_settle = (
                    max(transition_settle, calibrated_render)
                    if isinstance(transition_settle, (int, float))
                    and not isinstance(transition_settle, bool)
                    and isinstance(calibrated_render, (int, float))
                    and not isinstance(calibrated_render, bool)
                    and math.isfinite(transition_settle)
                    and math.isfinite(calibrated_render)
                    else transition_settle
                )
                budget_values = [
                    latencies.get("remote"),
                    effective_settle,
                    latencies.get("capture"),
                    latencies.get("perception"),
                    safety_margin,
                ]
                if all(
                    isinstance(item, (int, float)) and not isinstance(item, bool)
                    for item in budget_values
                ):
                    budget = sum(float(item) for item in budget_values)
                    if budget >= timeout:
                        report.error(
                            path,
                            f"transition {transition.get('id')} needs about "
                            f"{int(budget)} ms but state {state_id} has only "
                            f"{timeout} ms conservative lifetime",
                        )
    return states, transitions


def valid_roi(value: Any) -> bool:
    if not isinstance(value, list) or len(value) != 4:
        return False
    if any(
        isinstance(item, bool) or not isinstance(item, (int, float)) for item in value
    ):
        return False
    x, y, width, height = (float(item) for item in value)
    if not all(math.isfinite(item) for item in (x, y, width, height)):
        return False
    return (
        0 <= x <= 1
        and 0 <= y <= 1
        and 0 < width <= 1
        and 0 < height <= 1
        and x + width <= 1.000001
        and y + height <= 1.000001
    )


def collect_evidence_registry(
    ui_dirs: list[Path], report: Report
) -> tuple[set[str], set[str]]:
    registry: dict[str, str] = {}
    visual_state_ids: set[str] = set()
    for ui_dir in ui_dirs:
        profile_path = ui_dir / "profile.json"
        try:
            profile = json.loads(
                profile_path.read_text(encoding="utf-8"),
                parse_constant=reject_nonfinite_json,
            )
        except (OSError, UnicodeError, ValueError):
            continue
        if not isinstance(profile, dict):
            continue
        evidence_items: list[Any] = []
        detectors = profile.get("detectors")
        if isinstance(detectors, list):
            evidence_items.extend(detectors)
        profile_states = profile.get("states")
        if isinstance(profile_states, dict):
            visual_state_ids.update(
                state_id for state_id in profile_states if valid_id(state_id)
            )
            for recognition in profile_states.values():
                if isinstance(recognition, dict) and isinstance(
                    recognition.get("required_evidence"), list
                ):
                    evidence_items.extend(recognition["required_evidence"])
        for evidence in evidence_items:
            if not isinstance(evidence, dict) or not valid_id(evidence.get("id")):
                continue
            evidence_id = evidence["id"]
            signature = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            previous = registry.get(evidence_id)
            if previous is not None and previous != signature:
                report.error(
                    profile_path,
                    f"evidence id {evidence_id} has conflicting definitions",
                )
            else:
                registry[evidence_id] = signature
    return set(registry), visual_state_ids


def validate_fixture_manifest(
    data: dict[str, Any],
    path: Path,
    root: Path,
    states: dict[str, dict[str, Any]],
    report: Report,
) -> dict[str, dict[str, Any]]:
    require_schema_version(data, path, report)
    require_fields(data, {"schema_version", "assets"}, path, report)
    allow_only_fields(
        data,
        {"$schema", "schema_version", "assets", "asset_example"},
        path,
        report,
    )
    items = data.get("assets")
    if not isinstance(items, list):
        report.error(path, "assets must be an array")
        return {}
    if not items:
        report.block(path, "no reference assets are registered")
    assets: dict[str, dict[str, Any]] = {}
    for index, asset in enumerate(items):
        location = f"{path}#assets[{index}]"
        if not isinstance(asset, dict):
            report.error(location, "asset must be an object")
            continue
        require_fields(
            asset,
            {
                "id",
                "path",
                "state_id",
                "role",
                "model",
                "firmware",
                "locale",
                "theme",
                "resolution",
                "sha256",
            },
            location,
            report,
        )
        allow_only_fields(
            asset,
            {
                "id",
                "path",
                "state_id",
                "role",
                "model",
                "firmware",
                "locale",
                "theme",
                "resolution",
                "sha256",
            },
            location,
            report,
        )
        asset_id = asset.get("id")
        if not valid_id(asset_id):
            report.error(location, "invalid asset id")
            continue
        if asset_id in assets:
            report.error(location, f"duplicate asset id {asset_id}")
            continue
        assets[asset_id] = asset
        role = asset.get("role")
        if not isinstance(role, str) or role not in {
            "positive",
            "hard-negative",
            "mask",
        }:
            report.error(location, "role must be positive, hard-negative, or mask")
        asset_state = asset.get("state_id")
        if not valid_id(asset_state) or asset_state not in states:
            report.error(location, f"unknown state_id {asset_state}")
        for field in ("model", "firmware", "locale", "theme", "resolution"):
            if not isinstance(asset.get(field), str) or not asset[field]:
                report.error(location, f"{field} must be a non-empty string")
        asset_path = resolve_relative(
            root, asset.get("path"), path, "asset.path", report
        )
        if asset_path is not None:
            if not asset_path.is_file():
                report.error(
                    location, f"asset file does not exist: {asset.get('path')}"
                )
            else:
                expected_hash = asset.get("sha256")
                if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(
                    expected_hash
                ):
                    report.error(location, "sha256 must be 64 lowercase hex characters")
                else:
                    try:
                        actual_hash = hashlib.sha256(
                            asset_path.read_bytes()
                        ).hexdigest()
                    except OSError as exc:
                        report.error(location, f"cannot read asset: {exc}")
                    else:
                        if actual_hash != expected_hash:
                            report.error(
                                location, "sha256 does not match asset content"
                            )
    return assets


def validate_ui_pack(
    ui_dir: Path,
    states: dict[str, dict[str, Any]],
    transitions: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]],
    global_evidence_ids: set[str],
    device_identity: dict[str, Any],
    policy: dict[str, Any],
    report: Report,
) -> None:
    profile_path = ui_dir / "profile.json"
    cases_path = ui_dir / "cases.json"
    notes_path = ui_dir / "qa-notes.md"
    profile = load_json(profile_path, report)
    cases_data = load_json(cases_path, report)
    if not notes_path.is_file():
        report.error(notes_path, "qa-notes.md is required")
    else:
        try:
            notes = notes_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            report.error(notes_path, f"cannot read qa-notes.md: {exc}")
        else:
            if not notes.strip():
                report.error(notes_path, "qa-notes.md must not be empty")

    if profile is None or cases_data is None:
        return
    require_schema_version(profile, profile_path, report)
    require_schema_version(cases_data, cases_path, report)
    require_fields(
        profile,
        {
            "schema_version",
            "ui_id",
            "display_name",
            "applies_to",
            "detectors",
            "states",
        },
        profile_path,
        report,
    )
    allow_only_fields(
        profile,
        {
            "$schema",
            "schema_version",
            "ui_id",
            "display_name",
            "applies_to",
            "detectors",
            "states",
        },
        profile_path,
        report,
    )
    require_fields(
        cases_data,
        {"schema_version", "suite_id", "ui_id", "cases"},
        cases_path,
        report,
    )
    allow_only_fields(
        cases_data,
        {"$schema", "schema_version", "suite_id", "ui_id", "cases"},
        cases_path,
        report,
    )
    ui_id = profile.get("ui_id")
    if not valid_id(ui_id):
        report.error(profile_path, "invalid ui_id")
        return
    if ui_id != ui_dir.name:
        report.error(profile_path, "ui_id must match its directory name")
    if cases_data.get("ui_id") != ui_id:
        report.error(cases_path, "cases ui_id must match profile ui_id")
    if not valid_id(cases_data.get("suite_id")):
        report.error(cases_path, "invalid suite_id")
    if (
        not isinstance(profile.get("display_name"), str)
        or not profile["display_name"].strip()
    ):
        report.error(profile_path, "display_name must be a non-empty string")
    applies_to = profile.get("applies_to")
    if not isinstance(applies_to, dict):
        report.error(profile_path, "applies_to must be an object")
    else:
        applicability_fields = (
            "models",
            "firmwares",
            "locales",
            "themes",
            "resolutions",
        )
        require_fields(applies_to, set(applicability_fields), profile_path, report)
        allow_only_fields(
            applies_to,
            set(applicability_fields),
            profile_path,
            report,
        )
        for field in applicability_fields:
            values = applies_to.get(field)
            if not isinstance(values, list) or not all(
                isinstance(item, str) and item for item in values
            ):
                report.error(
                    profile_path,
                    f"applies_to.{field} must be a string array",
                )
            elif not values:
                report.block(profile_path, f"applies_to.{field} is empty")
        resolution = device_identity.get("resolution")
        actual_values = {
            "models": device_identity.get("model"),
            "firmwares": device_identity.get("firmware"),
            "locales": device_identity.get("locale"),
            "themes": device_identity.get("theme"),
            "resolutions": (
                f"{resolution.get('width')}x{resolution.get('height')}"
                if isinstance(resolution, dict)
                and isinstance(resolution.get("width"), int)
                and isinstance(resolution.get("height"), int)
                else None
            ),
        }
        for field, actual in actual_values.items():
            supported = applies_to.get(field)
            if (
                isinstance(supported, list)
                and supported
                and isinstance(actual, str)
                and "*" not in supported
                and actual not in supported
            ):
                report.error(
                    profile_path,
                    f"UI Pack does not apply to device {field} value {actual}",
                )

    referenced_assets: set[str] = set()
    detectors = profile.get("detectors")
    if not isinstance(detectors, list):
        report.error(profile_path, "detectors must be an array")
        detectors = []
    for index, detector in enumerate(detectors):
        location = f"{profile_path}#detectors[{index}]"
        if not isinstance(detector, dict):
            report.error(location, "detector must be an object")
            continue
        require_fields(
            detector,
            {"id", "channel", "roi_norm", "matcher"},
            location,
            report,
        )
        allow_only_fields(
            detector,
            {"id", "channel", "roi_norm", "matcher", "reference_assets"},
            location,
            report,
        )
        detector_id = detector.get("id")
        if not valid_id(detector_id):
            report.error(location, "detector has an invalid id")
        channel = detector.get("channel")
        if not isinstance(channel, str) or channel not in ALLOWED_CHANNELS:
            report.error(location, f"unsupported evidence channel {channel}")
        if not valid_roi(detector.get("roi_norm")):
            report.error(location, "detector has invalid roi_norm")
        matcher = detector.get("matcher")
        if not isinstance(matcher, dict) or not isinstance(matcher.get("type"), str):
            report.error(location, "detector needs matcher.type")
        references = detector.get("reference_assets", [])
        if not isinstance(references, list) or not all(
            valid_id(item) for item in references
        ):
            report.error(location, "reference_assets must contain valid IDs")
        else:
            referenced_assets.update(references)

    required_channels = policy.get("thresholds", {}).get(
        "required_distinct_evidence_channels", 2
    )
    global_min_confidence = policy.get("thresholds", {}).get(
        "min_state_confidence", 0.9
    )
    global_min_margin = policy.get("thresholds", {}).get("min_candidate_margin", 0.1)
    profile_states = profile.get("states")
    if not isinstance(profile_states, dict):
        report.error(profile_path, "states must be an object")
        profile_states = {}
    if not profile_states:
        report.block(profile_path, "UI Pack has no visual states yet")

    for state_id, recognition in profile_states.items():
        location = f"{profile_path}#states.{state_id}"
        if state_id not in states:
            report.error(location, "visual state does not exist in menu tree")
        elif states[state_id].get("ui_id") != ui_id:
            report.error(location, "menu state belongs to a different ui_id")
        if not isinstance(recognition, dict):
            report.error(location, "state recognition must be an object")
            continue
        require_fields(
            recognition,
            {
                "required_evidence",
                "forbidden_evidence",
                "dynamic_masks",
                "min_confidence",
                "min_candidate_margin",
            },
            location,
            report,
        )
        allow_only_fields(
            recognition,
            {
                "required_evidence",
                "forbidden_evidence",
                "dynamic_masks",
                "min_confidence",
                "min_candidate_margin",
            },
            location,
            report,
        )
        evidence_items = recognition.get("required_evidence")
        if not isinstance(evidence_items, list):
            report.error(location, "required_evidence must be an array")
            evidence_items = []
        channels: set[str] = set()
        evidence_ids: set[str] = set()
        for evidence in evidence_items:
            if not isinstance(evidence, dict):
                report.error(location, "evidence must be an object")
                continue
            require_fields(
                evidence,
                {"id", "channel", "roi_norm", "matcher"},
                location,
                report,
            )
            allow_only_fields(
                evidence,
                {"id", "channel", "roi_norm", "matcher", "reference_assets"},
                location,
                report,
            )
            evidence_id = evidence.get("id")
            if not valid_id(evidence_id):
                report.error(location, "evidence has an invalid id")
            elif evidence_id in evidence_ids:
                report.error(location, f"duplicate evidence id {evidence_id}")
            else:
                evidence_ids.add(evidence_id)
            channel = evidence.get("channel")
            if not isinstance(channel, str) or channel not in ALLOWED_CHANNELS:
                report.error(location, f"unsupported evidence channel {channel}")
            else:
                channels.add(channel)
            if not valid_roi(evidence.get("roi_norm")):
                report.error(location, f"evidence {evidence_id} has invalid roi_norm")
            matcher = evidence.get("matcher")
            if not isinstance(matcher, dict) or not isinstance(
                matcher.get("type"), str
            ):
                report.error(location, f"evidence {evidence_id} needs matcher.type")
            references = evidence.get("reference_assets", [])
            if not isinstance(references, list) or not all(
                valid_id(item) for item in references
            ):
                report.error(location, "reference_assets must contain valid IDs")
            else:
                referenced_assets.update(references)
        if len(channels) < required_channels:
            report.error(
                location,
                f"state needs {required_channels} independent evidence channels; "
                f"found {len(channels)}",
            )
        forbidden_evidence = recognition.get("forbidden_evidence")
        if not isinstance(forbidden_evidence, list) or not all(
            valid_id(item) for item in forbidden_evidence
        ):
            report.error(location, "forbidden_evidence must contain valid IDs")
        else:
            contradictory_evidence = set(forbidden_evidence) & evidence_ids
            if contradictory_evidence:
                report.error(
                    location,
                    "evidence cannot be both required and forbidden: "
                    + ", ".join(sorted(contradictory_evidence)),
                )
            missing_evidence = set(forbidden_evidence) - global_evidence_ids
            if missing_evidence:
                report.error(
                    location,
                    "unknown forbidden evidence IDs: "
                    + ", ".join(sorted(missing_evidence)),
                )
        dynamic_masks = recognition.get("dynamic_masks")
        if not isinstance(dynamic_masks, list):
            report.error(location, "dynamic_masks must be an array")
        else:
            for mask in dynamic_masks:
                if not valid_roi(mask):
                    report.error(location, "dynamic_masks contains an invalid ROI")
        min_confidence = ratio(
            recognition.get("min_confidence"),
            profile_path,
            f"{state_id}.min_confidence",
            report,
        )
        if (
            min_confidence is not None
            and isinstance(global_min_confidence, (int, float))
            and min_confidence < global_min_confidence
        ):
            report.error(location, "state confidence is below the global policy")
        min_margin = ratio(
            recognition.get("min_candidate_margin"),
            profile_path,
            f"{state_id}.min_candidate_margin",
            report,
        )
        if (
            min_margin is not None
            and isinstance(global_min_margin, (int, float))
            and min_margin < global_min_margin
        ):
            report.error(location, "candidate margin is below the global policy")

    missing_assets = referenced_assets - set(assets)
    if missing_assets:
        report.error(
            profile_path,
            "unknown reference asset IDs: " + ", ".join(sorted(missing_assets)),
        )
    owned_states = {
        state_id for state_id, state in states.items() if state.get("ui_id") == ui_id
    }
    for state_id in sorted(owned_states - set(profile_states)):
        report.error(profile_path, f"menu state {state_id} has no visual definition")

    cases = cases_data.get("cases")
    if not isinstance(cases, list):
        report.error(cases_path, "cases must be an array")
        return
    if not cases:
        report.warn(cases_path, "UI Pack has no QA cases yet")
    seen_case_ids: set[str] = set()
    risk_rank = {
        "observation-only": 0,
        "reversible": 1,
        "setting-change": 2,
        "destructive": 4,
    }
    transition_rank = {
        "reversible-navigation": 1,
        "setting-change": 2,
        "commit": 3,
        "destructive": 4,
    }
    for index, case in enumerate(cases):
        location = f"{cases_path}#cases[{index}]"
        if not isinstance(case, dict):
            report.error(location, "case must be an object")
            continue
        require_fields(
            case,
            {
                "id",
                "title",
                "severity",
                "risk",
                "preconditions",
                "steps",
                "assertions",
                "cleanup",
                "result_policy",
            },
            location,
            report,
        )
        allow_only_fields(
            case,
            {
                "id",
                "title",
                "severity",
                "risk",
                "preconditions",
                "steps",
                "assertions",
                "cleanup",
                "result_policy",
            },
            location,
            report,
        )
        case_id = case.get("id")
        if not valid_id(case_id):
            report.error(location, "invalid case id")
        elif case_id in seen_case_ids:
            report.error(location, f"duplicate case id {case_id}")
        else:
            seen_case_ids.add(case_id)
        if not isinstance(case.get("title"), str) or not case["title"].strip():
            report.error(location, "title must be a non-empty string")
        severity = case.get("severity")
        if not isinstance(severity, str) or severity not in {
            "minor",
            "major",
            "critical",
        }:
            report.error(location, "severity must be minor, major, or critical")
        preconditions = case.get("preconditions")
        if not isinstance(preconditions, dict):
            report.error(location, "preconditions must be an object")
        else:
            require_fields(preconditions, {"anchor_state"}, location, report)
            if "no_modal" in preconditions and not isinstance(
                preconditions["no_modal"], bool
            ):
                report.error(location, "preconditions.no_modal must be boolean")
        current = (
            preconditions.get("anchor_state")
            if isinstance(preconditions, dict)
            else None
        )
        if not valid_id(current) or current not in states:
            report.error(location, f"unknown anchor state {current}")
        elif not states[current].get("stable_anchor"):
            report.error(location, f"precondition {current} is not a stable anchor")
        original_anchor = current if valid_id(current) else None
        max_transition_risk = 0
        executed_transition_ids: list[str] = []
        steps = case.get("steps")
        if not isinstance(steps, list) or not steps:
            report.error(location, "case needs at least one step")
            steps = []
        for step_index, step in enumerate(steps):
            step_location = f"{location}.steps[{step_index}]"
            if not isinstance(step, dict):
                report.error(step_location, "step must be an object")
                continue
            require_fields(
                step,
                {"transition", "expect_state", "within_ms"},
                step_location,
                report,
            )
            allow_only_fields(
                step,
                {"transition", "expect_state", "within_ms"},
                step_location,
                report,
            )
            transition_id = step.get("transition")
            transition = (
                transitions.get(transition_id) if valid_id(transition_id) else None
            )
            if transition is None:
                report.error(step_location, f"unknown transition {transition_id}")
                continue
            executed_transition_ids.append(transition_id)
            if current is not None and transition.get("from") != current:
                report.error(
                    step_location,
                    f"transition starts at {transition.get('from')}, not {current}",
                )
            expected = step.get("expect_state")
            if not valid_id(expected) or expected not in states:
                report.error(step_location, f"unknown expect_state {expected}")
            if expected != transition.get("to"):
                report.error(
                    step_location,
                    f"expect_state must be transition target {transition.get('to')}",
                )
            target = transition.get("to")
            current = target if valid_id(target) else None
            within = step.get("within_ms")
            deadline = transition.get("deadline_ms")
            if not isinstance(within, int) or isinstance(within, bool) or within <= 0:
                report.error(step_location, "within_ms must be a positive integer")
            elif isinstance(deadline, (int, float)) and within < deadline:
                report.error(
                    step_location,
                    "within_ms is shorter than the transition deadline",
                )
            max_transition_risk = max(
                max_transition_risk,
                transition_rank.get(transition.get("risk"), 4)
                if isinstance(transition.get("risk"), str)
                else 4,
            )

        case_risk = case.get("risk")
        if not isinstance(case_risk, str) or case_risk not in risk_rank:
            report.error(location, f"invalid case risk {case_risk}")
        elif risk_rank[case_risk] < max_transition_risk:
            report.error(location, "case risk understates one or more transitions")

        assertions = case.get("assertions")
        if not isinstance(assertions, list):
            report.error(location, "assertions must be an array")
            assertions = []
        elif not assertions:
            report.error(location, "at least one assertion is required")
        for assertion_index, assertion in enumerate(assertions):
            assertion_location = f"{location}.assertions[{assertion_index}]"
            if not isinstance(assertion, dict):
                report.error(assertion_location, "assertion must be an object")
                continue
            assertion_type = assertion.get("type")
            if (
                not isinstance(assertion_type, str)
                or assertion_type not in ASSERTION_TYPES
            ):
                report.error(assertion_location, "unsupported assertion type")
                continue
            if assertion_type == "state":
                expected_state = assertion.get("expected")
                if not valid_id(expected_state) or expected_state not in states:
                    report.error(
                        assertion_location,
                        "state assertion requires a known expected state",
                    )
                elif expected_state != current:
                    report.error(
                        assertion_location,
                        "state assertion must match the final test state before cleanup",
                    )
            elif assertion_type in {
                "evidence-present",
                "forbidden-evidence-absent",
            }:
                evidence_ids = assertion.get("ids")
                if (
                    not isinstance(evidence_ids, list)
                    or not evidence_ids
                    or not all(valid_id(item) for item in evidence_ids)
                ):
                    report.error(
                        assertion_location,
                        "evidence assertion requires a non-empty ids array",
                    )
                else:
                    missing_evidence = set(evidence_ids) - global_evidence_ids
                    if missing_evidence:
                        report.error(
                            assertion_location,
                            "unknown evidence IDs: "
                            + ", ".join(sorted(missing_evidence)),
                        )
            else:
                target = assertion.get("target")
                if not valid_id(target) or target not in global_evidence_ids:
                    report.error(
                        assertion_location,
                        "value assertion requires a known target evidence ID",
                    )
                if assertion_type in {"value", "persistence"}:
                    if "expected" not in assertion:
                        report.error(
                            assertion_location,
                            f"{assertion_type} assertion requires expected",
                        )
                elif assertion_type == "value-range":
                    minimum = assertion.get("min")
                    maximum = assertion.get("max")
                    if (
                        isinstance(minimum, bool)
                        or not isinstance(minimum, (int, float))
                        or not math.isfinite(minimum)
                        or isinstance(maximum, bool)
                        or not isinstance(maximum, (int, float))
                        or not math.isfinite(maximum)
                        or minimum > maximum
                    ):
                        report.error(
                            assertion_location,
                            "value-range requires finite min <= max",
                        )

        result_policy = case.get("result_policy")
        if not isinstance(result_policy, dict):
            report.error(location, "result_policy must be an object")
        else:
            require_fields(
                result_policy,
                {
                    "confirmed_fail_repetitions",
                    "low_quality_result",
                    "expired_menu_result",
                },
                location,
                report,
            )
            allow_only_fields(
                result_policy,
                {
                    "confirmed_fail_repetitions",
                    "low_quality_result",
                    "expired_menu_result",
                },
                location,
                report,
            )
            repetitions = result_policy.get("confirmed_fail_repetitions")
            if (
                not isinstance(repetitions, int)
                or isinstance(repetitions, bool)
                or repetitions < 1
            ):
                report.error(
                    location,
                    "confirmed_fail_repetitions must be a positive integer",
                )
            if result_policy.get("low_quality_result") != "INCONCLUSIVE_VISUAL":
                report.error(
                    location,
                    "low_quality_result must be INCONCLUSIVE_VISUAL",
                )
            if result_policy.get("expired_menu_result") != "INCONCLUSIVE_TIMING":
                report.error(
                    location,
                    "expired_menu_result must be INCONCLUSIVE_TIMING",
                )

        cleanup = case.get("cleanup")
        if not isinstance(cleanup, dict):
            report.error(location, "cleanup must be an object")
            continue
        require_fields(
            cleanup,
            {"transition_path", "expect_state", "required"},
            location,
            report,
        )
        allow_only_fields(
            cleanup,
            {"transition_path", "expect_state", "required"},
            location,
            report,
        )
        cleanup_path = cleanup.get("transition_path")
        if not isinstance(cleanup_path, list):
            report.error(location, "cleanup.transition_path must be an array")
            cleanup_path = []
        for cleanup_index, transition_id in enumerate(cleanup_path):
            cleanup_location = f"{location}.cleanup.transition_path[{cleanup_index}]"
            transition = (
                transitions.get(transition_id) if valid_id(transition_id) else None
            )
            if transition is None:
                report.error(cleanup_location, f"unknown transition {transition_id}")
                continue
            executed_transition_ids.append(transition_id)
            if current is not None and transition.get("from") != current:
                report.error(
                    cleanup_location,
                    f"cleanup starts at {transition.get('from')}, not {current}",
                )
            target = transition.get("to")
            current = target if valid_id(target) else None
        if cleanup.get("expect_state") != current:
            report.error(location, "cleanup expect_state does not match its path")
        if current not in states or not states[current].get("stable_anchor"):
            report.error(location, "cleanup must end at a stable anchor")
        if original_anchor is not None and current != original_anchor:
            report.error(location, "cleanup must restore the original anchor state")
        if cleanup.get("required") is not True:
            report.error(location, "cleanup must be marked required")

        lease_remaining: float | None = None
        timing_state = original_anchor
        safety_margin = policy.get("timing", {}).get("min_safety_margin_ms")
        for transition_id in executed_transition_ids:
            transition = transitions[transition_id]
            source = transition.get("from")
            target = transition.get("to")
            deadline = transition.get("deadline_ms")
            if (
                timing_state is None
                or source != timing_state
                or not valid_id(source)
                or not valid_id(target)
                or source not in states
                or target not in states
                or not isinstance(deadline, (int, float))
                or isinstance(deadline, bool)
                or not math.isfinite(deadline)
            ):
                break
            if states[source].get("ephemeral") and (
                lease_remaining is None
                or not isinstance(safety_margin, (int, float))
                or isinstance(safety_margin, bool)
                or lease_remaining <= deadline + safety_margin
            ):
                report.error(
                    location,
                    f"case cannot safely dispatch {transition_id} within the "
                    "remaining conservative menu lease",
                )
            if states[target].get("ephemeral"):
                if transition.get("starts_or_renews_lease") is True:
                    timeout = states[target].get("conservative_timeout_ms")
                    lease_remaining = (
                        float(timeout) - float(deadline)
                        if isinstance(timeout, (int, float))
                        and not isinstance(timeout, bool)
                        and math.isfinite(timeout)
                        else None
                    )
                elif lease_remaining is not None:
                    lease_remaining -= float(deadline)
                else:
                    report.error(
                        location,
                        f"transition {transition_id} enters an ephemeral state "
                        "without starting a verifiable lease",
                    )
            else:
                lease_remaining = None
            timing_state = target


def validate_schema_documents(root: Path, report: Report) -> None:
    """Ensure bundled editor schemas have the expected identity and draft."""
    schema_dir = root / "schemas"
    if not schema_dir.is_dir():
        report.warn(schema_dir, "schemas directory is missing")
        return
    for path in sorted(schema_dir.glob("*.json")):
        schema = load_json(path, report)
        if schema is None:
            continue
        if schema.get("$schema") != JSON_SCHEMA_DRAFT_2020_12:
            report.error(path, "schema must declare JSON Schema Draft 2020-12")
        if schema.get("$id") != path.name:
            report.error(path, f"$id must equal the schema filename {path.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "project",
        type=Path,
        help="QA project directory or its project.json file",
    )
    parser.add_argument(
        "--device-ready",
        action="store_true",
        help="fail when any execution blocker remains",
    )
    args = parser.parse_args()
    supplied = args.project.expanduser().resolve()
    project_path = supplied if supplied.is_file() else supplied / "project.json"
    root = project_path.parent.resolve()
    report = Report(root)
    project = load_json(project_path, report)
    if project is None:
        return report.emit(args.device_ready)
    require_schema_version(project, project_path, report)
    require_fields(
        project,
        {
            "schema_version",
            "project_id",
            "device_profile",
            "control_commands",
            "perception_policy",
            "safety_policy",
            "menu_tree",
            "fixture_manifest",
            "ui_packs",
        },
        project_path,
        report,
    )
    allow_only_fields(
        project,
        {
            "$schema",
            "schema_version",
            "project_id",
            "device_profile",
            "control_commands",
            "perception_policy",
            "safety_policy",
            "menu_tree",
            "fixture_manifest",
            "ui_packs",
        },
        project_path,
        report,
    )
    project_id = project.get("project_id")
    if not valid_id(project_id):
        report.error(project_path, "project_id must be a valid lowercase id")
    elif has_placeholder(project_id):
        report.block(project_path, "project_id still contains a template placeholder")

    resolved: dict[str, Path] = {}
    for field in (
        "device_profile",
        "control_commands",
        "perception_policy",
        "safety_policy",
        "menu_tree",
        "fixture_manifest",
    ):
        candidate = resolve_relative(
            root, project.get(field), project_path, field, report
        )
        if candidate is not None:
            resolved[field] = candidate

    device = (
        load_json(resolved["device_profile"], report)
        if "device_profile" in resolved
        else None
    )
    control_data = (
        load_json(resolved["control_commands"], report)
        if "control_commands" in resolved
        else None
    )
    policy_data = (
        load_json(resolved["safety_policy"], report)
        if "safety_policy" in resolved
        else None
    )
    perception_data = (
        load_json(resolved["perception_policy"], report)
        if "perception_policy" in resolved
        else None
    )
    menu = load_json(resolved["menu_tree"], report) if "menu_tree" in resolved else None
    fixture_data = (
        load_json(resolved["fixture_manifest"], report)
        if "fixture_manifest" in resolved
        else None
    )

    latencies = (
        validate_device(device, resolved["device_profile"], report)
        if device is not None
        else {}
    )
    control = (
        validate_control_commands(
            control_data,
            resolved["control_commands"],
            root,
            report,
        )
        if control_data is not None
        else {"latencies": {}, "keys": {}}
    )
    latencies.update(control["latencies"])
    policy = (
        validate_policy(policy_data, resolved["safety_policy"], report)
        if policy_data is not None
        else {
            "thresholds": {},
            "timing": {},
            "blocked_keys": set(),
            "authorization_effects": set(),
        }
    )
    if perception_data is not None:
        validate_perception_policy(
            perception_data,
            resolved["perception_policy"],
            policy,
            report,
        )
    states, transitions = (
        validate_menu(
            menu,
            resolved["menu_tree"],
            policy,
            latencies,
            control["keys"],
            report,
        )
        if menu is not None
        else ({}, {})
    )
    assets = (
        validate_fixture_manifest(
            fixture_data,
            resolved["fixture_manifest"],
            root,
            states,
            report,
        )
        if fixture_data is not None
        else {}
    )

    ui_packs = project.get("ui_packs")
    if not isinstance(ui_packs, list) or not ui_packs:
        report.error(project_path, "ui_packs must be a non-empty array")
        ui_packs = []
    seen_ui_paths: set[Path] = set()
    ui_dirs: list[Path] = []
    for index, value in enumerate(ui_packs):
        ui_dir = resolve_relative(
            root, value, project_path, f"ui_packs[{index}]", report
        )
        if ui_dir is None:
            continue
        if ui_dir in seen_ui_paths:
            report.error(project_path, f"duplicate UI Pack path {value}")
            continue
        seen_ui_paths.add(ui_dir)
        if not ui_dir.is_dir():
            report.error(ui_dir, "UI Pack directory does not exist")
            continue
        ui_dirs.append(ui_dir)

    global_evidence_ids, visual_state_ids = collect_evidence_registry(ui_dirs, report)
    for state_id, state in sorted(states.items()):
        recognition_id = state.get("recognition_id")
        if not valid_id(recognition_id) or recognition_id not in visual_state_ids:
            report.error(
                resolved.get("menu_tree", project_path),
                f"recognition state {recognition_id} for {state_id} has no visual "
                "definition in a registered UI Pack",
            )

    for ui_dir in ui_dirs:
        device_identity = (
            device.get("device")
            if isinstance(device, dict) and isinstance(device.get("device"), dict)
            else {}
        )
        validate_ui_pack(
            ui_dir,
            states,
            transitions,
            assets,
            global_evidence_ids,
            device_identity,
            policy,
            report,
        )

    validate_schema_documents(root, report)
    return report.emit(args.device_ready)


if __name__ == "__main__":
    sys.exit(main())
