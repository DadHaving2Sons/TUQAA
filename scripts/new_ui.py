#!/usr/bin/env python3
"""Create a new UI Pack from the bundled template and register it."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def reject_nonfinite_json(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


def load_project(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=reject_nonfinite_json,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"project file does not exist: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid project JSON at line {exc.lineno}, column {exc.colno}"
        ) from exc
    except ValueError as exc:
        raise RuntimeError(f"invalid project JSON value: {exc}") from exc
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"cannot read project file: {exc}") from exc
    if not isinstance(value, dict):
        raise TypeError("project.json must contain an object")
    if not isinstance(value.get("ui_packs"), list):
        raise TypeError("project.json ui_packs must be an array")
    return value


def replace_json_tokens(value: Any, ui_id: str, display_name: str) -> Any:
    if isinstance(value, str):
        return value.replace("__UI_ID__", ui_id).replace(
            "__DISPLAY_NAME__", display_name
        )
    if isinstance(value, list):
        return [replace_json_tokens(item, ui_id, display_name) for item in value]
    if isinstance(value, dict):
        return {
            key: replace_json_tokens(item, ui_id, display_name)
            for key, item in value.items()
        }
    return value


def replace_tokens(path: Path, ui_id: str, display_name: str) -> None:
    for child in path.rglob("*"):
        if not child.is_file():
            continue
        if child.suffix == ".json":
            value = json.loads(
                child.read_text(encoding="utf-8"),
                parse_constant=reject_nonfinite_json,
            )
            value = replace_json_tokens(value, ui_id, display_name)
            child.write_text(
                json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        elif child.suffix == ".md":
            text = child.read_text(encoding="utf-8")
            text = text.replace("__UI_ID__", ui_id)
            text = text.replace("__DISPLAY_NAME__", display_name)
            child.write_text(text, encoding="utf-8")


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    temp_path = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        temp_path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="QA project directory")
    parser.add_argument("ui_id", help="lowercase UI identifier")
    parser.add_argument("display_name", help="human-readable UI name")
    args = parser.parse_args()

    if not ID_RE.fullmatch(args.ui_id):
        print(
            "error: ui_id must match ^[a-z0-9][a-z0-9._-]*$",
            file=sys.stderr,
        )
        return 2
    if not args.display_name.strip():
        print("error: display_name must not be empty", file=sys.stderr)
        return 2
    if any(ord(character) < 32 for character in args.display_name):
        print(
            "error: display_name must not contain control characters", file=sys.stderr
        )
        return 2

    project_root = args.project.expanduser().resolve()
    project_path = project_root / "project.json"
    skill_root = Path(__file__).resolve().parent.parent
    template = skill_root / "assets" / "project-template" / "ui" / "_template"
    if not template.is_dir():
        print(f"error: bundled UI template is missing: {template}", file=sys.stderr)
        return 1

    try:
        project = load_project(project_path)
    except (RuntimeError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    ui_root = project_root / "ui"
    if ui_root.is_symlink():
        print("error: project ui directory must not be a symlink", file=sys.stderr)
        return 1
    try:
        ui_root.resolve().relative_to(project_root)
    except ValueError:
        print(
            "error: project ui directory resolves outside the project", file=sys.stderr
        )
        return 1
    destination = ui_root / args.ui_id
    if destination.exists():
        print(f"error: destination already exists: {destination}", file=sys.stderr)
        return 1
    registration = f"ui/{args.ui_id}"
    if registration in project["ui_packs"]:
        print(f"error: UI Pack is already registered: {registration}", file=sys.stderr)
        return 1

    ui_root.mkdir(parents=True, exist_ok=True)
    if ui_root.resolve().parent != project_root:
        print(
            "error: project ui directory is not directly inside the project",
            file=sys.stderr,
        )
        return 1
    temporary = ui_root / f".{args.ui_id}.tmp-{uuid.uuid4().hex}"
    created_destination = False
    try:
        shutil.copytree(template, temporary)
        replace_tokens(temporary, args.ui_id, args.display_name.strip())
        os.replace(temporary, destination)
        created_destination = True
        project["ui_packs"].append(registration)
        atomic_write_json(project_path, project)
    except (OSError, UnicodeError, ValueError) as exc:
        if temporary.exists():
            shutil.rmtree(temporary)
        if created_destination and destination.exists():
            shutil.rmtree(destination)
        print(f"error: could not create UI Pack: {exc}", file=sys.stderr)
        return 1

    print(f"Created {destination}")
    print(f"Registered {registration} in {project_path}")
    print("Next: define visual states, menu transitions, cases, and reference assets.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
