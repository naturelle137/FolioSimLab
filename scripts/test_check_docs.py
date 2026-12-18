import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_docs

# German UI labels that may appear in bold in English documents on purpose.
ALLOWED_GERMAN_LABELS: set[str] = set()


def _leaves(tree, prefix=''):
    for key, value in tree.items():
        if isinstance(value, str):
            yield prefix + key, value
        else:
            yield from _leaves(value, f'{prefix}{key}.')


def _label(text):
    return ' '.join(text.split()).rstrip(':.?!').strip()


def german_ui_labels():
    locales = check_docs.ROOT / 'frontend' / 'src' / 'locales'
    de, en = (
        dict(_leaves(json.loads((locales / f'{language}.json').read_text(encoding='utf-8'))))
        for language in ('de', 'en')
    )
    return {_label(value) for key, value in de.items() if value != en.get(key)} - {_label(v) for v in en.values()}


def bold_german_labels(markdown, german):
    """German UI labels in bold text; `A → B` paths count label by label."""
    markdown = re.sub(r'(?ms)^\s*(`{3,}|~{3,}).*?^\s*\1\s*$', '', markdown)
    found = []
    for match in re.finditer(r'(\*\*|__)(?=\S)((?:(?!\n\s*\n).)+?)(?<=\S)\1|<(b|strong)>(.+?)</\3>', markdown, re.S):
        for part in (match[2] or match[4]).split('→'):
            if _label(part) in german - ALLOWED_GERMAN_LABELS:
                found.append(_label(part))
    return found


def english_documents():
    docs = sorted((check_docs.ROOT / 'docs').glob('*.md'))
    return [check_docs.ROOT / 'README.en.md', *(p for p in docs if not p.name.endswith('.de.md'))]


class DocumentationLinksTest(unittest.TestCase):
    def test_guides_cover_same_numbered_sections(self):
        import re

        guides = [check_docs.ROOT / 'docs' / f'user-guide.{language}.md' for language in ('de', 'en')]
        sections = [re.findall(r'^## (\d+)\.', guide.read_text(encoding='utf-8'), re.M) for guide in guides]
        self.assertEqual(sections[0], sections[1])
        self.assertTrue(sections[0])

    def test_english_documents_use_no_german_ui_labels(self):
        german = german_ui_labels()
        documents = english_documents()
        self.assertIn(check_docs.ROOT / 'docs' / 'user-guide.en.md', documents)
        for path in documents:
            with self.subTest(path.name):
                self.assertEqual(bold_german_labels(path.read_text(encoding='utf-8'), german), [])

    def test_german_ui_label_detection(self):
        german = german_ui_labels()
        text = (
            '**Daten → Daten aktualisieren**, **Verstanden und\nakzeptiert**, __Einstellungen:__ '
            '<strong>Depots</strong> **Data** **System** plain Daten\n```\n**Wissen**\n```\n'
        )
        self.assertEqual(
            bold_german_labels(text, german),
            ['Daten', 'Daten aktualisieren', 'Verstanden und akzeptiert', 'Einstellungen', 'Depots'],
        )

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
