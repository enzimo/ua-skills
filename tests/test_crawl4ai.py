import importlib.util
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "crawl4ai"
SKILL_MD = SKILL_DIR / "SKILL.md"
VALIDATOR_PATH = ROOT / "skills" / "skill-creator" / "scripts" / "quick_validate.py"


def _load_validator():
    spec = importlib.util.spec_from_file_location("quick_validate", VALIDATOR_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


QUICK_VALIDATE = _load_validator()


class Crawl4AISkillTests(unittest.TestCase):
    def test_skill_passes_quick_validate(self):
        valid, message = QUICK_VALIDATE.validate_skill(SKILL_DIR)
        self.assertTrue(valid, message)

    def test_documents_empty_md_js_rendered_fallback(self):
        content = SKILL_MD.read_text(encoding="utf-8")

        self.assertIn("crawl4ai_md", content)
        self.assertIn("crawl4ai_crawl", content)
        self.assertIn("crawler_config", content)
        self.assertIn("wait_for", content)
        self.assertIn("delay_before_return_html", content)
        self.assertIn("css_selector", content)
        self.assertIn("x.com", content)
        self.assertIn("HTTP 200", content)
        # Crawl4AI 0.9.x untrusted API/MCP requests reject JS wait_for values.
        self.assertIn("css:", content)
        self.assertRegex(
            content,
            r"rejects\s+JavaScript\s+`wait_for`",
        )

    def test_crawl_fallback_json_example_is_valid(self):
        content = SKILL_MD.read_text(encoding="utf-8")
        json_blocks = re.findall(r"```json\s*\n(.*?)\n```", content, flags=re.DOTALL)
        self.assertGreaterEqual(len(json_blocks), 1)

        payload = json.loads(json_blocks[0])
        self.assertIsInstance(payload.get("urls"), list)
        self.assertTrue(payload["urls"])
        crawler_config = payload.get("crawler_config")
        self.assertIsInstance(crawler_config, dict)
        self.assertTrue(str(crawler_config.get("wait_for", "")).startswith("css:"))
        self.assertIsInstance(crawler_config.get("delay_before_return_html"), (int, float))
        self.assertGreater(crawler_config["delay_before_return_html"], 0)
        self.assertIn("css_selector", crawler_config)


if __name__ == "__main__":
    unittest.main()
