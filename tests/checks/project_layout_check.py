"""Check project-owned Markdown links and catch loose test outputs in the root."""
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]


class ProjectLayout(unittest.TestCase):
    def test_local_document_links(self):
        documents = list(ROOT.glob("*.md"))
        for directory in ("docs", "evidence", "tests", "packaging"):
            documents.extend((ROOT / directory).rglob("*.md"))
        for path in documents:
            for match in re.finditer(r"\]\((<[^>]+>|[^)\n]+)\)", path.read_text("utf-8-sig")):
                link = urlsplit(match[1].strip("<>"))
                if link.scheme or link.netloc or not link.path:
                    continue
                with self.subTest(document=path.relative_to(ROOT), link=link.path):
                    self.assertTrue((path.parent / unquote(link.path)).exists())

    def test_root_has_no_loose_test_outputs(self):
        for pattern in ("acceptance*.json*", "*.jsonl", "*.png", "*.log"):
            with self.subTest(pattern=pattern):
                self.assertEqual(list(ROOT.glob(pattern)), [])


if __name__ == "__main__":
    unittest.main()
