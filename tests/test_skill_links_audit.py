import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills"

AUDITED_SKILLS = (
    "brave-search",
    "bw",
    "gh",
    "gog",
    "hf-cli",
    "long-horizon-plan-execution",
    "searxng-search",
    "single-page-site",
    "systematic-debugging",
    "xurl",
)

FENCED_BLOCK_RE = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
MD_LINK_RE = re.compile(r"!?\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def load_quick_validate():
    path = SKILLS_DIR / "skill-creator" / "scripts" / "quick_validate.py"
    spec = importlib.util.spec_from_file_location("quick_validate_audit", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


QUICK_VALIDATE = load_quick_validate()


def strip_fenced_blocks(text: str) -> str:
    return FENCED_BLOCK_RE.sub("", text)


class SkillLinksAndValidationAuditTests(unittest.TestCase):
    def test_all_skills_pass_quick_validate(self):
        skill_dirs = sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir())
        self.assertGreater(len(skill_dirs), 0)
        for skill_dir in skill_dirs:
            with self.subTest(skill=skill_dir.name):
                valid, message = QUICK_VALIDATE.validate_skill(skill_dir)
                self.assertTrue(valid, f"{skill_dir.name}: {message}")

    def test_markdown_relative_links_resolve_within_skills(self):
        broken = []
        for md_path in sorted(SKILLS_DIR.rglob("*.md")):
            body = strip_fenced_blocks(md_path.read_text(encoding="utf-8"))
            for match in MD_LINK_RE.finditer(body):
                href = match.group(1).strip()
                if href.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target_rel = href.split("#", 1)[0].split("?", 1)[0]
                if not target_rel:
                    continue
                resolved = (md_path.parent / target_rel).resolve()
                if not resolved.exists():
                    broken.append(
                        f"{md_path.relative_to(ROOT)} -> {href}"
                    )
        self.assertEqual(broken, [], f"Broken relative links found: {broken}")

    def test_audited_skill_json_blocks_parse(self):
        for skill in AUDITED_SKILLS:
            skill_dir = SKILLS_DIR / skill
            for md_path in sorted(skill_dir.rglob("*.md")):
                text = md_path.read_text(encoding="utf-8")
                for idx, match in enumerate(FENCED_BLOCK_RE.finditer(text), start=1):
                    lang = match.group(1).strip().lower()
                    if lang == "json":
                        with self.subTest(
                            file=str(md_path.relative_to(ROOT)), block=idx
                        ):
                            json.loads(match.group(2))

    def test_openai_agent_manifests_match_skill_directory(self):
        for manifest in sorted(SKILLS_DIR.rglob("agents/openai.yaml")):
            skill_name = manifest.parents[1].name
            text = manifest.read_text(encoding="utf-8")
            with self.subTest(skill=skill_name):
                self.assertRegex(text, r'(?m)^\s*display_name:\s*".+"$')
                self.assertRegex(text, r'(?m)^\s*short_description:\s*".+"$')
                self.assertRegex(
                    text,
                    rf'(?m)^\s*default_prompt:\s*".*\${re.escape(skill_name)}\b.*"$',
                )

    def test_systematic_debugging_has_no_dangling_script_or_skill_references(self):
        skill_dir = SKILLS_DIR / "systematic-debugging"
        skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        tracing_md = (skill_dir / "root-cause-tracing.md").read_text(encoding="utf-8")

        self.assertNotIn("find-polluter.sh", tracing_md)
        self.assertNotIn("testing-patterns", skill_md)
        self.assertIn("[root-cause-tracing.md](root-cause-tracing.md)", skill_md)
        self.assertTrue((skill_dir / "root-cause-tracing.md").is_file())

    def test_bw_raw_item_examples_filter_secrets(self):
        bw_md = (SKILLS_DIR / "bw" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotRegex(bw_md, r"(?m)^bw list items --search github\s*$")
        self.assertNotRegex(bw_md, r"(?m)^bw get item ITEM_ID_OR_NAME\s*$")
        self.assertIn("bw list items --search github \\", bw_md)
        self.assertIn("bw get item ITEM_ID_OR_NAME \\", bw_md)

    def test_gh_references_use_type_safe_project_jq_and_link_auth(self):
        projects_md = (
            SKILLS_DIR / "gh" / "references" / "projects.md"
        ).read_text(encoding="utf-8")
        issues_md = (
            SKILLS_DIR / "gh" / "references" / "issues.md"
        ).read_text(encoding="utf-8")

        self.assertNotIn(".status.name //", projects_md)
        self.assertNotIn(".content.repository.nameWithOwner //", projects_md)
        self.assertNotIn(".assignees[]?.login", projects_md)

        for name, content in (("projects.md", projects_md), ("issues.md", issues_md)):
            with self.subTest(file=name):
                self.assertNotIn("credential collection form", content)
                self.assertIn("set_up_tools", content)
                self.assertIn("/link cli:github", content)

    def test_gog_person_required_points_above_to_canonical_user_required(self):
        gog_md = (SKILLS_DIR / "gog" / "SKILL.md").read_text(encoding="utf-8")
        canonical_idx = gog_md.index("`canonical_user_required`")
        person_idx = gog_md.index("`person_required`")
        self.assertLess(canonical_idx, person_idx)
        self.assertNotIn("`canonical_user_required` below", gog_md)
        self.assertIn("`canonical_user_required` above", gog_md)


if __name__ == "__main__":
    unittest.main()
