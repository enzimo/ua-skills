#!/usr/bin/env python3
"""Validate and build deterministic release archives for every skill."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
PYTHON_CACHE_SUFFIXES = {".pyc", ".pyo"}


def should_package(source: Path, skill: Path) -> bool:
    """Exclude Python bytecode caches that never belong in a skill archive."""
    relative = source.relative_to(skill)
    return (
        "__pycache__" not in relative.parts
        and source.suffix not in PYTHON_CACHE_SUFFIXES
    )


def read_version(root: Path = ROOT) -> str:
    """Read and validate the repository version."""
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not SEMVER.fullmatch(version):
        raise ValueError(f"VERSION is not valid Semantic Versioning: {version!r}")
    return version


def verify_tag(version: str, tag: str | None) -> None:
    """Require a supplied release tag to match VERSION exactly."""
    if tag is not None and tag != f"v{version}":
        raise ValueError(f"tag {tag!r} does not match VERSION {version!r}")


def validate_skill(root: Path, skill: Path) -> None:
    """Run the repository's canonical validator for one skill."""
    validator = root / "skills" / "skill-creator" / "scripts" / "quick_validate.py"
    subprocess.run([sys.executable, str(validator), str(skill)], check=True)


def archive_skill(skill: Path, destination: Path) -> None:
    """Write one skill archive with stable ordering, metadata, and timestamps."""
    if skill.is_symlink() or not skill.is_dir():
        raise ValueError(f"skill path must be a non-symlink directory: {skill}")

    skill_root = skill.resolve()
    entries: list[tuple[str, Path, int]] = []
    for top, dirnames, filenames in os.walk(skill, followlinks=False):
        top_path = Path(top)
        next_dirs: list[str] = []
        for dirname in sorted(dirnames):
            candidate = top_path / dirname
            if candidate.is_symlink():
                raise ValueError(
                    f"refusing to package symlink inside {skill.name}: "
                    f"{candidate.relative_to(skill).as_posix()}"
                )
            if dirname != "__pycache__":
                next_dirs.append(dirname)
        dirnames[:] = next_dirs

        for filename in sorted(filenames):
            source = top_path / filename
            if source.is_symlink():
                raise ValueError(
                    f"refusing to package symlink inside {skill.name}: "
                    f"{source.relative_to(skill).as_posix()}"
                )
            if not should_package(source, skill):
                continue
            st = source.lstat()
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(
                    f"refusing to package non-regular file inside {skill.name}: "
                    f"{source.relative_to(skill).as_posix()}"
                )
            if not source.resolve().is_relative_to(skill_root):
                raise ValueError(
                    f"refusing to package file outside {skill.name}: "
                    f"{source.relative_to(skill).as_posix()}"
                )
            relative = source.relative_to(skill.parent).as_posix()
            entries.append((relative, source, st.st_mode))

    entries.sort(key=lambda item: item[0])
    with zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        for relative, source, st_mode in entries:
            info = zipfile.ZipInfo(relative, ZIP_TIMESTAMP)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if st_mode & 0o111 else 0o644
            info.external_attr = (mode & 0xFFFF) << 16
            archive.writestr(info, source.read_bytes(), compresslevel=9)


def sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_release(root: Path, output_dir: Path, tag: str | None = None) -> list[Path]:
    """Validate all skills and create the complete release artifact set."""
    version = read_version(root)
    verify_tag(version, tag)

    skills_dir = root / "skills"
    if output_dir.resolve().is_relative_to(skills_dir.resolve()):
        raise ValueError(f"output directory must not be inside skills/: {output_dir}")

    skills: list[Path] = []
    for path in sorted(skills_dir.iterdir()):
        if path.is_symlink():
            raise ValueError(f"refusing to package symlinked skill entry: {path.name}")
        if path.is_dir() and (path / "SKILL.md").is_file():
            skills.append(path)
    if not skills:
        raise ValueError("no skills found to package")

    for skill in skills:
        validate_skill(root, skill)

    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix=".build-release-", dir=output_dir) as tmp:
        stage = Path(tmp)
        staged_archives: list[Path] = []
        for skill in skills:
            staged = stage / f"{skill.name}-{version}.zip"
            archive_skill(skill, staged)
            staged_archives.append(staged)

        staged_checksums = stage / "SHA256SUMS"
        staged_checksums.write_text(
            "".join(
                f"{sha256(artifact)}  {artifact.name}\n" for artifact in staged_archives
            ),
            encoding="utf-8",
        )

        for stale in [*output_dir.glob("*.zip"), output_dir / "SHA256SUMS"]:
            if stale.exists():
                stale.unlink()

        for staged in [*staged_archives, staged_checksums]:
            final_path = output_dir / staged.name
            os.replace(staged, final_path)
            artifacts.append(final_path)

    return artifacts


def main() -> int:
    """Parse command-line arguments and build the release."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="release tag, which must equal v<VERSION>")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()

    try:
        artifacts = build_release(ROOT, args.output.resolve(), args.tag)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        print(f"release build failed: {error}", file=sys.stderr)
        return 1

    for artifact in artifacts:
        print(artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
