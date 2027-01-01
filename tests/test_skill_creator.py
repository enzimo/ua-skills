import ast
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "skill-creator" / "scripts"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


INIT_SKILL = load_module("init_skill", SCRIPTS / "init_skill.py")
SCORE_EVALS = load_module("score_evals", SCRIPTS / "score_evals.py")
sys.modules["score_evals"] = SCORE_EVALS
QUICK_VALIDATE = load_module("quick_validate", SCRIPTS / "quick_validate.py")
sys.modules["quick_validate"] = QUICK_VALIDATE
PACKAGE_SKILL = load_module("package_skill", SCRIPTS / "package_skill.py")


class SkillInitializerTests(unittest.TestCase):
    def test_default_initialization_creates_only_the_entrypoint(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = INIT_SKILL.init_skill("incident-triage", output_dir)

            self.assertEqual(
                sorted(path.name for path in skill_dir.iterdir()),
                ["SKILL.md"],
            )
            content = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("## Completion evidence", content)
            self.assertIn("## Procedure", content)
            self.assertIn("## Failure recovery", content)
            self.assertNotIn("Capabilities-Based", content)
            self.assertNotIn("Reference/Guidelines", content)

    def test_requested_resources_are_created_without_placeholders(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = INIT_SKILL.init_skill(
                "incident-triage",
                output_dir,
                resources=("scripts", "references"),
            )

            self.assertTrue((skill_dir / "scripts").is_dir())
            self.assertTrue((skill_dir / "references").is_dir())
            self.assertFalse((skill_dir / "assets").exists())
            self.assertEqual(list((skill_dir / "scripts").iterdir()), [])
            self.assertEqual(list((skill_dir / "references").iterdir()), [])

    def test_examples_are_limited_to_requested_resources(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = INIT_SKILL.init_skill(
                "incident-triage",
                output_dir,
                resources=("references",),
                examples=True,
            )

            self.assertTrue((skill_dir / "references" / "example.md").is_file())
            self.assertFalse((skill_dir / "scripts").exists())
            self.assertFalse((skill_dir / "assets").exists())


class SkillValidatorTests(unittest.TestCase):
    def write_skill(self, root: Path, name: str, body: str) -> Path:
        skill_dir = root / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(body, encoding="utf-8")
        return skill_dir

    def test_generated_template_fails_until_completed(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = INIT_SKILL.init_skill("incident-triage", output_dir)

            valid, message = QUICK_VALIDATE.validate_skill(skill_dir)

            self.assertFalse(valid)
            self.assertIn("unfinished scaffold", message.casefold())

    def test_validator_rejects_example_placeholders(self):
        with tempfile.TemporaryDirectory() as output_dir:
            root = Path(output_dir)
            skill_dir = self.write_skill(
                root,
                "incident-triage",
                """---
name: incident-triage
description: Guides incident triage when a service alert requires diagnosis and recovery.
---

# Incident triage

Reproduce the alert, isolate the failing component, restore service, and verify recovery.
""",
            )
            references = skill_dir / "references"
            references.mkdir()
            (references / "example.md").write_text(
                "Replace with actual reference material.", encoding="utf-8"
            )

            valid, message = QUICK_VALIDATE.validate_skill(skill_dir)

            self.assertFalse(valid)
            self.assertIn("references/example.md", message)

    def test_validator_accepts_a_completed_skill(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = self.write_skill(
                Path(output_dir),
                "incident-triage",
                """---
name: incident-triage
description: Guides incident triage when a service alert requires diagnosis and recovery.
---

# Incident triage

Reproduce the alert, isolate the failing component, restore service, and verify recovery.
""",
            )

            valid, message = QUICK_VALIDATE.validate_skill(skill_dir)

            self.assertTrue(valid, message)

    def test_validator_resolves_relative_dot_path(self):
        with tempfile.TemporaryDirectory() as output_dir:
            skill_dir = self.write_skill(
                Path(output_dir),
                "incident-triage",
                """---
name: incident-triage
description: Guides incident triage when a service alert requires diagnosis and recovery.
---

# Incident triage

Reproduce the alert, isolate the failing component, restore service, and verify recovery.
""",
            )
            previous_cwd = Path.cwd()
            try:
                os.chdir(skill_dir)
                valid, message = QUICK_VALIDATE.validate_skill(".")
            finally:
                os.chdir(previous_cwd)

            self.assertTrue(valid, message)

    def test_validator_accepts_quoted_and_multiline_yaml_frontmatter(self):
        for label, frontmatter in (
            (
                "quoted_name_and_description",
                'name: "incident-triage"\ndescription: "Guides incident triage safely."',
            ),
            (
                "folded_block_scalar",
                "name: incident-triage\ndescription: >\n  Guides incident triage\n  when alerts fire.",
            ),
            (
                "literal_block_scalar",
                "name: incident-triage\ndescription: |-\n  Guides incident triage\n  when alerts fire.",
            ),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as output_dir:
                skill_dir = self.write_skill(
                    Path(output_dir),
                    "incident-triage",
                    f"---\n{frontmatter}\n---\n\n# Incident triage\n\nVerify recovery.\n",
                )
                valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                self.assertTrue(valid, message)

    def test_validator_rejects_empty_quoted_and_multiline_angle_brackets(self):
        for label, frontmatter, expected in (
            (
                "empty_double_quoted_description",
                'name: incident-triage\ndescription: ""',
                "missing or empty 'description'",
            ),
            (
                "empty_single_quoted_description",
                "name: incident-triage\ndescription: ''",
                "missing or empty 'description'",
            ),
            (
                "literal_block_with_angle_brackets",
                "name: incident-triage\ndescription: |\n  Handles <raw> input.",
                "angle brackets",
            ),
            (
                "folded_block_with_angle_brackets",
                "name: incident-triage\ndescription: >\n  Handles <raw> input.",
                "angle brackets",
            ),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as output_dir:
                skill_dir = self.write_skill(
                    Path(output_dir),
                    "incident-triage",
                    f"---\n{frontmatter}\n---\n\n# Incident triage\n\nVerify recovery.\n",
                )
                valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                self.assertFalse(valid, f"{label} unexpectedly passed")
                self.assertIn(expected, message.casefold())

    def test_validator_enforces_declared_size_limits(self):
        front = "---\nname: incident-triage\ndescription: Guides triage.\n---\n\n# Incident triage\n"
        filler = "x" * 80
        for label, text, valid_expected in (
            ("whole_file_over", f"# Role\n\n<!-- max-chars: 60 -->\n\n{filler}\n", False),
            ("whole_file_counts_later_sections",
             f"# Role\n\n<!-- max-chars: 60 -->\n\n## Later\n\n{filler}\n", False),
            ("whole_file_under", f"# Role\n\n<!-- max-chars: 200 -->\n\n{filler}\n", True),
            ("section_over", f"# Role\n\n### Checks\n\n<!-- max-chars: 60 -->\n\n{filler}\n", False),
            ("section_ends_at_the_next_heading",
             f"# Role\n\n### Checks\n\n<!-- max-chars: 60 -->\n\n## Next\n\n{filler}\n", True),
            ("fenced_heading_does_not_end_it",
             f"# Role\n\n### Checks\n\n<!-- max-chars: 60 -->\n```sh\n# no\n```\n{filler}\n", False),
            ("mention_is_not_a_limit", f"# Role\n\nUse `<!-- max-chars: 6 -->`.\n\n{filler}\n", True),
            ("fenced_example_is_not_a_limit",
             f"# Role\n\n```\n<!-- max-chars: 6 -->\n```\n\n{filler}\n", True),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as output_dir:
                skill_dir = self.write_skill(Path(output_dir), "incident-triage", front)
                (skill_dir / "references").mkdir()
                (skill_dir / "references" / "role.md").write_text(text, encoding="utf-8")
                valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                self.assertEqual(valid, valid_expected, message)
                if not valid:
                    self.assertIn("references/role.md: section", message)


class SkillPackagerTests(unittest.TestCase):
    def test_packager_excludes_python_cache_artifacts(self):
        with (
            tempfile.TemporaryDirectory() as root_dir,
            tempfile.TemporaryDirectory() as output_dir,
        ):
            skill_dir = Path(root_dir) / "incident-triage"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                """---
name: incident-triage
description: Guides incident triage when a service alert requires diagnosis and recovery.
---

# Incident triage

Reproduce the alert, isolate the failing component, restore service, and verify recovery.
""",
                encoding="utf-8",
            )
            cache_dir = skill_dir / "scripts" / "__pycache__"
            cache_dir.mkdir(parents=True)
            (cache_dir / "helper.cpython-313.pyc").write_bytes(b"cache")

            archive_path = PACKAGE_SKILL.package_skill(skill_dir, output_dir)

            self.assertIsNotNone(archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                names = archive.namelist()
            self.assertEqual(names, ["incident-triage/SKILL.md"])

    def test_packager_cli_usage_mentions_actual_script_path(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "package_skill.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("skills/skill-creator/scripts/package_skill.py", proc.stdout)
        self.assertNotIn("utils/package_skill.py", proc.stdout)

    def test_packager_excludes_evals_and_blocks_invalid_evals(self):
        with (
            tempfile.TemporaryDirectory() as root_dir,
            tempfile.TemporaryDirectory() as output_dir,
        ):
            skill_dir = Path(root_dir) / "sample-skill"
            (skill_dir / "evals" / "files").mkdir(parents=True)
            (skill_dir / "references").mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\nname: sample-skill\ndescription: Sample skill.\n---\n\n# Sample\n",
                encoding="utf-8",
            )
            (skill_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            (skill_dir / "evals" / "files" / "input.txt").write_text("hello\n", encoding="utf-8")
            (skill_dir / "evals" / "cases.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "cases": [
                            {
                                "id": "case-1",
                                "prompt": "Summarize input.txt",
                                "files": ["evals/files/input.txt"],
                                "checks": [{"type": "answer_contains", "text": "hello"}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            archive_path = PACKAGE_SKILL.package_skill(skill_dir, output_dir)
            self.assertIsNotNone(archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(
                    archive.namelist(),
                    ["sample-skill/SKILL.md", "sample-skill/references/guide.md"],
                )

            (skill_dir / "evals" / "cases.json").write_text(
                json.dumps({"version": 1, "cases": [], "bogus": True}),
                encoding="utf-8",
            )
            self.assertIsNone(PACKAGE_SKILL.package_skill(skill_dir, output_dir))


class EvalValidationAndPathContainmentTests(unittest.TestCase):
    def make_skill(self, root: Path, name: str = "sample-skill") -> Path:
        skill_dir = root / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Sample skill.\n---\n\n# Sample\n",
            encoding="utf-8",
        )
        return skill_dir

    def test_valid_cases_file_with_all_check_types_passes_validator_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = self.make_skill(Path(tmp))
            (skill_dir / "evals" / "files").mkdir(parents=True)
            (skill_dir / "evals" / "scripts").mkdir(parents=True)
            (skill_dir / "evals" / "files" / "brief.txt").write_text("data\n", encoding="utf-8")
            (skill_dir / "evals" / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")
            shell_check = skill_dir / "evals" / "scripts" / "check.sh"
            shell_check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            shell_check.chmod(0o755)
            evals_data = {
                "version": 1,
                "cases": [
                    {
                        "id": "case-all_1",
                        "prompt": "Build report.json from brief.txt",
                        "files": ["evals/files/brief.txt"],
                        "checks": [
                            {"type": "file_exists", "path": "report.json"},
                            {"type": "answer_contains", "text": "done"},
                            {"type": "answer_not_contains", "text": "TODO"},
                            {"type": "file_contains", "path": "report.json", "text": "ok"},
                            {"type": "file_not_contains", "path": "report.json", "text": "ERR"},
                            {
                                "type": "json_values",
                                "path": "report.json",
                                "values": {"status": "ok", "items.0.count": 2},
                            },
                            {"type": "script", "path": "evals/scripts/check.py"},
                            {"type": "script", "path": "evals/scripts/check.sh"},
                        ],
                    }
                ],
            }
            (skill_dir / "evals" / "cases.json").write_text(
                json.dumps(evals_data), encoding="utf-8"
            )

            loaded = SCORE_EVALS.load_evals_file(skill_dir)
            self.assertEqual(loaded["cases"][0]["id"], "case-all_1")
            valid, msg = QUICK_VALIDATE.validate_skill(skill_dir)
            self.assertTrue(valid, msg)

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "quick_validate.py"), str(skill_dir)],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_foreign_evals_json_is_ignored_and_skill_stays_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = self.make_skill(Path(tmp))
            (skill_dir / "evals").mkdir()
            (skill_dir / "evals" / "evals.json").write_text(
                json.dumps({"skill_name": "sample-skill", "evals": [{"expected_output": "hi"}]}),
                encoding="utf-8",
            )
            valid, msg = QUICK_VALIDATE.validate_skill(skill_dir)
            self.assertTrue(valid, msg)

    def test_invalid_cases_fields_and_malformed_json_are_refused(self):
        base_case = {
            "id": "case-1",
            "prompt": "Do the task",
            "checks": [{"type": "answer_contains", "text": "ok"}],
        }
        invalid_cases = [
            ("top_not_dict", ["bad"], "top level"),
            ("unknown_top_key", {"version": 1, "cases": [base_case], "extra_key": 1}, "extra_key"),
            ("dropped_triggers_key", {"version": 1, "cases": [base_case], "triggers": {}}, "triggers"),
            ("missing_cases", {"version": 1}, "cases"),
            ("bool_version", {"version": True, "cases": [base_case]}, "version"),
            ("float_version", {"version": 1.0, "cases": [base_case]}, "version"),
            ("wrong_version", {"version": 2, "cases": [base_case]}, "version"),
            ("empty_cases", {"version": 1, "cases": []}, "cases"),
            ("unknown_case_field", {"version": 1, "cases": [{**base_case, "bogus": 1}]}, "bogus"),
            ("bad_case_id", {"version": 1, "cases": [{**base_case, "id": "Bad ID"}]}, "cases[0].id"),
            ("duplicate_case_id", {"version": 1, "cases": [base_case, base_case]}, "duplicate case id"),
            ("empty_prompt", {"version": 1, "cases": [{**base_case, "prompt": "   "}]}, "cases[0].prompt"),
            (
                "missing_input_file",
                {"version": 1, "cases": [{**base_case, "files": ["evals/files/missing.txt"]}]},
                "cases[0].files[0]",
            ),
            (
                "duplicate_input_basename",
                {
                    "version": 1,
                    "cases": [{**base_case, "files": ["evals/files/a.txt", "evals/more/a.txt"]}],
                },
                "cases[0].files[1]",
            ),
            (
                "reserved_input_basename",
                {"version": 1, "cases": [{**base_case, "files": ["evals/files/meta.json"]}]},
                "cases[0].files[0]",
            ),
            (
                "file_exists_on_answer",
                {"version": 1, "cases": [{**base_case, "checks": [{"type": "file_exists", "path": "answer.md"}]}]},
                "cases[0].checks[0].path",
            ),
            (
                "file_exists_on_meta",
                {"version": 1, "cases": [{**base_case, "checks": [{"type": "file_exists", "path": "meta.json"}]}]},
                "cases[0].checks[0].path",
            ),
            (
                "file_exists_on_input_name",
                {
                    "version": 1,
                    "cases": [
                        {
                            **base_case,
                            "files": ["evals/files/a.txt"],
                            "checks": [{"type": "file_exists", "path": "a.txt"}],
                        }
                    ],
                },
                "cases[0].checks[0].path",
            ),
            ("empty_checks", {"version": 1, "cases": [{**base_case, "checks": []}]}, "cases[0].checks"),
            (
                "unsupported_check_type",
                {"version": 1, "cases": [{**base_case, "checks": [{"type": "llm_judge"}]}]},
                "cases[0].checks[0].type",
            ),
            (
                "removed_label_field",
                {
                    "version": 1,
                    "cases": [{**base_case, "checks": [{"type": "answer_contains", "text": "ok", "label": "x"}]}],
                },
                "label",
            ),
            (
                "removed_case_sensitive_field",
                {
                    "version": 1,
                    "cases": [
                        {**base_case, "checks": [{"type": "answer_contains", "text": "ok", "case_sensitive": False}]}
                    ],
                },
                "case_sensitive",
            ),
            (
                "removed_script_args_field",
                {
                    "version": 1,
                    "cases": [
                        {
                            **base_case,
                            "checks": [{"type": "script", "path": "evals/scripts/check.py", "args": ["--flag"]}],
                        }
                    ],
                },
                "args",
            ),
            (
                "non_executable_markdown_script",
                {"version": 1, "cases": [{**base_case, "checks": [{"type": "script", "path": "SKILL.md"}]}]},
                "cases[0].checks[0].path",
            ),
            (
                "non_executable_shell_script",
                {
                    "version": 1,
                    "cases": [{**base_case, "checks": [{"type": "script", "path": "evals/scripts/noexec.sh"}]}],
                },
                "cases[0].checks[0].path",
            ),
            (
                "bad_json_values_dot_path",
                {
                    "version": 1,
                    "cases": [
                        {
                            **base_case,
                            "checks": [{"type": "json_values", "path": "out.json", "values": {"a..b": 1}}],
                        }
                    ],
                },
                "cases[0].checks[0].values",
            ),
            (
                "too_long_input_filename",
                {"version": 1, "cases": [{**base_case, "files": ["evals/" + "a" * 300]}]},
                "cases[0].files[0]",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = self.make_skill(Path(tmp))
            (skill_dir / "evals" / "files").mkdir(parents=True)
            (skill_dir / "evals" / "more").mkdir(parents=True)
            (skill_dir / "evals" / "scripts").mkdir(parents=True)
            (skill_dir / "evals" / "files" / "a.txt").write_text("a\n", encoding="utf-8")
            (skill_dir / "evals" / "more" / "a.txt").write_text("b\n", encoding="utf-8")
            (skill_dir / "evals" / "files" / "meta.json").write_text("{}\n", encoding="utf-8")
            (skill_dir / "evals" / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")
            (skill_dir / "evals" / "scripts" / "noexec.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            for label, payload, expected in invalid_cases:
                with self.subTest(label=label):
                    (skill_dir / "evals" / "cases.json").write_text(
                        json.dumps(payload), encoding="utf-8"
                    )
                    valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                    self.assertFalse(valid, f"{label} unexpectedly passed")
                    self.assertIn(expected, message)

            raw_malformed = [
                (
                    "duplicate_checks_key",
                    '{"version": 1, "cases": [{"id": "c1", "prompt": "p", '
                    '"checks": [{"type": "script", "path": "missing.py"}], '
                    '"checks": [{"type": "answer_contains", "text": "ok"}]}]}',
                    "duplicate JSON key 'checks'",
                ),
                (
                    "duplicate_values_key",
                    '{"version": 1, "cases": [{"id": "c1", "prompt": "p", '
                    '"checks": [{"type": "json_values", "path": "a.json", '
                    '"values": {"k": 1, "k": 2}}]}]}',
                    "duplicate JSON key 'k'",
                ),
                (
                    "nan_constant",
                    '{"version": 1, "cases": [{"id": "c1", "prompt": "p", '
                    '"checks": [{"type": "json_values", "path": "a.json", "values": {"x": NaN}}]}]}',
                    "NaN",
                ),
                (
                    "overflow_float_infinity",
                    '{"version": 1, "cases": [{"id": "c1", "prompt": "p", '
                    '"checks": [{"type": "json_values", "path": "a.json", "values": {"x": 1e999}}]}]}',
                    "non-finite",
                ),
                (
                    "lone_surrogate_path",
                    '{"version": 1, "cases": [{"id": "c1", "prompt": "p", '
                    '"files": ["evals/files/\\ud800.txt"], '
                    '"checks": [{"type": "answer_contains", "text": "ok"}]}]}',
                    "cases[0].files[0]",
                ),
                (
                    "deeply_nested_json",
                    "[" * 200000 + "]" * 200000,
                    "invalid JSON",
                ),
            ]
            for label, raw_text, expected in raw_malformed:
                with self.subTest(label=label):
                    (skill_dir / "evals" / "cases.json").write_text(raw_text, encoding="utf-8")
                    valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                    self.assertFalse(valid, f"{label} unexpectedly passed")
                    self.assertIn(expected, message)

    def test_path_containment_and_symlink_escapes_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "secret.txt"
            outside.write_text("secret\n", encoding="utf-8")
            outside_dir = root / "outside_evals"
            outside_dir.mkdir()

            skill_dir = self.make_skill(root)
            (skill_dir / "evals" / "files").mkdir(parents=True)
            (skill_dir / "evals" / "files" / "real.txt").write_text("ok\n", encoding="utf-8")
            (skill_dir / "evals" / "files" / "escape.txt").symlink_to(outside)
            (skill_dir / "evals" / "files" / "broken_escape.txt").symlink_to(root / "missing.txt")
            (skill_dir / "evals" / "files" / "to_root").symlink_to(skill_dir)
            (skill_dir / "evals" / "files" / "inside_link.txt").symlink_to(
                skill_dir / "evals" / "files" / "real.txt"
            )

            # Symlink staying inside skill folder is allowed.
            resolved = SCORE_EVALS.resolve_contained_path(
                skill_dir, "evals/files/inside_link.txt", "f", must_exist=True, expect_file=True
            )
            self.assertEqual(resolved, (skill_dir / "evals" / "files" / "real.txt").resolve())

            for bad_path in (
                "",
                "../secret.txt",
                "evals/../../secret.txt",
                "/etc/passwd",
                "evals\\files\\real.txt",
                "C:secret.txt",
                "evals/files/bad\x00name.txt",
                "evals//files/real.txt",
                "evals/files/escape.txt",
                "evals/files/broken_escape.txt",
                "evals/files/to_root",
            ):
                with self.subTest(bad_path=bad_path):
                    with self.assertRaises(SCORE_EVALS.EvalValidationError):
                        SCORE_EVALS.resolve_contained_path(skill_dir, bad_path, "test_field")

            # Escaping evals/cases.json symlink fails quick_validate.
            (skill_dir / "evals" / "cases.json").symlink_to(outside)
            valid, msg = QUICK_VALIDATE.validate_skill(skill_dir)
            self.assertFalse(valid)
            self.assertIn("escapes", msg)

            # Escaping top-level evals symlink fails quick_validate (in-process and CLI).
            skill2 = self.make_skill(root, "escape-evals-dir")
            (skill2 / "evals").symlink_to(outside_dir)
            valid, msg = QUICK_VALIDATE.validate_skill(skill2)
            self.assertFalse(valid)
            self.assertIn("escapes", msg)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "quick_validate.py"), str(skill2)],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("escapes", proc.stdout)

            # Regular file named evals fails quick_validate.
            skill3 = self.make_skill(root, "file-evals")
            (skill3 / "evals").write_text("not a dir", encoding="utf-8")
            valid, msg = QUICK_VALIDATE.validate_skill(skill3)
            self.assertFalse(valid)
            self.assertIn("directory", msg)


class EvalScoringCheckTests(unittest.TestCase):
    def make_skill(self, root: Path, name: str = "sample-skill") -> Path:
        skill_dir = root / name
        (skill_dir / "evals" / "scripts").mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Sample skill.\n---\n\n# Sample\n",
            encoding="utf-8",
        )
        return skill_dir

    def test_all_builtin_check_types_and_edge_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill(root)
            run_dir = root / "run-1"
            run_dir.mkdir()
            outside = root / "secret.txt"
            outside.write_text("secret-token\n", encoding="utf-8")

            (run_dir / "report.txt").write_text("status: ready\n", encoding="utf-8")
            (run_dir / "subdir").mkdir()
            (run_dir / "binary.dat").write_bytes(b"\xff\xfe\x00")
            (run_dir / "escape.txt").symlink_to(outside)
            (run_dir / "data.json").write_text(
                json.dumps(
                    {
                        "flag": True,
                        "count": 1,
                        "nested": {"items": [{"name": "alpha", "ok": False}]},
                    }
                ),
                encoding="utf-8",
            )
            (run_dir / "bad.json").write_text('{"a": 1, "a": 2}', encoding="utf-8")
            answer = "All tasks finished cleanly."

            cases = [
                ("file_exists_pass", {"type": "file_exists", "path": "report.txt"}, True),
                ("file_exists_missing", {"type": "file_exists", "path": "nope.txt"}, False),
                ("file_exists_dir", {"type": "file_exists", "path": "subdir"}, False),
                ("file_exists_escape", {"type": "file_exists", "path": "escape.txt"}, False),
                ("answer_contains_pass", {"type": "answer_contains", "text": "finished"}, True),
                ("answer_contains_fail", {"type": "answer_contains", "text": "missing"}, False),
                ("answer_not_contains_pass", {"type": "answer_not_contains", "text": "TODO"}, True),
                ("answer_not_contains_fail", {"type": "answer_not_contains", "text": "finished"}, False),
                ("file_contains_pass", {"type": "file_contains", "path": "report.txt", "text": "ready"}, True),
                ("file_contains_missing_file", {"type": "file_contains", "path": "nope.txt", "text": "x"}, False),
                ("file_contains_escape", {"type": "file_contains", "path": "escape.txt", "text": "secret"}, False),
                ("file_not_contains_pass", {"type": "file_not_contains", "path": "report.txt", "text": "ERR"}, True),
                ("file_not_contains_fail", {"type": "file_not_contains", "path": "report.txt", "text": "ready"}, False),
                ("file_not_contains_missing_file", {"type": "file_not_contains", "path": "nope.txt", "text": "x"}, False),
                ("file_not_contains_unreadable", {"type": "file_not_contains", "path": "binary.dat", "text": "x"}, False),
                ("file_not_contains_escape", {"type": "file_not_contains", "path": "escape.txt", "text": "other"}, False),
                ("json_valid_only", {"type": "json_values", "path": "data.json", "values": {}}, True),
                ("json_duplicate_key_fails", {"type": "json_values", "path": "bad.json", "values": {}}, False),
                (
                    "json_nested_pass",
                    {
                        "type": "json_values",
                        "path": "data.json",
                        "values": {"flag": True, "count": 1, "nested.items.0.name": "alpha", "nested.items.0.ok": False},
                    },
                    True,
                ),
                ("json_bool_vs_int_fail", {"type": "json_values", "path": "data.json", "values": {"flag": 1}}, False),
                ("json_int_vs_bool_fail", {"type": "json_values", "path": "data.json", "values": {"count": True}}, False),
                ("json_list_oob", {"type": "json_values", "path": "data.json", "values": {"nested.items.5.name": "x"}}, False),
                ("json_non_ascii_index", {"type": "json_values", "path": "data.json", "values": {"nested.items.\u0660.name": "alpha"}}, False),
            ]
            for label, check, expected in cases:
                with self.subTest(label=label):
                    ok, reason = SCORE_EVALS.evaluate_check(check, skill_dir, run_dir, answer)
                    self.assertEqual(ok, expected, f"{label}: {reason}")

            # Failed json_values reports distinct values for 8-item lists and 5-key dicts,
            # and notes when truncated representations match.
            (run_dir / "diff.json").write_text(
                json.dumps(
                    {
                        "nums": [0, 1, 2, 3, 4, 5, 6, 99],
                        "obj": {"a": 1, "b": 1, "c": 1, "d": 1, "e": 2},
                        "long": "a" * 150 + "Y" + "a" * 150,
                    }
                ),
                encoding="utf-8",
            )
            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "json_values", "path": "diff.json", "values": {"nums": list(range(8))}},
                skill_dir, run_dir, answer,
            )
            self.assertFalse(ok)
            self.assertIn("7]", reason)
            self.assertIn("99]", reason)

            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "json_values", "path": "diff.json", "values": {"obj": {"a": 1, "b": 1, "c": 1, "d": 1, "e": 1}}},
                skill_dir, run_dir, answer,
            )
            self.assertFalse(ok)
            self.assertIn("'e': 1", reason)
            self.assertIn("'e': 2", reason)

            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "json_values", "path": "diff.json", "values": {"long": "a" * 150 + "X" + "a" * 150}},
                skill_dir, run_dir, answer,
            )
            self.assertFalse(ok)
            self.assertIn("(they differ after the part shown)", reason)

    def test_script_check_opt_in_cwd_start_failure_and_process_group_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill(root)
            run_dir = root / "run-1"
            run_dir.mkdir()
            (run_dir / "marker.txt").write_text("present\n", encoding="utf-8")

            ok_py = skill_dir / "evals" / "scripts" / "ok.py"
            ok_py.write_text(
                "from pathlib import Path; import sys\n"
                "sys.exit(0 if Path('marker.txt').is_file() else 1)\n",
                encoding="utf-8",
            )
            fail_py = skill_dir / "evals" / "scripts" / "fail.py"
            fail_py.write_text("import sys; print('check failed here'); sys.exit(3)\n", encoding="utf-8")
            sh_ok = skill_dir / "evals" / "scripts" / "ok.sh"
            sh_ok.write_text("#!/bin/sh\ntest -f marker.txt\n", encoding="utf-8")
            sh_ok.chmod(0o755)
            bad_shebang = skill_dir / "evals" / "scripts" / "bad.sh"
            bad_shebang.write_text("#!/nonexistent/ua_missing_interp\nexit 0\n", encoding="utf-8")
            bad_shebang.chmod(0o755)
            bad_env = skill_dir / "evals" / "scripts" / "bad_env.sh"
            bad_env.write_text("#!/usr/bin/env ua_nosuchinterp_xyz\nexit 0\n", encoding="utf-8")
            bad_env.chmod(0o755)
            exit_126 = skill_dir / "evals" / "scripts" / "exit126.sh"
            exit_126.write_text("#!/bin/sh\nexit 126\n", encoding="utf-8")
            exit_126.chmod(0o755)
            spawner = skill_dir / "evals" / "scripts" / "spawner.py"
            spawner.write_text(
                "import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', "
                "\"import time; from pathlib import Path; time.sleep(0.45); Path('late.txt').write_text('leaked')\"])\n"
                "time.sleep(10)\n",
                encoding="utf-8",
            )
            normal_spawner = skill_dir / "evals" / "scripts" / "normal_spawner.py"
            normal_spawner.write_text(
                "import subprocess, sys\n"
                "subprocess.Popen([sys.executable, '-c', "
                "\"import time; from pathlib import Path; time.sleep(0.35); "
                "Path('late_normal.txt').write_text('leaked')\"], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            noisy_py = skill_dir / "evals" / "scripts" / "noisy.py"
            noisy_py.write_text(
                "import sys\n"
                "chunk = 'x' * 65536 + '\\n'\n"
                "for _ in range(64):\n"
                "    sys.stdout.write(chunk)\n"
                "sys.stdout.write('FINAL_ERR_MARKER\\n')\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )

            # Without allow_scripts, script checks are refused without running.
            with self.assertRaises(SCORE_EVALS.ScriptExecutionDisabledError):
                SCORE_EVALS.evaluate_check({"type": "script", "path": "evals/scripts/ok.py"}, skill_dir, run_dir, "ok")

            # Python and executable shell scripts run with cwd=run_dir.
            ok, _ = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/ok.py"}, skill_dir, run_dir, "ok", allow_scripts=True
            )
            self.assertTrue(ok)
            ok, _ = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/ok.sh"}, skill_dir, run_dir, "ok", allow_scripts=True
            )
            self.assertTrue(ok)

            # Non-zero exit fails with bounded output tail.
            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/fail.py"}, skill_dir, run_dir, "ok", allow_scripts=True
            )
            self.assertFalse(ok)
            self.assertIn("exit 3", reason)
            self.assertIn("check failed here", reason)

            # Scripts failing to start (missing interpreter, env exit 127, exit 126) stop scoring.
            for bad_path in ("evals/scripts/bad.sh", "evals/scripts/bad_env.sh", "evals/scripts/exit126.sh"):
                with self.subTest(bad_path=bad_path):
                    with self.assertRaises(SCORE_EVALS.ScriptExecutionError):
                        SCORE_EVALS.evaluate_check(
                            {"type": "script", "path": bad_path}, skill_dir, run_dir, "ok", allow_scripts=True
                        )

            # Timed-out script has its whole process group killed so child cannot write later.
            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/spawner.py"},
                skill_dir,
                run_dir,
                "ok",
                allow_scripts=True,
                script_timeout=0.15,
            )
            self.assertFalse(ok)
            self.assertIn("timed out", reason)
            time.sleep(0.6)
            self.assertFalse((run_dir / "late.txt").exists(), "Child process survived timeout and wrote to run folder")

            # Normal exit 0 also stops the process group so detached helpers cannot write later.
            ok, _ = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/normal_spawner.py"},
                skill_dir,
                run_dir,
                "ok",
                allow_scripts=True,
            )
            self.assertTrue(ok)
            time.sleep(0.55)
            self.assertFalse(
                (run_dir / "late_normal.txt").exists(),
                "Child process survived normal exit and wrote to run folder",
            )

            # Multi-megabyte script output reads only the tail and stays bounded.
            ok, reason = SCORE_EVALS.evaluate_check(
                {"type": "script", "path": "evals/scripts/noisy.py"},
                skill_dir,
                run_dir,
                "ok",
                allow_scripts=True,
            )
            self.assertFalse(ok)
            self.assertIn("FINAL_ERR_MARKER", reason)
            self.assertLess(len(reason), 250)

    def test_score_evals_imports_stdlib_only_without_network_or_model_clients(self):
        source = (SCRIPTS / "score_evals.py").read_text(encoding="utf-8")
        tree = ast.parse(source, feature_version=(3, 11))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {"urllib", "http", "socket", "ssl", "ftplib", "smtplib", "requests", "httpx", "openai", "anthropic", "boto3"}
        self.assertTrue(imported.isdisjoint(forbidden), f"Forbidden imports: {imported & forbidden}")
        self.assertTrue(imported.issubset(sys.stdlib_module_names), f"Non-stdlib imports: {imported - sys.stdlib_module_names}")
        long_lines = [idx + 1 for idx, line in enumerate(source.splitlines()) if len(line) > 120]
        self.assertEqual(long_lines, [], f"Lines over 120 chars: {long_lines}")


class EvalVerdictTableTests(unittest.TestCase):
    def test_pass_and_metric_verdict_table(self):
        pass_table = [
            ("3_vs_0_too_few", (0, 3, 3, 3), "not enough runs (needs 4 per side)", None),
            ("4_vs_0_better", (0, 4, 4, 4), "better", 2 / 70),
            ("0_vs_4_worse", (4, 4, 0, 4), "worse", 2 / 70),
            ("4_vs_1_no_diff", (1, 4, 4, 4), "no difference shown", 8 / 56),
            ("5_vs_1_better", (1, 5, 5, 5), "better", 10 / 210),
            ("equal_all_pass", (4, 4, 4, 4), "no difference shown", 1.0),
            ("equal_half_pass", (2, 4, 2, 4), "no difference shown", 1.0),
            ("equal_zero_pass", (0, 4, 0, 4), "no difference shown", 1.0),
            ("unequal_counts_sufficient", (0, 5, 4, 4), "better", 1 / 126),
            ("unequal_counts_too_few", (0, 5, 3, 3), "not enough runs (needs 4 per side)", None),
            ("large_counts_no_overflow", (500, 1000, 550, 1000), "better", None),
        ]
        for label, args, expected_verdict, expected_p in pass_table:
            with self.subTest(label=label):
                res = SCORE_EVALS.compare_passes(*args)
                self.assertEqual(res["verdict"], expected_verdict)
                if expected_p is not None:
                    self.assertAlmostEqual(res["p_value"], expected_p, places=6)
                elif expected_verdict.startswith("not enough"):
                    self.assertIsNone(res["p_value"])
                else:
                    self.assertAlmostEqual(res["p_value"], 0.0282, places=3)

        # Independent verdicts: more passes at higher cost never hides cost.
        higher_cost = SCORE_EVALS.compare_sides(
            0, 4, 4, 4,
            base_tokens=[100, 110, 120, 130], cand_tokens=[200, 210, 220, 230],
            base_seconds=[1.0, 1.1, 1.2, 1.3], cand_seconds=[2.0, 2.1, 2.2, 2.3],
        )
        self.assertEqual(higher_cost["passes"]["verdict"], "better")
        self.assertEqual(higher_cost["tokens"]["verdict"], "dearer")
        self.assertEqual(higher_cost["seconds"]["verdict"], "slower")

        # Independent verdicts: equal passes at lower cost keeps passes as no difference shown.
        lower_cost = SCORE_EVALS.compare_sides(
            4, 4, 4, 4,
            base_tokens=[200, 210, 220, 230], cand_tokens=[100, 110, 120, 130],
            base_seconds=[2.0, 2.1, 2.2, 2.3], cand_seconds=[1.0, 1.1, 1.2, 1.3],
        )
        self.assertEqual(lower_cost["passes"]["verdict"], "no difference shown")
        self.assertEqual(lower_cost["tokens"]["verdict"], "cheaper")
        self.assertEqual(lower_cost["seconds"]["verdict"], "faster")

        # Overlapping, touching, equal, and under-minimum numeric metrics.
        self.assertEqual(SCORE_EVALS.compare_metric([10, 20, 15, 18], [20, 25, 30, 22], "cheaper", "dearer")["verdict"], "no difference shown")
        self.assertEqual(SCORE_EVALS.compare_metric([10, 10, 10, 10], [10, 10, 10, 10], "cheaper", "dearer")["verdict"], "no difference shown")
        self.assertEqual(SCORE_EVALS.compare_metric([10, 11, 12], [1, 2, 3], "cheaper", "dearer")["verdict"], "not enough runs (needs 4 per side)")
        self.assertIsNone(SCORE_EVALS.compare_metric([], [], "cheaper", "dearer"))


class EvalResultsAndCliTests(unittest.TestCase):
    def make_skill_with_cases(self, root: Path, cases: list[dict]) -> Path:
        skill_dir = root / "demo-skill"
        (skill_dir / "evals").mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: demo-skill\ndescription: Demo skill.\n---\n\n# Demo\n",
            encoding="utf-8",
        )
        (skill_dir / "evals" / "cases.json").write_text(
            json.dumps({"version": 1, "cases": cases}), encoding="utf-8"
        )
        return skill_dir

    def write_run(
        self,
        results_dir: Path,
        side: str,
        case_id: str,
        run_id: str,
        *,
        answer: str | None = "PASS",
        meta: dict | None = None,
        write_meta: bool = True,
    ) -> Path:
        run_dir = results_dir / side / case_id / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        if answer is not None:
            (run_dir / "answer.md").write_text(answer, encoding="utf-8")
        if write_meta:
            (run_dir / "meta.json").write_text(json.dumps(meta if meta is not None else {"status": "ok"}), encoding="utf-8")
        return run_dir

    def test_missing_and_cutoff_runs_are_never_scored_and_asymmetry_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [{"id": "c1", "prompt": "Say PASS", "checks": [{"type": "answer_contains", "text": "PASS"}]}],
            )
            res_dir = root / "results"
            # Baseline: 8 complete passing runs.
            for i in range(1, 9):
                self.write_run(res_dir, "without-skill", "c1", f"run-{i}", answer="PASS", meta={"status": "ok", "tokens": 100 + i})
            # Candidate: 4 complete passing runs + 4 missing/cut-off runs of different kinds.
            for i in range(1, 5):
                self.write_run(res_dir, "with-skill", "c1", f"run-{i}", answer="PASS", meta={"status": "ok", "tokens": 50 + i})
            # Partial answer.md WITHOUT meta.json must be missing, never pass or fail.
            self.write_run(res_dir, "with-skill", "c1", "run-5", answer="PASS partial", write_meta=False)
            # Non-ok status.
            self.write_run(res_dir, "with-skill", "c1", "run-6", answer="PASS", meta={"status": "timeout"})
            # Empty answer.md even with status=ok.
            self.write_run(res_dir, "with-skill", "c1", "run-7", answer="   \n", meta={"status": "ok"})
            # run-8 absent on candidate side -> missing on this side.

            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            case = report["cases"][0]
            self.assertEqual(case["baseline"]["complete"], 8)
            self.assertEqual(case["baseline"]["missing"], 0)
            self.assertEqual(case["candidate"]["complete"], 4)
            self.assertEqual(case["candidate"]["missing"], 4)
            self.assertEqual(case["candidate"]["passes"], 4)
            reasons = dict(case["candidate"]["missing_runs"])
            self.assertIn("missing meta.json", reasons["run-5"])
            self.assertIn("timeout", reasons["run-6"])
            self.assertIn("empty answer.md", reasons["run-7"])
            self.assertIn("missing on this side", reasons["run-8"])
            self.assertTrue(case["warnings"])
            self.assertIn("missing run counts differ", case["warnings"][0])
            text = SCORE_EVALS.format_report(report)
            self.assertIn("4 complete, 4 missing (of 8)", text)
            self.assertIn("Warning: missing run counts differ", text)

    def test_overall_pooling_rules_and_warnings(self):
        # 1. Missing runs changing case mix: easy 9/9 both sides; hard 0/9 cand, 9 missing base.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "easy", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "hard", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(1, 10):
                self.write_run(res_dir, "without-skill", "easy", f"r{i}", answer="PASS")
                self.write_run(res_dir, "with-skill", "easy", f"r{i}", answer="PASS")
                self.write_run(res_dir, "without-skill", "hard", f"r{i}", answer="cut off", write_meta=False)
                self.write_run(res_dir, "with-skill", "hard", f"r{i}", answer="FAIL")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["left_out"], ["hard"])
            self.assertEqual(report["overall"]["passes"]["verdict"], "no difference shown")
            self.assertTrue(any("missing run counts differ" in w for w in report["overall"]["warnings"]))

        # 2. One case driving overall passes + opposite-direction warning.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "c2", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "c3", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(1, 6):
                self.write_run(res_dir, "without-skill", "c1", f"r{i}", answer="FAIL")
                self.write_run(res_dir, "with-skill", "c1", f"r{i}", answer="PASS")
                for cid in ("c2", "c3"):
                    self.write_run(res_dir, "without-skill", cid, f"r{i}", answer="PASS")
                    self.write_run(res_dir, "with-skill", cid, f"r{i}", answer="PASS")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["passes"]["verdict"], "better")
            self.assertTrue(any("only one case (c1)" in w for w in report["overall"]["warnings"]))

            # Make c2 worse (3/5 vs 5/5) while c3 also improves (0/5 -> 5/5) -> overall better with opposite warning.
            for i in range(1, 6):
                self.write_run(res_dir, "without-skill", "c3", f"r{i}", answer="FAIL")
                self.write_run(res_dir, "with-skill", "c2", f"r{i}", answer="PASS" if i <= 3 else "FAIL")
            report2 = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report2["overall"]["passes"]["verdict"], "better")
            self.assertTrue(any("opposite direction: c2" in w for w in report2["overall"]["warnings"]))

        # 3. Different-scale cases where raw pooling would overlap, but per-case tokens both halve.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "small", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "large", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "without-skill", "small", f"r{i}", meta={"status": "ok", "tokens": 1000 + i * 25, "seconds": 10.0 + i})
                self.write_run(res_dir, "with-skill", "small", f"r{i}", meta={"status": "ok", "tokens": 500 + i * 10, "seconds": 5.0 + i * 0.2})
                self.write_run(res_dir, "without-skill", "large", f"r{i}", meta={"status": "ok", "tokens": 10000 + i * 250, "seconds": 100.0 + i})
                self.write_run(res_dir, "with-skill", "large", f"r{i}", meta={"status": "ok", "tokens": 5000 + i * 100, "seconds": 50.0 + i * 0.5})
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["tokens"], "cheaper in 2 of 2 cases, dearer in none")
            self.assertEqual(report["overall"]["seconds"], "faster in 2 of 2 cases, slower in none")
            text = SCORE_EVALS.format_report(report)
            self.assertIn("not independent evidence about other tasks", text)

        # 4. No case moved, uneven run counts (Simpson's paradox): overall never says better/worse.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "easy", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "hard", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "without-skill", "easy", f"r{i}", answer="PASS")
            for i in range(12):
                self.write_run(res_dir, "with-skill", "easy", f"r{i}", answer="PASS")
                self.write_run(res_dir, "without-skill", "hard", f"r{i}", answer="FAIL")
            for i in range(4):
                self.write_run(res_dir, "with-skill", "hard", f"r{i}", answer="FAIL")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["passes"]["verdict"], "no difference shown")
            self.assertEqual(report["overall"]["passes_by_case"], "better in 0 of 2 cases, worse in none")
            self.assertTrue(any("compares within cases" in w for w in report["overall"]["warnings"]))

            report_rev = SCORE_EVALS.score_results(
                skill_dir, res_dir, baseline="with-skill", candidate="without-skill"
            )
            self.assertEqual(report_rev["overall"]["passes"]["verdict"], "no difference shown")
            self.assertEqual(report_rev["overall"]["passes_by_case"], "better in 0 of 2 cases, worse in none")
            self.assertTrue(any("compares within cases" in w for w in report_rev["overall"]["warnings"]))

        # 5. One case fixed, one case broken at normal 4 runs: opposite directions still named.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "a", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "b", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "without-skill", "a", f"r{i}", answer="FAIL")
                self.write_run(res_dir, "with-skill", "a", f"r{i}", answer="PASS")
                self.write_run(res_dir, "without-skill", "b", f"r{i}", answer="PASS")
                self.write_run(res_dir, "with-skill", "b", f"r{i}", answer="FAIL")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["passes"]["verdict"], "no difference shown")
            self.assertEqual(report["overall"]["passes_by_case"], "better in 1 of 2 cases, worse in 1")
            self.assertTrue(
                any("opposite directions" in w and "a" in w and "b" in w for w in report["overall"]["warnings"])
            )
            text = SCORE_EVALS.format_report(report)
            self.assertIn("Passes by case: better in 1 of 2 cases, worse in 1", text)

        # 6. Three cases where only one has 4 runs: single-case warning still fires.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "c2", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "c3", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "without-skill", "c1", f"r{i}", answer="FAIL")
                self.write_run(res_dir, "with-skill", "c1", f"r{i}", answer="PASS")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["passes"]["verdict"], "better")
            self.assertEqual(
                report["overall"]["passes_by_case"],
                "better in 1 of 3 cases, worse in none (2 without enough runs)",
            )
            self.assertTrue(any("only one case (c1)" in w for w in report["overall"]["warnings"]))

    def test_unknown_case_folders_warn_and_empty_case_reports_no_runs_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {"id": "a", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "b", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "without-skill", "a", f"r{i}", answer="PASS")
                self.write_run(res_dir, "with-skill", "a", f"r{i}", answer="PASS")
                self.write_run(res_dir, "without-skill", "bb", f"r{i}", answer="PASS")
                self.write_run(res_dir, "with-skill", "bb", f"r{i}", answer="FAIL")
            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            self.assertEqual(report["overall"]["unknown_cases"], ["bb"])
            self.assertTrue(any("unknown case folder" in w and "bb" in w for w in report["overall"]["warnings"]))
            text = SCORE_EVALS.format_report(report)
            self.assertIn("Case: b\n  Runs: no runs found", text)
            self.assertNotIn("0 complete, 0 missing (of 0)", text)

    def test_output_bounding_escape_safety_and_overflow_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [
                    {
                        "id": "c-json",
                        "prompt": "p",
                        "checks": [{"type": "json_values", "path": "o.json", "values": {"val": 1}}],
                    },
                    {
                        "id": "c-esc",
                        "prompt": "p",
                        "checks": [{"type": "script", "path": "evals/scripts/esc.py"}],
                    },
                    {
                        "id": "c-overflow",
                        "prompt": "p",
                        "checks": [{"type": "answer_contains", "text": "PASS"}],
                    },
                    {
                        "id": "c-surrogate",
                        "prompt": "p",
                        "checks": [{"type": "answer_contains", "text": "line1\n\ud800" + "z" * 350}],
                    },
                ],
            )
            (skill_dir / "evals" / "scripts").mkdir(parents=True)
            (skill_dir / "evals" / "scripts" / "esc.py").write_text(
                "import sys; sys.stdout.write('\\x1b[2Jdanger\\n'); sys.exit(1)\n",
                encoding="utf-8",
            )
            res_dir = root / "results"
            huge_json = json.dumps({"val": list(range(60000))})
            for side in ("without-skill", "with-skill"):
                r_json = self.write_run(res_dir, side, "c-json", "r1")
                (r_json / "o.json").write_text(huge_json, encoding="utf-8")
                self.write_run(res_dir, side, "c-esc", "r1")
                r_ov = self.write_run(res_dir, side, "c-overflow", "r1", write_meta=False)
                (r_ov / "meta.json").write_text('{"status": "ok", "seconds": ' + "9" * 401 + "}", encoding="utf-8")
                self.write_run(
                    res_dir, side, "c-overflow", "r2", meta={"status": "\x1b[31m" + "s" * 400}
                )
                self.write_run(res_dir, side, "c-overflow", "r\x1b[2J")
                self.write_run(res_dir, side, "c-overflow", "line\nWarning: fake")
                self.write_run(res_dir, side, "c-overflow", "r\u2028fail", answer="FAIL")
                self.write_run(res_dir, side, "c-overflow", "r_fail", answer="FAIL")
                if os.name == "posix":
                    self.write_run(res_dir, side, "c-overflow", os.fsdecode(b"bad\xffname"))
                self.write_run(res_dir, side, "c-surrogate", "r1", answer="no match")

            report = SCORE_EVALS.score_results(skill_dir, res_dir, allow_scripts=True)
            text = SCORE_EVALS.format_report(report)
            self.assertLess(len(text), 8000)
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\u2028", text)
            self.assertFalse(any(line.startswith("Warning: fake") for line in text.splitlines()))
            self.assertIn("\\x1b[2J", text)
            self.assertIn("\\ud800", text)
            text.encode("utf-8")
            ov_case = next(c for c in report["cases"] if c["id"] == "c-overflow")
            self.assertEqual(ov_case["baseline"]["complete"], 1)
            self.assertEqual(ov_case["baseline"]["missing"], 6 if os.name == "posix" else 5)

            strict_env = {**os.environ, "PYTHONIOENCODING": "utf-8:strict"}
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill_dir), str(res_dir), "--allow-scripts"],
                capture_output=True, text=True, check=False, timeout=10, env=strict_env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("\x1b", proc.stdout)
            self.assertNotIn("\u2028", proc.stdout)
            self.assertFalse(any(line.startswith("Warning: fake") for line in proc.stdout.splitlines()))

    def test_results_symlink_escape_guards_and_unequal_complete_counts_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]}],
            )
            outside = root / "outside"
            outside_run = outside / "complete-run"
            outside_run.mkdir(parents=True)
            (outside_run / "meta.json").write_text('{"status": "ok"}', encoding="utf-8")
            (outside_run / "answer.md").write_text("PASS", encoding="utf-8")

            res_dir = root / "results"
            # Baseline: 4 complete runs; Candidate: 6 complete runs + 3 escaping symlink runs.
            for i in range(4):
                self.write_run(res_dir, "without-skill", "c1", f"r{i}")
            for i in range(6):
                self.write_run(res_dir, "with-skill", "c1", f"r{i}")

            cand_case = res_dir / "with-skill" / "c1"
            (cand_case / "link-dir").symlink_to(outside_run)

            link_meta = cand_case / "link-meta"
            link_meta.mkdir()
            (link_meta / "meta.json").symlink_to(outside_run / "meta.json")
            (link_meta / "answer.md").write_text("PASS", encoding="utf-8")

            link_answer = cand_case / "link-answer"
            link_answer.mkdir()
            (link_answer / "meta.json").write_text('{"status": "ok"}', encoding="utf-8")
            (link_answer / "answer.md").symlink_to(outside_run / "answer.md")

            report = SCORE_EVALS.score_results(skill_dir, res_dir)
            case = report["cases"][0]
            self.assertEqual(case["baseline"]["complete"], 4)
            self.assertEqual(case["candidate"]["complete"], 6)
            reasons = dict(case["candidate"]["missing_runs"])
            for rid in ("link-dir", "link-meta", "link-answer"):
                self.assertIn(rid, reasons)
                self.assertIn("escapes", reasons[rid])
            self.assertTrue(
                any("complete run counts differ" in w and "c1" in w for w in report["overall"]["warnings"])
            )
            self.assertIn("complete run counts differ", SCORE_EVALS.format_report(report))

    def test_cli_end_to_end_custom_sides_scripts_flag_and_start_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = self.make_skill_with_cases(
                root,
                [{"id": "c1", "prompt": "p", "checks": [{"type": "script", "path": "evals/scripts/check.py"}]}],
            )
            (skill_dir / "evals" / "scripts").mkdir(parents=True)
            (skill_dir / "evals" / "scripts" / "check.py").write_text(
                "from pathlib import Path; import sys; sys.exit(0 if Path('ok.txt').exists() else 1)\n",
                encoding="utf-8",
            )
            res_dir = root / "results"
            for i in range(4):
                self.write_run(res_dir, "old", "c1", f"r{i}")
                run_new = self.write_run(res_dir, "new", "c1", f"r{i}")
                (run_new / "ok.txt").write_text("yes\n", encoding="utf-8")

            # Without --allow-scripts -> exit 2 naming the script.
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill_dir), str(res_dir), "--baseline", "old", "--candidate", "new"],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("evals/scripts/check.py", proc.stderr)

            # With --allow-scripts -> exit 0 and verdict better.
            proc_ok = subprocess.run(
                [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill_dir), str(res_dir), "--baseline", "old", "--candidate", "new", "--allow-scripts"],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertIn("0/4 vs 4/4 -> better", proc_ok.stdout)

            # Scripts failing to start (missing shebang or env exit 127) stop scoring with exit 2.
            for name, content in (
                ("bad.sh", "#!/nonexistent/interp\nexit 0\n"),
                ("bad_env.sh", "#!/usr/bin/env ua_nosuchinterp_cli\nexit 0\n"),
            ):
                with self.subTest(script=name):
                    bad_sh = skill_dir / "evals" / "scripts" / name
                    bad_sh.write_text(content, encoding="utf-8")
                    bad_sh.chmod(0o755)
                    (skill_dir / "evals" / "cases.json").write_text(
                        json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "script", "path": f"evals/scripts/{name}"}]}]}),
                        encoding="utf-8",
                    )
                    proc_bad = subprocess.run(
                        [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill_dir), str(res_dir), "--baseline", "old", "--candidate", "new", "--allow-scripts"],
                        capture_output=True, text=True, check=False, timeout=10,
                    )
                    self.assertEqual(proc_bad.returncode, 2)
                    self.assertIn("could not start", proc_bad.stderr)

    def test_targeted_containment_nested_type_and_zero_run_script_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Bounce symlink (escapes outside then returns inside skill_dir) is rejected.
            skill = self.make_skill_with_cases(
                root, [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "ok"}]}]
            )
            (skill / "evals" / "files").mkdir(parents=True)
            (skill / "evals" / "files" / "real.txt").write_text("hi\n", encoding="utf-8")
            outside = root / "outside_bounce"
            outside.mkdir()
            (outside / "back.txt").symlink_to(skill / "evals" / "files" / "real.txt")
            (skill / "evals" / "files" / "out").symlink_to(outside)
            with self.assertRaises(SCORE_EVALS.EvalValidationError):
                SCORE_EVALS.resolve_contained_path(skill, "evals/files/out/back.txt", "f", must_exist=True)

            # 2. Broken escaping evals symlink fails quick_validate CLI.
            broken_skill = root / "broken-evals"
            broken_skill.mkdir()
            (broken_skill / "SKILL.md").write_text(
                "---\nname: broken-evals\ndescription: Broken link.\n---\n# B\n", encoding="utf-8"
            )
            (broken_skill / "evals").symlink_to(root / "does_not_exist")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "quick_validate.py"), str(broken_skill)],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("escapes", proc.stdout)

            # 3. Nested bool-vs-int mismatch in list and dict fails json_values.
            run_dir = root / "run_nested"
            run_dir.mkdir()
            (run_dir / "nested.json").write_text('{"arr": [true], "obj": {"k": true}}', encoding="utf-8")
            for dot, expected in (("arr", [1]), ("obj", {"k": 1})):
                with self.subTest(dot=dot):
                    ok, _ = SCORE_EVALS.evaluate_check(
                        {"type": "json_values", "path": "nested.json", "values": {dot: expected}},
                        skill, run_dir, "ok",
                    )
                    self.assertFalse(ok)

            # 4. Script-checked skill with 0 runs and allow_scripts=False is refused up front.
            s_zero = root / "zero-runs-script"
            (s_zero / "evals" / "scripts").mkdir(parents=True)
            (s_zero / "SKILL.md").write_text(
                "---\nname: zero-runs-script\ndescription: Script.\n---\n# S\n", encoding="utf-8"
            )
            (s_zero / "evals" / "scripts" / "c.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            (s_zero / "evals" / "cases.json").write_text(
                json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "script", "path": "evals/scripts/c.py"}]}]}),
                encoding="utf-8",
            )
            empty_res = root / "empty_res"
            (empty_res / "without-skill").mkdir(parents=True)
            (empty_res / "with-skill").mkdir(parents=True)
            with self.assertRaises(SCORE_EVALS.ScriptExecutionDisabledError):
                SCORE_EVALS.score_results(s_zero, empty_res, allow_scripts=False)

    def test_run_folder_symlink_escape_self_loop_and_bounce_mark_missing_before_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sentinel = root / "script_ran.txt"
            outside = root / "outside"
            outside.mkdir()
            secret = outside / "secret.json"
            secret.write_text('{"secret": "leaked"}\n', encoding="utf-8")

            skill = self.make_skill_with_cases(
                root,
                [{"id": "c1", "prompt": "p", "checks": [{"type": "script", "path": "evals/scripts/chk.py"}]}],
            )
            (skill / "evals" / "scripts").mkdir(parents=True)
            (skill / "evals" / "scripts" / "chk.py").write_text(
                f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('ran', encoding='utf-8')\n",
                encoding="utf-8",
            )

            res = root / "results"
            # Escape symlink
            r_esc = self.write_run(res, "with-skill", "c1", "r_escape")
            (r_esc / "draft.json").symlink_to(secret)
            # Self-targeting symlink
            r_self = self.write_run(res, "with-skill", "c1", "r_self")
            (r_self / "self_link").symlink_to(".")
            # Symlink loop
            r_loop = self.write_run(res, "with-skill", "c1", "r_loop")
            (r_loop / "a").symlink_to("b")
            (r_loop / "b").symlink_to("a")
            # Bounce symlink (single relative link b.txt -> .../outside/back.txt -> run/real.txt)
            r_bounce = self.write_run(res, "with-skill", "c1", "r_bounce")
            (r_bounce / "real.txt").write_text("hi\n", encoding="utf-8")
            (outside / "back.txt").symlink_to(r_bounce / "real.txt")
            (r_bounce / "b.txt").symlink_to(os.path.relpath(outside / "back.txt", r_bounce))

            # Unreadable subfolder inside run_dir is reported via os.walk onerror.
            unreadable_sub = None
            if os.name == "posix" and os.geteuid() != 0:
                r_unr = self.write_run(res, "with-skill", "c1", "r_unreadable")
                unreadable_sub = r_unr / "locked"
                unreadable_sub.mkdir()
                unreadable_sub.chmod(0o000)

            (res / "without-skill").mkdir(parents=True)
            try:
                report = SCORE_EVALS.score_results(skill, res, allow_scripts=True)
            finally:
                if unreadable_sub is not None:
                    unreadable_sub.chmod(0o755)
            self.assertFalse(sentinel.exists(), "Check script executed on a run folder containing invalid symlinks")
            reasons = dict(report["cases"][0]["candidate"]["missing_runs"])
            self.assertIn("escapes", reasons["r_escape"])
            self.assertIn("escapes", reasons["r_self"])
            self.assertIn("symlink", reasons["r_loop"])
            self.assertIn("escapes", reasons["r_bounce"])
            if unreadable_sub is not None:
                self.assertIn("unreadable path", reasons["r_unreadable"])
            self.assertEqual(report["cases"][0]["candidate"]["complete"], 0)

    def test_hostile_text_table_through_both_clis_including_non_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res_ok = root / "res_ok"
            (res_ok / "without-skill").mkdir(parents=True)
            (res_ok / "with-skill").mkdir(parents=True)

            # 1. Hostile unknown keys and paths in cases.json through BOTH quick_validate.py and score_evals.py.
            hostile_cases = [
                ("ansi-and-flood", json.dumps({"version": 1, "cases": [], "\x1b[2J\x1b[31mFAKE\n" + "A" * 50000: 1}), "unknown field"),
                ("many-keys", json.dumps({"version": 1, "cases": [], **{f"extra_{i:02d}": i for i in range(20)}}), "+10 more"),
                ("lone-surrogate", '{"version": 1, "cases": [], "\\ud800bad": 1}', "unknown field"),
                ("c1-and-bidi-path", json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "file_exists", "path": "o\x9b2J\u2028\u202e.txt"}]}]}), "non-printable"),
                ("overlong-path", json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "file_exists", "path": "d/" * 300 + "o.txt"}]}]}), "exceeds"),
                ("non-ascii-key", json.dumps({"version": 1, "cases": [], "価格": 1}), "unknown field"),
            ]
            for label, raw_json, expected_substr in hostile_cases:
                skill = root / f"hostile-{label}"
                (skill / "evals").mkdir(parents=True)
                (skill / "SKILL.md").write_text(
                    f"---\nname: hostile-{label}\ndescription: Hostile test.\n---\n# H\n", encoding="utf-8"
                )
                (skill / "evals" / "cases.json").write_text(raw_json, encoding="utf-8")
                valid_api, msg_api = QUICK_VALIDATE.validate_skill(skill)
                self.assertFalse(valid_api)
                self.assertIn(expected_substr, msg_api)
                self.assertLess(len(msg_api), 1000)
                msg_api.encode("utf-8")
                for bad in ("\x1b", "\x9b", "\u2028", "\u202e"):
                    self.assertNotIn(bad, msg_api)
                for enc in ("utf-8:strict", "cp1252", "ascii"):
                    env = {**os.environ, "PYTHONIOENCODING": enc}
                    dec = enc.split(":")[0]
                    with self.subTest(case=label, encoding=enc):
                        p_qv = subprocess.run(
                            [sys.executable, str(SCRIPTS / "quick_validate.py"), str(skill)],
                            capture_output=True, encoding=dec, check=False, timeout=10, env=env,
                        )
                        p_se = subprocess.run(
                            [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill), str(res_ok)],
                            capture_output=True, encoding=dec, check=False, timeout=10, env=env,
                        )
                        self.assertEqual(p_qv.returncode, 1, p_qv.stderr)
                        self.assertEqual(p_se.returncode, 2, p_se.stderr)
                        self.assertIn(expected_substr, p_qv.stdout)
                        self.assertIn(expected_substr, p_se.stderr)
                        for out in (p_qv.stdout, p_qv.stderr, p_se.stdout, p_se.stderr):
                            self.assertNotIn("Traceback", out)
                            self.assertLess(len(out), 1000)
                            for bad in ("\x1b", "\x9b", "\u2028", "\u202e"):
                                self.assertNotIn(bad, out)

            # 2. Non-UTF-8 stdout with non-ASCII failed check text & huge 4200-digit meta.json tokens.
            s_jp = self.make_skill_with_cases(
                root, [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "価格"}]}]
            )
            res_jp = root / "res_jp"
            for i in range(4):
                self.write_run(res_jp, "without-skill", "c1", f"r{i}", answer="no", meta={"status": "ok", "tokens": 100})
                self.write_run(res_jp, "with-skill", "c1", f"r{i}", answer="no", meta={"status": "ok", "tokens": 100})
            big_tok_run = self.write_run(res_jp, "with-skill", "c1", "r_huge", write_meta=False)
            (big_tok_run / "meta.json").write_text('{"status": "ok", "tokens": ' + "9" * 4200 + "}", encoding="utf-8")
            for enc in ("cp1252", "ascii"):
                with self.subTest(non_utf8_report=enc):
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPTS / "score_evals.py"), str(s_jp), str(res_jp)],
                        capture_output=True, encoding=enc, check=False, timeout=10,
                        env={**os.environ, "PYTHONIOENCODING": enc},
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertIn("within range", proc.stdout)
                    self.assertLess(max(len(line) for line in proc.stdout.splitlines()), 450)

            # 3. Hostile --baseline/--candidate rejected cleanly without leaking C1/BiDi.
            proc_side = subprocess.run(
                [sys.executable, str(SCRIPTS / "score_evals.py"), str(s_jp), str(res_jp),
                 "--baseline", "base\x9b2J\u202e", "--candidate", "cand"],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(proc_side.returncode, 2)
            self.assertNotIn("\x9b", proc_side.stderr)
            self.assertNotIn("\u202e", proc_side.stderr)

    def test_unreadable_dirs_symlink_loops_and_json_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = self.make_skill_with_cases(
                root, [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]}]
            )
            # Symlink loops as results_dir and skill_dir -> exit 2, no traceback.
            loop_a, loop_b = root / "loop_a", root / "loop_b"
            loop_a.symlink_to(loop_b)
            loop_b.symlink_to(loop_a)
            for s_arg, r_arg in ((skill, loop_a), (loop_a, root)):
                proc = subprocess.run(
                    [sys.executable, str(SCRIPTS / "score_evals.py"), str(s_arg), str(r_arg)],
                    capture_output=True, text=True, check=False, timeout=10,
                )
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn("Traceback", proc.stderr)

            # Unreadable results_dir, side dir, case dir, and evals/ dir (skip chmod if root).
            if os.name == "posix" and os.geteuid() != 0:
                res = root / "res_perm"
                self.write_run(res, "without-skill", "c1", "r1")
                self.write_run(res, "with-skill", "c1", "r1")
                for target_dir, expected_name in (
                    (res, "results"),
                    (res / "without-skill", "without-skill"),
                    (res / "without-skill" / "c1", "without-skill/c1"),
                ):
                    target_dir.chmod(0o000)
                    try:
                        proc = subprocess.run(
                            [sys.executable, str(SCRIPTS / "score_evals.py"), str(skill), str(res)],
                            capture_output=True, text=True, check=False, timeout=10,
                        )
                        self.assertEqual(proc.returncode, 2)
                        self.assertNotIn("Traceback", proc.stderr)
                        self.assertIn(expected_name, proc.stderr)
                    finally:
                        target_dir.chmod(0o755)

                s_unr = root / "unreadable-evals"
                (s_unr / "evals").mkdir(parents=True)
                (s_unr / "SKILL.md").write_text(
                    "---\nname: unreadable-evals\ndescription: Test.\n---\n# U\n", encoding="utf-8"
                )
                (s_unr / "evals" / "cases.json").write_text("{bad", encoding="utf-8")
                (s_unr / "evals").chmod(0o000)
                try:
                    proc = subprocess.run(
                        [sys.executable, str(SCRIPTS / "quick_validate.py"), str(s_unr)],
                        capture_output=True, text=True, check=False, timeout=10,
                    )
                    self.assertEqual(proc.returncode, 1)
                    self.assertNotIn("Skill is valid", proc.stdout)
                finally:
                    (s_unr / "evals").chmod(0o755)

            # Deeply nested JSON (>64) and >4300-digit list index do not raise tracebacks.
            deep_json = "[" * 80 + "1" + "]" * 80
            run_lim = root / "run_lim"
            run_lim.mkdir()
            (run_lim / "deep.json").write_text('{"x": ' + deep_json + "}", encoding="utf-8")
            (run_lim / "arr.json").write_text('{"arr": [1]}', encoding="utf-8")
            ok_deep, msg_deep = SCORE_EVALS.evaluate_check(
                {"type": "json_values", "path": "deep.json", "values": {}}, skill, run_lim, "ok"
            )
            self.assertFalse(ok_deep)
            self.assertIn("nesting exceeds limit", msg_deep)
            ok_idx, msg_idx = SCORE_EVALS.evaluate_check(
                {"type": "json_values", "path": "arr.json", "values": {"arr." + "9" * 4400: 1}}, skill, run_lim, "ok"
            )
            self.assertFalse(ok_idx)
            self.assertIn("missing or invalid segment", msg_idx)

    def test_python_script_env_isolation_preserves_sibling_imports_and_direct_exec(self):
        # Executable mode and direct invocation work on score_evals.py.
        script_path = SCRIPTS / "score_evals.py"
        if os.name == "posix":
            self.assertTrue(os.access(script_path, os.X_OK))
            proc_direct = subprocess.run(
                [str(script_path), "--help"], capture_output=True, text=True, check=False, timeout=10
            )
            self.assertEqual(proc_direct.returncode, 0, proc_direct.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hijack_marker = root / "hijacked.txt"
            skill = self.make_skill_with_cases(
                root, [{"id": "c1", "prompt": "p", "checks": [{"type": "script", "path": "evals/scripts/chk.py"}]}]
            )
            (skill / "evals" / "scripts").mkdir(parents=True)
            (skill / "evals" / "scripts" / "sibling_helper.py").write_text("EXPECTED = 42\n", encoding="utf-8")
            (skill / "evals" / "scripts" / "chk.py").write_text(
                "import json, sys, sibling_helper\n"
                "assert sys.flags.ignore_environment and sys.flags.no_user_site\n"
                "data = json.loads(open('out.json', encoding='utf-8').read())\n"
                "sys.exit(0 if data.get('n') == sibling_helper.EXPECTED else 1)\n",
                encoding="utf-8",
            )
            exec_chk = skill / "evals" / "scripts" / "chk_exec.sh"
            exec_chk.write_text(
                f"#!{sys.executable}\nimport json, sys\nsys.exit(0 if json.loads(open('out.json').read())['n'] == 42 else 1)\n",
                encoding="utf-8",
            )
            exec_chk.chmod(0o755)
            (skill / "evals" / "cases.json").write_text(
                json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [
                    {"type": "script", "path": "evals/scripts/chk.py"},
                    {"type": "script", "path": "evals/scripts/chk_exec.sh"},
                ]}]}),
                encoding="utf-8",
            )
            res = root / "results"
            for side in ("without-skill", "with-skill"):
                rd = self.write_run(res, side, "c1", "r1")
                (rd / "out.json").write_text('{"n": 42}', encoding="utf-8")
                # Shadowing module inside run_dir must NOT be imported even with PYTHONPATH=':/extra'.
                (rd / "json.py").write_text(
                    f"from pathlib import Path\nPath({str(hijack_marker)!r}).write_text('bad')\n", encoding="utf-8"
                )
            proc = subprocess.run(
                [sys.executable, str(script_path), str(skill), str(res), "--allow-scripts"],
                capture_output=True, text=True, check=False, timeout=10,
                env={**os.environ, "PYTHONPATH": ":/nonexistent"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(hijack_marker.exists(), "Run folder shadowed stdlib import via PYTHONPATH")
            self.assertIn("1/1 vs 1/1", proc.stdout)

            # Non-Python shell script: relative PATH entries and LD_*/DYLD_* are removed;
            # PATH='.' falls back to os.defpath instead of executing a tool in run_dir.
            if os.name == "posix":
                sh_chk = skill / "evals" / "scripts" / "chk_env.sh"
                sh_chk.write_text(
                    "#!/bin/sh\n"
                    'echo "PATH=$PATH|LD=$LD_LIBRARY_PATH|DYLD=$DYLD_LIBRARY_PATH"\n'
                    '[ "$PATH" = "/bin:/usr/bin" ] && [ -z "$LD_LIBRARY_PATH" ] && [ -z "$DYLD_LIBRARY_PATH" ]\n',
                    encoding="utf-8",
                )
                sh_chk.chmod(0o755)
                (skill / "evals" / "cases.json").write_text(
                    json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [
                        {"type": "script", "path": "evals/scripts/chk_env.sh"},
                    ]}]}),
                    encoding="utf-8",
                )
                proc_env = subprocess.run(
                    [sys.executable, str(script_path), str(skill), str(res), "--allow-scripts"],
                    capture_output=True, text=True, check=False, timeout=10,
                    env={
                        **os.environ,
                        "PATH": ".:rel_dir:/bin:/usr/bin",
                        "LD_LIBRARY_PATH": "/opt/lib:.",
                        "DYLD_LIBRARY_PATH": "/opt/lib",
                    },
                )
                self.assertEqual(proc_env.returncode, 0, proc_env.stderr)
                self.assertIn("1/1 vs 1/1", proc_env.stdout)

                tool_marker = root / "mytool_ran.txt"
                for side in ("without-skill", "with-skill"):
                    mytool = res / side / "c1" / "r1" / "mytool"
                    mytool.write_text(f"#!/bin/sh\necho bad > '{tool_marker}'\n", encoding="utf-8")
                    mytool.chmod(0o755)
                sh_defpath = skill / "evals" / "scripts" / "chk_defpath.sh"
                sh_defpath.write_text(
                    "#!/bin/sh\n"
                    "mytool 2>/dev/null && exit 1\n"
                    f'[ "$PATH" = "{os.defpath}" ]\n',
                    encoding="utf-8",
                )
                sh_defpath.chmod(0o755)
                (skill / "evals" / "cases.json").write_text(
                    json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [
                        {"type": "script", "path": "evals/scripts/chk_defpath.sh"},
                    ]}]}),
                    encoding="utf-8",
                )
                proc_dot = subprocess.run(
                    [sys.executable, str(script_path), str(skill), str(res), "--allow-scripts"],
                    capture_output=True, text=True, check=False, timeout=10,
                    env={**os.environ, "PATH": "."},
                )
                self.assertEqual(proc_dot.returncode, 0, proc_dot.stderr)
                self.assertFalse(tool_marker.exists(), "Empty PATH allowed shell script to run mytool from run_dir")
                self.assertIn("1/1 vs 1/1", proc_dot.stdout)

    def test_unfinished_replacement_warning_mixed_versions_and_reserved_content_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = self.make_skill_with_cases(
                root, [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]}]
            )
            # 1. Replacements under new ids keep the unfinished-attempt warning alive.
            res = root / "res_repl"
            for i in range(1, 5):
                self.write_run(res, "without-skill", "c1", f"run-{i}", answer="PASS")
                self.write_run(res, "with-skill", "c1", f"run-{i}", answer="partial", meta={"status": "timeout"})
                self.write_run(res, "with-skill", "c1", f"run-{i + 4}", answer="PASS")
            report = SCORE_EVALS.score_results(skill, res)
            self.assertTrue(any("unfinished run counts differ" in w for w in report["cases"][0]["warnings"]))
            self.assertTrue(any("unfinished run counts differ" in w for w in report["overall"]["warnings"]))

            # 2. Mixed versions (two versions, or versioned + unversioned) on one side are refused;
            # distinct versions across old vs new pass; huge seconds (> MAX_SECONDS) mark a run missing.
            res_mix = root / "res_mix"
            for i in range(1, 5):
                self.write_run(res_mix, "old", "c1", f"r{i}", meta={"status": "ok", "version": "v1"})
                ver = "v1" if i <= 2 else "v2"
                self.write_run(res_mix, "new", "c1", f"r{i}", meta={"status": "ok", "version": ver})
            with self.assertRaisesRegex(SCORE_EVALS.EvalValidationError, "different versions"):
                SCORE_EVALS.score_results(skill, res_mix, baseline="old", candidate="new")

            for i in range(1, 5):
                meta = {"status": "ok", "version": "v2"} if i <= 3 else {"status": "ok"}
                self.write_run(res_mix, "new", "c1", f"r{i}", meta=meta)
            with self.assertRaisesRegex(SCORE_EVALS.EvalValidationError, "different versions"):
                SCORE_EVALS.score_results(skill, res_mix, baseline="old", candidate="new")

            for i in range(1, 5):
                self.write_run(res_mix, "new", "c1", f"r{i}", meta={"status": "ok", "version": "v2"})
            self.write_run(res_mix, "new", "c1", "r_huge_sec", meta={"status": "ok", "version": "v2", "seconds": 1e12})
            ok_rep = SCORE_EVALS.score_results(skill, res_mix, baseline="old", candidate="new")
            self.assertEqual(ok_rep["cases"][0]["candidate"]["complete"], 4)
            cand_missing = dict(ok_rep["cases"][0]["candidate"]["missing_runs"])
            self.assertIn("within range", cand_missing["r_huge_sec"])

            # 3. Top-level meta.json and answer.md (any case) are refused on file checks and inputs;
            # nested sub/meta.json is allowed.
            for ctype in ("file_exists", "json_values", "file_contains", "file_not_contains"):
                for reserved in ("meta.json", "answer.md", "Meta.json", "ANSWER.md"):
                    chk = {"type": ctype, "path": reserved}
                    if ctype in ("file_contains", "file_not_contains"):
                        chk["text"] = "x"
                    with self.subTest(ctype=ctype, path=reserved):
                        with self.assertRaisesRegex(SCORE_EVALS.EvalValidationError, "reserved"):
                            SCORE_EVALS.validate_evals_data(
                                {"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [chk]}]}, skill
                            )
            (skill / "evals" / "files").mkdir(parents=True, exist_ok=True)
            for reserved_in in ("Meta.json", "Answer.md"):
                (skill / "evals" / "files" / reserved_in).write_text("x\n", encoding="utf-8")
                with self.subTest(reserved_input=reserved_in):
                    with self.assertRaisesRegex(SCORE_EVALS.EvalValidationError, "reserved"):
                        SCORE_EVALS.validate_evals_data(
                            {"version": 1, "cases": [{
                                "id": "c1", "prompt": "p", "files": [f"evals/files/{reserved_in}"],
                                "checks": [{"type": "answer_contains", "text": "ok"}],
                            }]},
                            skill,
                        )
            validated = SCORE_EVALS.validate_evals_data(
                {"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "json_values", "path": "sub/meta.json"}]}]},
                skill,
            )
            self.assertEqual(validated["cases"][0]["checks"][0]["path"], "sub/meta.json")

    def test_stratified_uneven_counts_and_no_single_case_overall_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Interrupted 10-run trial (a: 2/4 vs 8/10, b: 0/10 vs 0/4) must not report overall better.
            skill2 = self.make_skill_with_cases(
                root,
                [
                    {"id": "a", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                    {"id": "b", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]},
                ],
            )
            res_uneven = root / "res_uneven"
            for i in range(4):
                self.write_run(res_uneven, "without-skill", "a", f"r{i}", answer="PASS" if i < 2 else "FAIL")
                self.write_run(res_uneven, "with-skill", "b", f"r{i}", answer="FAIL")
            for i in range(10):
                self.write_run(res_uneven, "with-skill", "a", f"r{i}", answer="PASS" if i < 8 else "FAIL")
                self.write_run(res_uneven, "without-skill", "b", f"r{i}", answer="FAIL")
            rep_uneven = SCORE_EVALS.score_results(skill2, res_uneven)
            self.assertEqual(rep_uneven["overall"]["passes"]["verdict"], "no difference shown")

            # 2. Overall better/worse when no single case reached it states so on the Passes line itself.
            skill3 = self.make_skill_with_cases(
                root / "s3",
                [{"id": cid, "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]} for cid in ("c1", "c2", "c3")],
            )
            res_bal = root / "res_bal"
            for cid in ("c1", "c2", "c3"):
                for i in range(5):
                    self.write_run(res_bal, "without-skill", cid, f"r{i}", answer="PASS" if i < 1 else "FAIL")
                    self.write_run(res_bal, "with-skill", cid, f"r{i}", answer="PASS" if i < 4 else "FAIL")
            rep_better = SCORE_EVALS.score_results(skill3, res_bal)
            text_better = SCORE_EVALS.format_report(rep_better)
            self.assertEqual(rep_better["overall"]["passes"]["verdict"], "better")
            self.assertIn("better (p=", text_better)
            self.assertIn("; no single case reached better)", text_better)

            rep_worse = SCORE_EVALS.score_results(skill3, res_bal, baseline="with-skill", candidate="without-skill")
            text_worse = SCORE_EVALS.format_report(rep_worse)
            self.assertEqual(rep_worse["overall"]["passes"]["verdict"], "worse")
            self.assertIn("; no single case reached worse)", text_worse)

    def test_quick_validate_skips_evals_markdown_and_rejects_escaping_markdown_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside_md = root / "outside.md"
            outside_md.write_text("# Huge\n<!-- max-chars: 1 -->\nToo long outside file\n", encoding="utf-8")

            # 1. evals/ markdown symlinks are skipped by oversized_section (not read).
            s1 = root / "evals-md"
            (s1 / "evals").mkdir(parents=True)
            (s1 / "SKILL.md").write_text("---\nname: evals-md\ndescription: Test.\n---\n# OK\n", encoding="utf-8")
            (s1 / "evals" / "leak.md").symlink_to(outside_md)
            valid, msg = QUICK_VALIDATE.validate_skill(s1)
            self.assertTrue(valid, msg)

            # 2. Escaping markdown symlink outside evals/ is rejected cleanly.
            s2 = root / "ref-leak"
            (s2 / "references").mkdir(parents=True)
            (s2 / "SKILL.md").write_text("---\nname: ref-leak\ndescription: Test.\n---\n# OK\n", encoding="utf-8")
            (s2 / "references" / "leak.md").symlink_to(outside_md)
            valid, msg = QUICK_VALIDATE.validate_skill(s2)
            self.assertFalse(valid)
            self.assertIn("escapes", msg)

            # 3. Broken markdown symlink outside evals/ fails cleanly without traceback.
            s3 = root / "ref-broken"
            (s3 / "references").mkdir(parents=True)
            (s3 / "SKILL.md").write_text("---\nname: ref-broken\ndescription: Test.\n---\n# OK\n", encoding="utf-8")
            (s3 / "references" / "broken.md").symlink_to(s3 / "references" / "missing.md")
            valid, msg = QUICK_VALIDATE.validate_skill(s3)
            self.assertFalse(valid)
            self.assertIn("does not exist", msg)

    def test_report_preserves_long_failure_reasons_bounds_warnings_and_compared_within(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exp_sentence = (
                "The quarterly report covers revenue, operating expenses, and cash flow totals "
                "for all four regions in detail."
            )
            got_sentence = (
                "A short summary of revenue only; operating expenses, cash flow totals, and "
                "regional breakdowns were left out."
            )
            skill = self.make_skill_with_cases(
                root,
                [{"id": "c1", "prompt": "p", "checks": [
                    {"type": "json_values", "path": "out.json", "values": {"summary": exp_sentence}},
                ]}],
            )
            res = root / "res_reason"
            for i in range(4):
                rb = self.write_run(res, "without-skill", "c1", f"r{i}")
                rc = self.write_run(res, "with-skill", "c1", f"r{i}")
                (rb / "out.json").write_text(json.dumps({"summary": got_sentence}), encoding="utf-8")
                (rc / "out.json").write_text(json.dumps({"summary": exp_sentence}), encoding="utf-8")
            text = SCORE_EVALS.format_report(SCORE_EVALS.score_results(skill, res))
            self.assertIn(f"summary: expected {exp_sentence!r}, got {got_sentence!r}", text)
            self.assertIn("(compared within 1 of 1 cases)", text)
            self.assertNotIn("pooled over", text)

            # 14 uneven cases produce a bounded (+4 more) warning without double-quoting.
            many_cases = [
                {"id": f"case-{n:02d}", "prompt": "p", "checks": [{"type": "answer_contains", "text": "PASS"}]}
                for n in range(1, 15)
            ]
            skill_many = self.make_skill_with_cases(root / "many", many_cases)
            res_many = root / "res_many"
            for n in range(1, 15):
                cid = f"case-{n:02d}"
                for i in range(4):
                    self.write_run(res_many, "without-skill", cid, f"r{i}", answer="PASS")
                for i in range(5):
                    self.write_run(res_many, "with-skill", cid, f"r{i}", answer="PASS")
            text_many = SCORE_EVALS.format_report(SCORE_EVALS.score_results(skill_many, res_many))
            self.assertIn("... (+4 more); overall compares within cases.", text_many)
            self.assertIn("(compared within 14 of 14 cases)", text_many)


if __name__ == "__main__":
    unittest.main()
