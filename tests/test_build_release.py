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

    def test_build_release_validates_cases_allows_foreign_evals_and_excludes_evals(self):
        import json
        import shutil
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            out = Path(tmp) / "dist"
            repo.mkdir()
            (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
            sc_scripts = repo / "skills" / "skill-creator" / "scripts"
            sc_scripts.mkdir(parents=True)
            (repo / "skills" / "skill-creator" / "SKILL.md").write_text(
                "---\nname: skill-creator\ndescription: Creator.\n---\n# SC\n", encoding="utf-8"
            )
            for fn in ("quick_validate.py", "score_evals.py"):
                shutil.copy2(ROOT / "skills" / "skill-creator" / "scripts" / fn, sc_scripts / fn)

            # Valid evals/cases.json skill
            valid_skill = repo / "skills" / "valid-eval"
            (valid_skill / "evals").mkdir(parents=True)
            (valid_skill / "SKILL.md").write_text(
                "---\nname: valid-eval\ndescription: Valid evals.\n---\n# V\n", encoding="utf-8"
            )
            (valid_skill / "evals" / "cases.json").write_text(
                json.dumps({"version": 1, "cases": [{"id": "c1", "prompt": "p", "checks": [{"type": "answer_contains", "text": "ok"}]}]}),
                encoding="utf-8",
            )

            # Foreign evals/evals.json skill (ignored by validator, still excluded from archive)
            foreign_skill = repo / "skills" / "foreign-eval"
            (foreign_skill / "evals").mkdir(parents=True)
            (foreign_skill / "SKILL.md").write_text(
                "---\nname: foreign-eval\ndescription: Foreign evals.\n---\n# F\n", encoding="utf-8"
            )
            (foreign_skill / "evals" / "evals.json").write_text('{"other_tool": true}\n', encoding="utf-8")

            artifacts = BUILD_RELEASE.build_release(repo, out)
            by_name = {a.name: a for a in artifacts}
            for sname in ("valid-eval", "foreign-eval"):
                with zipfile.ZipFile(by_name[f"{sname}-0.1.0.zip"]) as zf:
                    self.assertEqual(zf.namelist(), [f"{sname}/SKILL.md"])

            # Invalid evals/cases.json stops build_release before writing its archive.
            bad_skill = repo / "skills" / "bad-eval"
            (bad_skill / "evals").mkdir(parents=True)
            (bad_skill / "SKILL.md").write_text(
                "---\nname: bad-eval\ndescription: Bad evals.\n---\n# B\n", encoding="utf-8"
            )
            (bad_skill / "evals" / "cases.json").write_text('{"version": 1}\n', encoding="utf-8")
            out_bad = Path(tmp) / "dist_bad"
            with self.assertRaises(subprocess.CalledProcessError):
                BUILD_RELEASE.build_release(repo, out_bad)
            self.assertFalse((out_bad / "bad-eval-0.1.0.zip").exists())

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
