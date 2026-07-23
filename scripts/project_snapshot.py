#!/usr/bin/env python3
"""Emit a compact, metadata-only snapshot of a validated TV UI QA project."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

COMMAND_IDS = ("remote_input", "capture_screen")
MAX_SNAPSHOT_BYTES = 12_000


class SnapshotError(ValueError):
    """Raised when a safe project snapshot cannot be produced."""


def reject_nonfinite(value: str) -> None:
    raise SnapshotError(f"non-finite JSON number is not allowed: {value}")


def load_object(
    path: Path,
    metadata_hashes: dict[Path, str] | None = None,
) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
        value = json.loads(
            raw.decode("utf-8"),
            parse_constant=reject_nonfinite,
        )
    except FileNotFoundError as exc:
        raise SnapshotError(f"required file does not exist: {path.name}") from exc
    except (OSError, UnicodeError) as exc:
        raise SnapshotError(f"cannot read {path.name}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SnapshotError(
            f"invalid JSON in {path.name} at line {exc.lineno}, column {exc.colno}"
        ) from exc
    if not isinstance(value, dict):
        raise SnapshotError(f"{path.name} must contain a JSON object")
    if metadata_hashes is not None:
        metadata_hashes[path] = hashlib.sha256(raw).hexdigest()
    return value


def safe_path(root: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise SnapshotError(f"{label} must be a non-empty relative path")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise SnapshotError(f"{label} must stay inside the project")
    unresolved = root / relative
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise SnapshotError(f"{label} must not contain a symbolic link")
    candidate = unresolved.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise SnapshotError(f"{label} resolves outside the project") from exc
    return candidate


def require_object(parent: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    value = parent.get(key)
    if not isinstance(value, dict):
        raise SnapshotError(f"{label}.{key} must be an object")
    return value


def require_array(parent: dict[str, Any], key: str, label: str) -> list[Any]:
    value = parent.get(key)
    if not isinstance(value, list):
        raise SnapshotError(f"{label}.{key} must be an array")
    return value


def validate_project(root: Path) -> None:
    validator = Path(__file__).with_name("validate_project.py")
    if not validator.is_file():
        raise SnapshotError("validate_project.py is unavailable")
    result = subprocess.run(
        [sys.executable, "-B", str(validator), str(root)],
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise SnapshotError(
            "project validation failed; run validate_project.py for details"
        )


def command_snapshot(control: dict[str, Any]) -> dict[str, Any]:
    commands = require_object(control, "commands", "control_commands")
    if set(commands) != set(COMMAND_IDS):
        raise SnapshotError(
            "control_commands.commands must contain exactly " + ", ".join(COMMAND_IDS)
        )

    remote = require_object(commands, "remote_input", "commands")
    capture = require_object(commands, "capture_screen", "commands")
    key_catalog = require_array(remote, "key_catalog", "commands.remote_input")
    enabled_keys = sorted(
        item["id"]
        for item in key_catalog
        if isinstance(item, dict)
        and item.get("enabled") is True
        and isinstance(item.get("id"), str)
    )
    burst = require_object(capture, "default_burst", "commands.capture_screen")

    return {
        "remote_input": {
            "binding": remote.get("tool"),
            "enabled": remote.get("enabled"),
            "capabilities": {
                "supports_deadline": remote.get("supports_deadline"),
                "enabled_keys": enabled_keys,
            },
            "latencies_ms": {
                "timeout": remote.get("timeout_ms"),
                "p99": remote.get("p99_latency_ms"),
            },
        },
        "capture_screen": {
            "binding": capture.get("tool"),
            "enabled": capture.get("enabled"),
            "capabilities": {
                "provides_frame_id": capture.get("provides_frame_id"),
                "provides_acquired_at": capture.get("provides_acquired_at"),
                "supports_buffer_flush": capture.get("supports_buffer_flush"),
                "default_burst": {
                    "count": burst.get("count"),
                    "interval_ms": burst.get("interval_ms"),
                    "flush_before": burst.get("flush_before"),
                },
            },
            "latencies_ms": {
                "timeout": capture.get("timeout_ms"),
                "p99": capture.get("p99_latency_ms"),
            },
            "evidence_root": capture.get("evidence_root"),
        },
    }


def pack_snapshots(
    root: Path,
    project: dict[str, Any],
    menu: dict[str, Any],
    manifest: dict[str, Any],
    selected_ui: str | None,
    metadata_hashes: dict[Path, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    menu_states = require_array(menu, "states", "menu_tree")
    transitions = require_array(menu, "transitions", "menu_tree")
    assets = require_array(manifest, "assets", "fixture_manifest")

    state_to_ui = {
        item["id"]: item["ui_id"]
        for item in menu_states
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("ui_id"), str)
    }
    menu_state_ids_by_ui: dict[str, set[str]] = {}
    for state_id, ui_id in state_to_ui.items():
        menu_state_ids_by_ui.setdefault(ui_id, set()).add(state_id)

    asset_count_by_ui: dict[str, int] = {}
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        ui_id = state_to_ui.get(asset.get("state_id"))
        if ui_id is not None:
            asset_count_by_ui[ui_id] = asset_count_by_ui.get(ui_id, 0) + 1

    packs: list[dict[str, Any]] = []
    pack_records: list[dict[str, Any]] = []
    pack_ids: set[str] = set()
    for index, value in enumerate(require_array(project, "ui_packs", "project")):
        ui_dir = safe_path(root, value, f"project.ui_packs[{index}]")
        profile_path = safe_path(root, f"{value}/profile.json", "profile")
        cases_path = safe_path(root, f"{value}/cases.json", "cases")
        profile = load_object(profile_path, metadata_hashes)
        cases_data = load_object(cases_path, metadata_hashes)
        ui_id = profile.get("ui_id")
        if not isinstance(ui_id, str):
            raise SnapshotError(f"{ui_dir.name}/profile.json has no valid ui_id")
        pack_ids.add(ui_id)

        profile_states = require_object(profile, "states", f"ui.{ui_id}.profile")
        cases = require_array(cases_data, "cases", f"ui.{ui_id}.cases")
        pack_state_ids = menu_state_ids_by_ui.get(ui_id, set())
        related_transition_count = sum(
            1
            for transition in transitions
            if isinstance(transition, dict)
            and (
                transition.get("from") in pack_state_ids
                or transition.get("to") in pack_state_ids
            )
        )
        pack: dict[str, Any] = {
            "id": ui_id,
            "counts": {
                "states": len(profile_states),
                "transitions": related_transition_count,
                "assets": asset_count_by_ui.get(ui_id, 0),
                "cases": len(cases),
            },
        }
        if ui_id == selected_ui:
            pack["state_ids"] = sorted(profile_states)
            pack["case_ids"] = sorted(
                case["id"]
                for case in cases
                if isinstance(case, dict) and isinstance(case.get("id"), str)
            )
        packs.append(pack)
        pack_records.append(
            {
                "ui_id": ui_id,
                "profile": profile,
                "cases": cases_data,
            }
        )

    if selected_ui is not None and selected_ui not in pack_ids:
        raise SnapshotError(f"unknown UI pack: {selected_ui}")
    return packs, pack_records


def unique_index(
    items: list[Any],
    label: str,
) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise SnapshotError(f"{label} contains an invalid object")
        item_id = item["id"]
        if item_id in index:
            raise SnapshotError(f"duplicate {label} id: {item_id}")
        index[item_id] = item
    return index


def recognition_summary(
    state_ids: set[str],
    pack_records: list[dict[str, Any]],
) -> dict[str, Any]:
    recognitions: dict[str, dict[str, Any]] = {}
    for record in pack_records:
        profile = record["profile"]
        states = require_object(profile, "states", f"ui.{record['ui_id']}.profile")
        for state_id, recognition in states.items():
            if state_id in recognitions:
                raise SnapshotError(f"duplicate recognition state: {state_id}")
            if not isinstance(recognition, dict):
                raise SnapshotError(f"invalid recognition state: {state_id}")
            recognitions[state_id] = recognition

    result: dict[str, Any] = {}
    for state_id in sorted(state_ids):
        recognition = recognitions.get(state_id)
        if recognition is None:
            raise SnapshotError(f"missing recognition state: {state_id}")
        evidence = require_array(
            recognition,
            "required_evidence",
            f"recognition.{state_id}",
        )
        compact_evidence: list[dict[str, Any]] = []
        for item in evidence:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not isinstance(item.get("channel"), str)
            ):
                raise SnapshotError(
                    f"recognition.{state_id} has invalid required evidence"
                )
            compact_evidence.append({"id": item["id"], "channel": item["channel"]})
        forbidden = require_array(
            recognition,
            "forbidden_evidence",
            f"recognition.{state_id}",
        )
        if not all(isinstance(item, str) for item in forbidden):
            raise SnapshotError(
                f"recognition.{state_id}.forbidden_evidence must contain IDs"
            )
        result[state_id] = {
            "required": compact_evidence,
            "forbidden": forbidden,
            "min_confidence": recognition.get("min_confidence"),
            "min_candidate_margin": recognition.get("min_candidate_margin"),
        }
    return result


def resolve_case_slice(
    root: Path,
    case_id: str,
    pack_records: list[dict[str, Any]],
    menu: dict[str, Any],
    safety: dict[str, Any],
    metadata_hashes: dict[Path, str],
) -> dict[str, Any]:
    matches: list[tuple[str, dict[str, Any]]] = []
    for record in pack_records:
        cases = require_array(record["cases"], "cases", f"ui.{record['ui_id']}")
        for case in cases:
            if isinstance(case, dict) and case.get("id") == case_id:
                matches.append((record["ui_id"], case))
    if not matches:
        raise SnapshotError(f"unknown case: {case_id}")
    if len(matches) > 1:
        raise SnapshotError(f"duplicate case: {case_id}")
    owner_ui, case = matches[0]

    states = unique_index(require_array(menu, "states", "menu_tree"), "menu state")
    transitions = unique_index(
        require_array(menu, "transitions", "menu_tree"),
        "menu transition",
    )
    transition_ids: list[str] = []
    for step in require_array(case, "steps", f"case.{case_id}"):
        if not isinstance(step, dict) or not isinstance(step.get("transition"), str):
            raise SnapshotError(f"case.{case_id} has an invalid step")
        transition_ids.append(step["transition"])
    cleanup = require_object(case, "cleanup", f"case.{case_id}")
    cleanup_path = require_array(cleanup, "transition_path", f"case.{case_id}.cleanup")
    if not all(isinstance(item, str) for item in cleanup_path):
        raise SnapshotError(f"case.{case_id} cleanup has invalid transitions")
    transition_ids.extend(cleanup_path)
    transition_ids = list(dict.fromkeys(transition_ids))

    selected_transitions: list[dict[str, Any]] = []
    involved_state_ids: set[str] = set()
    preconditions = require_object(case, "preconditions", f"case.{case_id}")
    for state_id in (
        preconditions.get("anchor_state"),
        cleanup.get("expect_state"),
    ):
        if isinstance(state_id, str):
            involved_state_ids.add(state_id)
        else:
            raise SnapshotError(f"case.{case_id} has a missing state reference")
    for step in case["steps"]:
        state_id = step.get("expect_state")
        if not isinstance(state_id, str):
            raise SnapshotError(f"case.{case_id} has a missing expected state")
        involved_state_ids.add(state_id)
    for assertion in require_array(case, "assertions", f"case.{case_id}"):
        if (
            isinstance(assertion, dict)
            and assertion.get("type") == "state"
            and isinstance(assertion.get("expected"), str)
        ):
            involved_state_ids.add(assertion["expected"])

    for transition_id in transition_ids:
        transition = transitions.get(transition_id)
        if transition is None:
            raise SnapshotError(f"missing menu transition: {transition_id}")
        selected_transitions.append(transition)
        for field in ("from", "to"):
            state_id = transition.get(field)
            if not isinstance(state_id, str):
                raise SnapshotError(
                    f"menu transition {transition_id} has no {field} state"
                )
            involved_state_ids.add(state_id)

    pending = list(involved_state_ids)
    while pending:
        state_id = pending.pop()
        state = states.get(state_id)
        if state is None:
            raise SnapshotError(f"missing menu state: {state_id}")
        expiry_state = state.get("expiry_state")
        if isinstance(expiry_state, str) and expiry_state not in involved_state_ids:
            involved_state_ids.add(expiry_state)
            pending.append(expiry_state)

    policy = {}
    for field in ("thresholds", "timing", "execution", "risk", "result"):
        policy[field] = require_object(safety, field, "safety_policy")

    hash_records = [
        (str(path.relative_to(root)), digest)
        for path, digest in sorted(
            metadata_hashes.items(),
            key=lambda item: str(item[0]),
        )
    ]
    commitment = hashlib.sha256()
    for relative_path, digest in hash_records:
        commitment.update(f"{relative_path}\0{digest}\n".encode())
    return {
        "ui_id": owner_ui,
        "case": case,
        "transitions": selected_transitions,
        "states": [states[state_id] for state_id in sorted(involved_state_ids)],
        "recognition": recognition_summary(involved_state_ids, pack_records),
        "safety": policy,
        "metadata_commitment": {
            "algorithm": "sha256-path-digest-v1",
            "sha256": commitment.hexdigest(),
            "files": [relative_path for relative_path, _ in hash_records],
        },
    }


def make_snapshot(
    root: Path,
    selected_ui: str | None,
    selected_case: str | None,
) -> dict[str, Any]:
    metadata_hashes: dict[Path, str] = {}
    project_path = safe_path(root, "project.json", "project")
    validate_project(root)
    project = load_object(project_path, metadata_hashes)

    device = load_object(
        safe_path(root, project.get("device_profile"), "project.device_profile"),
        metadata_hashes,
    )
    control = load_object(
        safe_path(root, project.get("control_commands"), "project.control_commands"),
        metadata_hashes,
    )
    perception = load_object(
        safe_path(
            root,
            project.get("perception_policy"),
            "project.perception_policy",
        ),
        metadata_hashes,
    )
    safety = load_object(
        safe_path(root, project.get("safety_policy"), "project.safety_policy"),
        metadata_hashes,
    )
    menu = load_object(
        safe_path(root, project.get("menu_tree"), "project.menu_tree"),
        metadata_hashes,
    )
    manifest = load_object(
        safe_path(
            root,
            project.get("fixture_manifest"),
            "project.fixture_manifest",
        ),
        metadata_hashes,
    )

    device_identity = require_object(device, "device", "device_profile")
    internal = require_object(device, "internal_processing", "device_profile")
    device_calibration = require_object(device, "calibration", "device_profile")
    quality_gate = require_object(perception, "quality_gate", "perception_policy")

    packs, pack_records = pack_snapshots(
        root,
        project,
        menu,
        manifest,
        selected_ui,
        metadata_hashes,
    )
    snapshot = {
        "schema": "tv-qa-project-snapshot-v1",
        "project_id": project.get("project_id"),
        "device": {
            "id": device_identity.get("id"),
            "model": device_identity.get("model"),
            "firmware": device_identity.get("firmware"),
            "locale": device_identity.get("locale"),
            "theme": device_identity.get("theme"),
            "resolution": device_identity.get("resolution"),
        },
        "commands": command_snapshot(control),
        "calibration": {
            "measured_at": device_calibration.get("measured_at"),
            "sample_count": device_calibration.get("sample_count"),
            "render_settle_p99_ms": device_calibration.get("render_settle_p99_ms"),
            "perception_p99_latency_ms": internal.get("perception_p99_latency_ms"),
            "visual_quality_calibrated": quality_gate.get("calibrated"),
        },
        "ui_packs": packs,
    }
    if selected_case is not None:
        snapshot["resolved_case"] = resolve_case_slice(
            root,
            selected_case,
            pack_records,
            menu,
            safety,
            metadata_hashes,
        )
    return snapshot


def ensure_finite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise SnapshotError("snapshot contains a non-finite number")
    if isinstance(value, dict):
        for item in value.values():
            ensure_finite(item)
    elif isinstance(value, list):
        for item in value:
            ensure_finite(item)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Emit compact QA metadata without reading or printing fixture image data. "
            "Transition counts include transitions touching a pack state; output over "
            "12000 UTF-8 bytes is rejected."
        )
    )
    parser.add_argument("project", type=Path, help="QA project directory")
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument(
        "--ui",
        metavar="UI_ID",
        help="add state and case IDs for only the selected UI Pack",
    )
    selector.add_argument(
        "--case",
        metavar="CASE_ID",
        help="add a bounded resolved execution slice for one QA case",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        root = args.project.resolve(strict=True)
        if not root.is_dir():
            raise SnapshotError("project path must be a directory")
        snapshot = make_snapshot(root, args.ui, args.case)
        ensure_finite(snapshot)
        serialized = json.dumps(
            snapshot,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        if len(serialized.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
            raise SnapshotError(
                "resolved snapshot exceeds the 12000-byte context limit; "
                "split the UI case into smaller semantic cases"
            )
        print(serialized)
    except (OSError, SnapshotError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
