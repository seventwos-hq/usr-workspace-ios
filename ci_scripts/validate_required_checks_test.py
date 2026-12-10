#!/usr/bin/env python3

import copy
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "ci_scripts/validate_required_checks.py"
SPEC = importlib.util.spec_from_file_location("required_checks", VALIDATOR)
checks = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(checks)

CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
PBXPROJ = """// !$*UTF8*$!
{
 archiveVersion = 1;
 objectVersion = 56;
 objects = { value = \"{ braces in strings }\"; };
 rootObject = object;
}
"""


def valid_workflow():
    workflow = {
        "permissions": {},
        "jobs": {
            name: {
                "permissions": {"contents": "read"},
                "steps": [{"uses": CHECKOUT, "with": {"persist-credentials": False}}, {"run": "python validate.py"}],
            }
            for name in checks.REQUIRED_JOBS
        },
    }
    workflow["jobs"]["test"]["steps"][0]["with"]["fetch-depth"] = 0
    return workflow


class LintTests(unittest.TestCase):
    def test_valid_yaml_plist_and_pbxproj(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "valid.yml").write_text("jobs:\n  test:\n    steps: []\n", encoding="utf-8")
            (root / "valid.plist").write_bytes(
                b'<?xml version="1.0"?><plist version="1.0"><dict><key>Name</key><string>Test</string></dict></plist>'
            )
            project = root / "App.xcodeproj/project.pbxproj"
            project.parent.mkdir()
            project.write_text(PBXPROJ, encoding="utf-8")
            self.assertEqual(checks.lint_repository(root), 3)

    def test_rejects_malformed_yaml(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.yml"
            path.write_text("jobs: [unterminated\n", encoding="utf-8")
            with self.assertRaisesRegex(checks.ValidationError, "invalid YAML"):
                checks.validate_yaml(path)

    def test_rejects_malformed_plist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.plist"
            path.write_text("not a plist", encoding="utf-8")
            with self.assertRaisesRegex(checks.ValidationError, "invalid property list"):
                checks.validate_plist(path)

    def test_rejects_unbalanced_pbxproj(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "project.pbxproj"
            path.write_text(PBXPROJ + "}\n", encoding="utf-8")
            with self.assertRaisesRegex(checks.ValidationError, "unexpected closing brace"):
                checks.validate_pbxproj(path)

    def test_rejects_incomplete_pbxproj(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "project.pbxproj"
            path.write_text("// !$*UTF8*$!\n{ objects = {}; }\n", encoding="utf-8")
            with self.assertRaisesRegex(checks.ValidationError, "missing Xcode project fields"):
                checks.validate_pbxproj(path)


class PolicyTests(unittest.TestCase):
    def test_accepts_full_sha_actions_and_least_privilege_checkouts(self):
        checks.validate_workflow_policy(valid_workflow())

    def test_rejects_mutable_action_reference(self):
        workflow = valid_workflow()
        workflow["jobs"]["lint"]["steps"][0]["uses"] = "actions/checkout@v4"
        with self.assertRaisesRegex(checks.ValidationError, "full commit SHA"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_shallow_test_checkout(self):
        workflow = valid_workflow()
        workflow["jobs"]["test"]["steps"][0]["with"]["fetch-depth"] = 1
        with self.assertRaisesRegex(checks.ValidationError, "must fetch full history"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_missing_top_level_permissions(self):
        workflow = valid_workflow()
        del workflow["permissions"]
        with self.assertRaisesRegex(checks.ValidationError, "top-level permissions"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_job_write_permissions(self):
        workflow = valid_workflow()
        workflow["jobs"]["test"]["permissions"] = {"contents": "write"}
        with self.assertRaisesRegex(checks.ValidationError, "job permissions"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_missing_job_contents_read(self):
        workflow = valid_workflow()
        del workflow["jobs"]["lint"]["permissions"]
        with self.assertRaisesRegex(checks.ValidationError, "contents: read"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_checkout_with_persisted_credentials(self):
        workflow = valid_workflow()
        del workflow["jobs"]["security"]["steps"][0]["with"]["persist-credentials"]
        with self.assertRaisesRegex(checks.ValidationError, "persist-credentials"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_shallow_test_checkout_without_losing_security_check(self):
        workflow = valid_workflow()
        workflow["jobs"]["test"]["steps"][0]["with"] = {
            "fetch-depth": 1,
            "persist-credentials": False,
        }
        with self.assertRaisesRegex(checks.ValidationError, "must fetch full history"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_missing_checkout(self):
        workflow = valid_workflow()
        del workflow["jobs"]["security"]["steps"][0]
        with self.assertRaisesRegex(checks.ValidationError, "must check out"):
            checks.validate_workflow_policy(workflow)

    def test_rejects_missing_required_job(self):
        workflow = copy.deepcopy(valid_workflow())
        del workflow["jobs"]["test"]
        with self.assertRaisesRegex(checks.ValidationError, "must define jobs"):
            checks.validate_workflow_policy(workflow)

    def test_repository_workflow_is_valid(self):
        checks.validate_repository_policy(ROOT)

    def test_cli_returns_nonzero_for_invalid_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / checks.WORKFLOW
            path.parent.mkdir(parents=True)
            path.write_text("permissions: {}\njobs: {}\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(VALIDATOR), "security", "--root", str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must define jobs", result.stderr)


if __name__ == "__main__":
    unittest.main()
