"""Print selected decompiled method bodies without dumping private fixtures."""
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / 'local-validation/2026-11-15/battle-engine'

if __name__ == '__main__':
    source = (BASE / (sys.argv[1] + '.readable.cs')).read_text(encoding='utf-8-sig')
    for token in sys.argv[2:]:
        match = re.search(r'(?m)^(\s*)// Token: 0x' + token.removeprefix('0x') + r'\b[^\n]*', source)
        if match is None:
            raise SystemExit('Method not found: ' + token)
        start = source.find('{', match.end())
        depth = 1
        end = start + 1
        while depth and end < len(source):
            depth += (source[end] == '{') - (source[end] == '}')
            end += 1
        print(source[match.start():end])
