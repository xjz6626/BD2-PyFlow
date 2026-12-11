"""Print token-scoped reverse-engineering evidence from local exports."""
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / 'local-validation/2026-11-15/relationships'
source = (BASE / (sys.argv[1] + '.readable.cs')).read_text(encoding='utf-8-sig')
source = '\n'.join(line for line in source.splitlines() if line.strip())
if sys.argv[2:] == ['--list']:
    for match in re.finditer(r'// Token: (0x06[0-9A-F]+)[^\n]*\n([^\n]+)', source):
        print(match[1], match[2].strip())
else:
    for token in sys.argv[2:]:
        match = re.search(r'// Token: ' + re.escape(token) + r'\b[^\n]*', source)
        if match is None:
            raise ValueError('Unknown method token ' + token)
        opening = re.search(r'(?m)^[ \t]*\{', source[match.end():])
        start = match.end() + opening.end() - 1
        depth, end = 1, start + 1
        while depth and end < len(source):
            depth += (source[end] == '{') - (source[end] == '}')
            end += 1
        print(source[match.start():end])
