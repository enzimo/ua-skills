import importlib.util
import json
import os
import subprocess
import sys
import tempfile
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


if __name__ == "__main__":
    unittest.main()
