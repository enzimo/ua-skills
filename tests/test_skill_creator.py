import importlib.util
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


if __name__ == "__main__":
    unittest.main()
