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

    def test_archive_skill_rejects_symlinks_and_sets_unix_create_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = root / "secret.txt"
            secret.write_text("top-secret\n", encoding="utf-8")

            skill = root / "sample-skill"
            skill.mkdir()
            (skill / "SKILL.md").write_text(
                "---\nname: sample-skill\ndescription: Sample skill.\n---\n",
                encoding="utf-8",
            )
            (skill / "leak.txt").symlink_to(secret)

            archive_path = root / "sample-skill.zip"
            with self.assertRaisesRegex(ValueError, "symlink"):
                BUILD_RELEASE.archive_skill(skill, archive_path)
            self.assertFalse(archive_path.exists())

            (skill / "leak.txt").unlink()
            (skill / "dir-link").symlink_to(root)
            with self.assertRaisesRegex(ValueError, "symlink"):
                BUILD_RELEASE.archive_skill(skill, archive_path)

            (skill / "dir-link").unlink()
            BUILD_RELEASE.archive_skill(skill, archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                info = archive.getinfo("sample-skill/SKILL.md")
                self.assertEqual(info.create_system, 3)

    def test_build_release_preserves_existing_output_on_validation_failure_and_rejects_output_in_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("1.0.0\n", encoding="utf-8")
            # Copy quick_validate.py so validate_skill can run against temp root
            validator_dst = root / "skills" / "skill-creator" / "scripts" / "quick_validate.py"
            validator_dst.parent.mkdir(parents=True)
            validator_dst.write_text(
                (ROOT / "skills" / "skill-creator" / "scripts" / "quick_validate.py").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            good = root / "skills" / "alpha-skill"
            good.mkdir(parents=True)
            (good / "SKILL.md").write_text(
                "---\nname: alpha-skill\ndescription: Valid alpha skill.\n---\n\n# Alpha\n",
                encoding="utf-8",
            )
            bad = root / "skills" / "beta-skill"
            bad.mkdir(parents=True)
            (bad / "SKILL.md").write_text("not valid frontmatter\n", encoding="utf-8")

            out_dir = root / "dist"
            out_dir.mkdir()
            old_zip = out_dir / "previous-0.9.0.zip"
            old_sums = out_dir / "SHA256SUMS"
            old_zip.write_bytes(b"old-zip")
            old_sums.write_text("old-checksum\n", encoding="utf-8")

            with self.assertRaises(Exception):
                BUILD_RELEASE.build_release(root, out_dir, tag="v1.0.0")

            # Existing artifacts must remain intact when a build fails
            self.assertTrue(old_zip.exists())
            self.assertEqual(old_sums.read_text(encoding="utf-8"), "old-checksum\n")
            self.assertFalse((out_dir / "alpha-skill-1.0.0.zip").exists())

            # Output directory inside skills/ must be rejected
            with self.assertRaisesRegex(ValueError, "skills"):
                BUILD_RELEASE.build_release(root, good / "out", tag="v1.0.0")


if __name__ == "__main__":
    unittest.main()
