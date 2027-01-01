#!/usr/bin/env python3
"""Run structural validation for a skill package."""

import importlib.util
import re
import sys
from pathlib import Path

FRONTMATTER = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
VALID_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
UNFINISHED_MARKERS = (
    "TODO:",
    "Replace with actual",
    "This is a placeholder",
)
GENERATED_EXAMPLE_PATHS = (
    Path("scripts/example.py"),
    Path("references/example.md"),
    Path("assets/example.txt"),
)


# On a line of its own under a heading: the most characters that heading's
# section may hold, subsections included. Under the top heading it covers the file.
SIZE_LIMIT = re.compile(r"^<!-- max-chars: (\d+) -->$")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


BLOCK_SCALAR = re.compile(r"^([|>])(?:[+-]?\d*|\d*[+-]?)(?:\s+#.*)?$")


def _unquote_yaml_scalar(raw):
    """Strip matching YAML single or double quotes from a single-line scalar."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\").strip()
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1].replace("''", "'").strip()
    return raw.strip()


def _collect_indented_lines(lines, start_index):
    """Collect indented (and intervening blank) lines belonging to a YAML scalar."""
    collected = []
    index = start_index
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            collected.append("")
            index += 1
            continue
        if line[0] in (" ", "\t"):
            collected.append(line)
            index += 1
            continue
        break
    while collected and not collected[-1].strip():
        collected.pop()
    return collected


def frontmatter_value(frontmatter, field):
    """Extract a YAML frontmatter scalar value (single-line, quoted, or block)."""
    lines = frontmatter.splitlines()
    pattern = re.compile(rf"^{re.escape(field)}:(.*)$")
    for idx, line in enumerate(lines):
        match = pattern.match(line)
        if not match:
            continue
        rest = match.group(1).strip()
        block = BLOCK_SCALAR.match(rest)
        if block:
            body_lines = _collect_indented_lines(lines, idx + 1)
            if not body_lines:
                return None
            non_empty = [item for item in body_lines if item.strip()]
            indent = min(len(item) - len(item.lstrip(" \t")) for item in non_empty)
            dedented = [item[indent:] if item.strip() else "" for item in body_lines]
            if block.group(1) == "|":
                value = "\n".join(dedented).strip()
            else:
                paragraphs = []
                current = []
                for item in dedented:
                    if not item.strip():
                        if current:
                            paragraphs.append(" ".join(current))
                            current = []
                    else:
                        current.append(item.strip())
                if current:
                    paragraphs.append(" ".join(current))
                value = "\n\n".join(paragraphs).strip()
            return value or None

        if not rest:
            continuation = _collect_indented_lines(lines, idx + 1)
            value = " ".join(item.strip() for item in continuation if item.strip())
            return value or None

        if (len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in ('"', "'")):
            value = _unquote_yaml_scalar(rest)
            return value or None

        continuation = _collect_indented_lines(lines, idx + 1)
        if continuation:
            parts = [rest] + [item.strip() for item in continuation if item.strip()]
            return " ".join(parts).strip() or None
        return rest or None
    return None


def unfinished_scaffold(skill_path, skill_content):
    """Return the first unfinished generated file and marker, if present."""
    files = ((Path("SKILL.md"), skill_content),)
    for relative_path in GENERATED_EXAMPLE_PATHS:
        path = skill_path / relative_path
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            files += ((relative_path, content),)

    for relative_path, content in files:
        for marker in UNFINISHED_MARKERS:
            if marker.casefold() in content.casefold():
                return relative_path, marker
    return None


def oversized_section(skill_path):
    """Return a message for the first Markdown section over its declared size limit."""
    for path in sorted(skill_path.rglob("*.md")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            continue
        headings = []  # (line index, level, title)
        limits = []  # (heading, limit)
        fence = ""
        for index, line in enumerate(lines):
            mark = FENCE.match(line)
            if fence:
                closes = mark and mark.group(1).startswith(fence)
                if closes and not line.strip().strip(fence[0]):
                    fence = ""
                continue
            if mark:
                fence = mark.group(1)
                continue
            heading = HEADING.match(line)
            if heading:
                headings.append((index, len(heading.group(1)), heading.group(2)))
            limit = SIZE_LIMIT.match(line.strip())
            if limit and headings:
                limits.append((headings[-1], int(limit.group(1))))
        for (start, level, title), limit in limits:
            end = next((i for i, lvl, _ in headings if i > start and lvl <= level), len(lines))
            # The top heading stands for the whole file.
            first = 0 if level == 1 else start
            size = len("".join(lines[first:end]))
            if size > limit:
                return (
                    f"{path.relative_to(skill_path).as_posix()}: section '{title}' has "
                    f"{size} characters; its limit is {limit}"
                )
    return None


def _load_score_evals():
    """Load sibling score_evals.py without mutating sys.path."""
    if "score_evals" in sys.modules:
        return sys.modules["score_evals"]
    path = Path(__file__).resolve().with_name("score_evals.py")
    spec = importlib.util.spec_from_file_location("score_evals", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["score_evals"] = module
    spec.loader.exec_module(module)
    return module


def validate_optional_evals(skill_path):
    """Validate evals/evals.json when present; reject escaping or broken evals links."""
    evals_dir = skill_path / "evals"
    if not (evals_dir.exists() or evals_dir.is_symlink()):
        return None
    se = _load_score_evals()
    try:
        resolved = se.resolve_contained_path(skill_path, "evals", "evals", must_exist=True)
        if not resolved.is_dir():
            return "Invalid evals: expected a directory"
        evals_file = evals_dir / "evals.json"
        if evals_file.exists() or evals_file.is_symlink():
            se.load_evals_file(skill_path)
    except se.EvalValidationError as exc:
        return f"Invalid evals/evals.json: {exc}"
    return None


def validate_skill(skill_path):
    """Validate package structure and reject unfinished generated content."""
    skill_path = Path(skill_path)
    if not skill_path.is_dir():
        return False, f"Skill directory not found: {skill_path}"
    skill_path = skill_path.resolve()

    skill_md = skill_path / "SKILL.md"
    if not skill_md.is_file():
        return False, "SKILL.md not found"

    content = skill_md.read_text(encoding="utf-8")
    match = FRONTMATTER.match(content)
    if not match:
        return False, "Invalid or missing YAML frontmatter"
    frontmatter = match.group(1)

    name = frontmatter_value(frontmatter, "name")
    if not name:
        return False, "Missing or empty 'name' in frontmatter"
    if len(name) > 64:
        return False, "Name must be 64 characters or fewer"
    if not VALID_NAME.fullmatch(name):
        return False, (
            f"Name '{name}' must use lowercase letters, digits, and single hyphens "
            "between words"
        )
    if name != skill_path.name:
        return False, f"Name '{name}' must match directory '{skill_path.name}'"

    description = frontmatter_value(frontmatter, "description")
    if not description:
        return False, "Missing or empty 'description' in frontmatter"
    if "<" in description or ">" in description:
        return False, "Description cannot contain angle brackets (< or >)"

    unfinished = unfinished_scaffold(skill_path, content)
    if unfinished:
        relative_path, marker = unfinished
        return False, (
            f"Unfinished scaffold in {relative_path.as_posix()}: found '{marker}'"
        )

    oversized = oversized_section(skill_path)
    if oversized:
        return False, oversized

    evals_error = validate_optional_evals(skill_path)
    if evals_error:
        return False, evals_error

    return True, "Skill is valid"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python quick_validate.py <skill_directory>")
        sys.exit(1)

    valid, message = validate_skill(sys.argv[1])
    print(message)
    sys.exit(0 if valid else 1)
