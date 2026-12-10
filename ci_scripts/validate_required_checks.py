#!/usr/bin/env python3
"""Portable lint and workflow-policy checks for the required CI contexts."""

from __future__ import annotations

import argparse
import plistlib
import re
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = Path(".github/workflows/seventwos-required-checks.yml")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
REQUIRED_JOBS = {"lint", "test", "security"}


class ValidationError(ValueError):
    """A repository file failed a required validation."""


def validate_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise ValidationError(f"{path}: invalid YAML: {error}") from error


def validate_plist(path: Path) -> None:
    try:
        plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException) as error:
        raise ValidationError(f"{path}: invalid property list: {error}") from error


def validate_pbxproj(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise ValidationError(f"{path}: unreadable Xcode project: {error}") from error
    depth = 0
    index = 0
    in_string = False
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if in_string:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "/" and following == "/":
            newline = text.find("\n", index + 2)
            if newline == -1:
                break
            index = newline
        elif char == "/" and following == "*":
            end = text.find("*/", index + 2)
            if end == -1:
                raise ValidationError(f"{path}: unterminated comment")
            index = end + 1
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise ValidationError(f"{path}: unexpected closing brace")
        index += 1
    if in_string or depth:
        raise ValidationError(f"{path}: unbalanced string or object braces")
    required = ("// !$*UTF8*$!", "archiveVersion", "objectVersion", "objects", "rootObject")
    missing = [token for token in required if token not in text]
    if missing:
        raise ValidationError(f"{path}: missing Xcode project fields: {', '.join(missing)}")


def lint_repository(root: Path) -> int:
    files = [path for path in root.rglob("*") if path.is_file() and ".git" not in path.parts]
    checked = 0
    for path in sorted(files):
        if path.suffix in {".yml", ".yaml"}:
            validate_yaml(path)
        elif path.suffix in {".plist", ".entitlements"}:
            validate_plist(path)
        elif path.name == "project.pbxproj":
            validate_pbxproj(path)
        else:
            continue
        checked += 1
    if not checked:
        raise ValidationError("no YAML, property-list, or Xcode project files found")
    return checked


def validate_workflow_policy(document: Any) -> None:
    if not isinstance(document, dict):
        raise ValidationError("required-checks workflow must be a mapping")
    if document.get("permissions") != {}:
        raise ValidationError("required-checks workflow must set top-level permissions: {}")
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or not REQUIRED_JOBS.issubset(jobs):
        raise ValidationError(f"required-checks workflow must define jobs: {', '.join(sorted(REQUIRED_JOBS))}")
    for job_name in sorted(REQUIRED_JOBS):
        job = jobs[job_name]
        if not isinstance(job, dict) or job.get("permissions") != {"contents": "read"}:
            raise ValidationError(f"{job_name}: job permissions must grant contents: read only")
        steps = job.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValidationError(f"{job_name}: steps must be a non-empty list")
        uses = [step.get("uses") for step in steps if isinstance(step, dict) and "uses" in step]
        checkouts = [
            step for step in steps
            if isinstance(step, dict) and str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        if not checkouts:
            raise ValidationError(f"{job_name}: job must check out repository code")
        for checkout in checkouts:
            checkout_with = checkout.get("with", {})
            if not isinstance(checkout_with, dict) or checkout_with.get("persist-credentials") is not False:
                raise ValidationError(f"{job_name}: checkout must set persist-credentials: false")
        if job_name == "test" and checkouts[0].get("with", {}).get("fetch-depth") != 0:
            raise ValidationError("test: checkout must fetch full history for policy base validation")
        for use in uses:
            if not isinstance(use, str) or "@" not in use:
                raise ValidationError(f"{job_name}: invalid action reference: {use!r}")
            action, revision = use.rsplit("@", 1)
            if action.startswith(".") or not FULL_SHA.fullmatch(revision):
                raise ValidationError(f"{job_name}: action must be pinned to a full commit SHA: {use}")


def validate_repository_policy(root: Path) -> None:
    path = root / WORKFLOW
    validate_workflow_policy(validate_yaml(path))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("lint", "security"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        if args.check == "lint":
            count = lint_repository(args.root.resolve())
            print(f"required-checks lint: {count} files valid")
        else:
            validate_repository_policy(args.root.resolve())
            print("required-checks security: actions, permissions, and checkouts valid")
    except ValidationError as error:
        print(f"required-checks: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
