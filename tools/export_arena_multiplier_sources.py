"""Read-only installed-client source evidence for arena ticket and UI rules."""
import concurrent.futures
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-16/arena-complete/multiplier-source'
DLL = Path(r'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
DNSPY = Path(r'D:\dnSpy-net-win64\dnSpy.Console.exe')
TYPES = {'pvp-matching-ui': '0x02002FA9', 'pvp-default-ui': '0x0200195C',
         'pvp-lobby-ui': '0x02002F91', 'battle-result-ui': '0x02001857',
         'battle-pvp-info': '0x02001947'}


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    aliases = {}
    def readable(match):
        original = match[0]
        alias = 's_' + hashlib.sha256(original.encode()).hexdigest()[:8]
        aliases[alias] = original
        return alias
    def export(item):
        name, token = item
        result = subprocess.run([str(DNSPY), '--no-color', '--show-all', '--no-async',
                                 '--md', token, str(DLL)], capture_output=True, check=True)
        source = result.stdout.decode('utf-8-sig').replace('\r\n', '\n')
        (BASE / (name + '.cs')).write_text(source, encoding='utf-8')
        (BASE / (name + '.readable.cs')).write_text(
            re.sub(r'[\u0370-\u03ff\u1f00-\u1fff]+', readable, source), encoding='utf-8')
        return name, token, len(source)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(export, TYPES.items()):
            print(*result, flush=True)
    (BASE / 'aliases.private.json').write_text(json.dumps(aliases, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
