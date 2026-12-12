#!/usr/bin/env python3
"""Check local Markdown and HTML documentation links without network access."""

import html
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.ids.update(value for key, value in attrs.items() if key == 'id' or (tag == 'a' and key == 'name'))
        self.links.extend(value for key, value in attrs.items() if key in ('href', 'src') and value)


def parse(path):
    content = path.read_text(encoding='utf-8')
    parser = Links()
    if path.suffix.lower() not in ('.md', '.markdown'):
        parser.feed(content)
        return parser.links, parser.ids
    # shortcut: fenced and inline code are excluded; use a Markdown parser if docs need complex nested links.
    content = re.sub(r'(?ms)^\s*(`{3,}|~{3,}).*?^\s*\1\s*$', '', content)
    content = re.sub(r'`+[^`\n]*`+', '', content)
    parser.feed(content)
    links = parser.links + re.findall(r'!?\[[^\]\n]*\]\(\s*<?([^\s)>]+)>?(?:\s+[^)]*)?\)', content)
    links += re.findall(r'^\s*\[[^\]]+\]:\s*<?([^\s>]+)>?', content, re.M)
    seen = Counter()
    for heading in re.findall(r'^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$', content, re.M):
        heading = re.sub(r'!?\[([^\]]+)\]\([^)]*\)', r'\1', heading)
        heading = html.unescape(re.sub(r'<[^>]+>', '', heading)).lower()
        slug = ''.join(c for c in heading if c.isalnum() or c in ' _-').replace(' ', '-')
        count = seen[slug]
        seen[slug] += 1
        parser.ids.add(f'{slug}-{count}' if count else slug)
    return links, parser.ids


def check(paths):
    errors = []
    for path in paths:
        links, _ = parse(path)
        for link in links:
            url = urlsplit(html.unescape(link))
            if url.scheme or url.netloc or link.startswith('//'):
                continue
            target = (path.parent / unquote(url.path)).resolve() if url.path else path.resolve()
            if not target.exists():
                errors.append(f'{path.relative_to(ROOT)}: missing {link}')
            elif url.fragment and target.is_file() and target.suffix.lower() in ('.md', '.markdown', '.html', '.htm'):
                if unquote(url.fragment) not in parse(target)[1]:
                    errors.append(f'{path.relative_to(ROOT)}: missing anchor {link}')
    return errors


if __name__ == '__main__':
    paths = sorted(ROOT.glob('*.md')) + sorted(p for p in (ROOT / 'docs').rglob('*') if p.suffix.lower() in ('.md', '.html', '.htm'))
    failures = check(paths)
    print('\n'.join(failures) if failures else 'Documentation links OK')
    sys.exit(bool(failures))
