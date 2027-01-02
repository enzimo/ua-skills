import importlib.util
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "markitdown"
SCRIPT_PATH = SKILL_DIR / "scripts" / "convert_with_markitdown.py"
VALIDATOR_PATH = ROOT / "skills" / "skill-creator" / "scripts" / "quick_validate.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONVERT = _load_module("convert_with_markitdown", SCRIPT_PATH)
QUICK_VALIDATE = _load_module("quick_validate_markitdown", VALIDATOR_PATH)


class MarkItDownSkillTests(unittest.TestCase):
    def test_skill_passes_quick_validate(self):
        valid, message = QUICK_VALIDATE.validate_skill(SKILL_DIR)
        self.assertTrue(valid, message)

    def test_build_command_prefers_installed_markitdown(self):
        args = CONVERT.parse_args(
            [
                "report.pdf",
                "-o",
                "out/report.md",
                "--use-plugins",
                "--docintel-endpoint",
                "https://docintel.example.com",
            ]
        )
        with mock.patch.object(CONVERT.shutil, "which", side_effect=lambda cmd: "/usr/bin/markitdown" if cmd == "markitdown" else None):
            command = CONVERT.build_command(args)

        self.assertEqual(
            command,
            [
                "/usr/bin/markitdown",
                "--use-plugins",
                "-d",
                "-e",
                "https://docintel.example.com",
                "report.pdf",
                "-o",
                "out/report.md",
            ],
        )

    def test_build_command_falls_back_to_uvx(self):
        args = CONVERT.parse_args(["report.pdf"])
        with mock.patch.object(CONVERT.shutil, "which", side_effect=lambda cmd: "/usr/bin/uvx" if cmd == "uvx" else None):
            command = CONVERT.build_command(args)

        self.assertEqual(
            command,
            ["/usr/bin/uvx", "--from", "markitdown[all]", "markitdown", "report.pdf"],
        )

    def test_build_command_raises_when_no_runner_is_installed(self):
        args = CONVERT.parse_args(["report.pdf"])
        with mock.patch.object(CONVERT.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Neither 'markitdown' nor 'uvx'"):
                CONVERT.build_command(args)

    def test_main_rejects_missing_and_directory_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            missing = tmp_path / "missing.pdf"
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = CONVERT.main([str(missing)])
            self.assertEqual(code, 2)
            self.assertIn("Input does not exist", stderr.getvalue())

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = CONVERT.main([str(tmp_path)])
            self.assertEqual(code, 2)
            self.assertIn("Input is a directory", stderr.getvalue())

    def test_main_does_not_create_output_directory_when_runner_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "doc.html"
            source.write_text("<h1>Hello</h1>", encoding="utf-8")
            output = tmp_path / "nested" / "dir" / "doc.md"

            stderr = io.StringIO()
            with (
                mock.patch.object(CONVERT.shutil, "which", return_value=None),
                redirect_stderr(stderr),
            ):
                code = CONVERT.main([str(source), "-o", str(output)])

            self.assertEqual(code, 127)
            self.assertFalse(output.parent.exists())

    def test_main_allows_url_and_validates_non_empty_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out" / "page.md"

            def fake_run_empty(command, check=False):
                output.write_text("", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)

            stderr = io.StringIO()
            with (
                mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"),
                mock.patch.object(CONVERT.subprocess, "run", side_effect=fake_run_empty),
                redirect_stderr(stderr),
            ):
                code = CONVERT.main(["https://example.com/page", "-o", str(output)])
            self.assertEqual(code, 1)
            self.assertIn("output is empty", stderr.getvalue())

            def fake_run_ok(command, check=False):
                output.write_text("# Example\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)

            with (
                mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"),
                mock.patch.object(CONVERT.subprocess, "run", side_effect=fake_run_ok),
            ):
                code = CONVERT.main(["https://example.com/page", "-o", str(output)])
            self.assertEqual(code, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "# Example\n")

    def test_main_rejects_unsupported_url_schemes_and_invalid_docintel_endpoint(self):
        for bad_url in (
            "file:///etc/passwd",
            "gopher://127.0.0.1:6379/_INFO",
            "ftp://example.com/file.pdf",
            "https://",
            "https://example.com/a b",
        ):
            with self.subTest(source=bad_url):
                stderr = io.StringIO()
                with (
                    mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"),
                    mock.patch.object(CONVERT.subprocess, "run") as run_mock,
                    redirect_stderr(stderr),
                ):
                    code = CONVERT.main([bad_url])
                self.assertEqual(code, 2)
                self.assertIn("Unsupported URL", stderr.getvalue())
                run_mock.assert_not_called()

        for bad_ep in ("--help", "file:///etc/passwd", "https://"):
            with self.subTest(endpoint=bad_ep):
                stderr = io.StringIO()
                with (
                    mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"),
                    mock.patch.object(CONVERT.subprocess, "run") as run_mock,
                    redirect_stderr(stderr),
                ):
                    code = CONVERT.main(["https://example.com/doc", f"--docintel-endpoint={bad_ep}"])
                self.assertEqual(code, 2)
                self.assertIn("docintel-endpoint", stderr.getvalue())
                run_mock.assert_not_called()

    def test_build_command_guards_leading_dash_paths_and_main_rejects_output_dir(self):
        args = CONVERT.parse_args(["-o=-out.md", "--", "-report.pdf"])
        with mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"):
            command = CONVERT.build_command(args)
        self.assertEqual(command, ["/usr/bin/markitdown", "./-report.pdf", "-o", "./-out.md"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "doc.html"
            source.write_text("<h1>Hi</h1>", encoding="utf-8")
            out_dir = tmp_path / "existing-dir"
            out_dir.mkdir()
            stderr = io.StringIO()
            with (
                mock.patch.object(CONVERT.shutil, "which", return_value="/usr/bin/markitdown"),
                mock.patch.object(CONVERT.subprocess, "run") as run_mock,
                redirect_stderr(stderr),
            ):
                code = CONVERT.main([str(source), "-o", str(out_dir)])
            self.assertEqual(code, 2)
            self.assertIn("directory", stderr.getvalue().lower())
            run_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
