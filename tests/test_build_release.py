import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "build_release", ROOT / "scripts" / "build_release.py"
)
assert SPEC and SPEC.loader
BUILD_RELEASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILD_RELEASE)


class ReleaseBuildTests(unittest.TestCase):
    def test_repository_version_is_semver(self):
        version = BUILD_RELEASE.read_version(ROOT)
        self.assertIsNotNone(BUILD_RELEASE.SEMVER.fullmatch(version))

    def test_release_tag_must_match_version(self):
        BUILD_RELEASE.verify_tag("0.1.0", "v0.1.0")
        with self.assertRaisesRegex(ValueError, "does not match"):
            BUILD_RELEASE.verify_tag("0.1.0", "v0.2.0")

    def test_skill_archives_are_reproducible(self):
        skill = ROOT / "skills" / "brave-search"
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_archive = Path(first) / "skill.zip"
            second_archive = Path(second) / "skill.zip"
            BUILD_RELEASE.archive_skill(skill, first_archive)
            BUILD_RELEASE.archive_skill(skill, second_archive)

            self.assertEqual(first_archive.read_bytes(), second_archive.read_bytes())
            with zipfile.ZipFile(first_archive) as archive:
                self.assertIn("brave-search/SKILL.md", archive.namelist())

    def test_skill_archives_exclude_python_cache_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "sample-skill"
            (skill / "scripts" / "__pycache__").mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: sample-skill\ndescription: Sample skill.\n---\n",
                encoding="utf-8",
            )
            (skill / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")
            (skill / "scripts" / "__pycache__" / "helper.cpython-312.pyc").write_bytes(
                b"bytecode"
            )
            (skill / "scripts" / "stale.pyo").write_bytes(b"bytecode")

            archive_path = root / "sample-skill.zip"
            BUILD_RELEASE.archive_skill(skill, archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(
                    archive.namelist(),
                    ["sample-skill/SKILL.md", "sample-skill/scripts/helper.py"],
                )

    def test_skill_archives_exclude_evals_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "sample-skill"
            (skill / "evals" / "files").mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: sample-skill\ndescription: Sample skill.\n---\n",
                encoding="utf-8",
            )
            (skill / "evals" / "cases.json").write_text('{"version": 1}\n', encoding="utf-8")
            (skill / "evals" / "files" / "sample.txt").write_text("hi\n", encoding="utf-8")

            archive_path = root / "sample-skill.zip"
            BUILD_RELEASE.archive_skill(skill, archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(archive.namelist(), ["sample-skill/SKILL.md"])

    def test_script_skills_exclude_bytecode_after_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("skill-creator", "coder-critic-team"):
                archive_path = Path(tmp) / f"{name}.zip"
                BUILD_RELEASE.archive_skill(ROOT / "skills" / name, archive_path)
                with zipfile.ZipFile(archive_path) as archive:
                    bad = [
                        entry
                        for entry in archive.namelist()
                        if "__pycache__" in entry or entry.endswith((".pyc", ".pyo"))
                    ]
                    self.assertEqual(bad, [], f"Unexpected bytecode in {name}: {bad}")


if __name__ == "__main__":
    unittest.main()
