import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_docs


class DocumentationLinksTest(unittest.TestCase):
    def test_guides_cover_same_numbered_sections(self):
        import re

        guides = [check_docs.ROOT / 'docs' / f'user-guide.{language}.md' for language in ('de', 'en')]
        sections = [re.findall(r'^## (\d+)\.', guide.read_text(encoding='utf-8'), re.M) for guide in guides]
        self.assertEqual(sections[0], sections[1])
        self.assertTrue(sections[0])

    def test_links_and_anchors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.md'
            target = root / 'target.md'
            target.write_text('# Über view\n# Über view\n', encoding='utf-8')
            source.write_text(
                '[ok](target.md#über-view-1) ![image](missing.png)\n'
                '[bad anchor](target.md#absent)\n'
                '[web](https://example.com/no-network)\n'
                '```md\n[example](missing.md)\n```\n', encoding='utf-8'
            )
            with patch.object(check_docs, 'ROOT', root):
                errors = check_docs.check([source])
            self.assertEqual(len(errors), 2)
            self.assertTrue(any('missing.png' in error for error in errors))
            self.assertTrue(any('#absent' in error for error in errors))


if __name__ == '__main__':
    unittest.main()
