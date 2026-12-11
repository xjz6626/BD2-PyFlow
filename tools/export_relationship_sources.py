"""Export installed-client relationship evidence; never contacts the game API."""
import hashlib
import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/relationships'
DLL = Path(r'E:\Neowiz\Browndust2\Browndust2_10000001\BrownDust II_Data\Managed\Assembly-CSharp.dll')
DNSPY = Path(r'D:\dnSpy-net-win64\dnSpy.Console.exe')
TYPES = {'dating': '0x020012BB', 'friendship': '0x02001370', 'partners': '0x02003F7D',
         'dating-chat': '0x020021DC', 'dating-buy': '0x020021FA',
         'dating-episodes': '0x02002206', 'dating-confirm': '0x020021F8',
         'friendship-manage': '0x020027DC', 'friendship-stories': '0x020027F7',
         'friendship-gifts': '0x020027D8', 'partner-ui': '0x02001D7C',
         'dating-tables': '0x020008E0', 'friendship-tables': '0x020009AF',
         'counseling-tables': '0x020009B1', 'item-types': '0x0200046A',
         'partner-tables': '0x0200087B', 'costume-tables': '0x020008B6',
         'partner-slot': '0x02001D7A', 'gift-item': '0x020027D5',
         'dating-message-item': '0x020021F0', 'dating-meet-item': '0x020021EE',
         'dating-point-reward': '0x02002224', 'game-defaults': '0x020009C9',
         'dating-select': '0x020021F5'}
METHODS = {'server-time-kst':'0x0601AAA4','daily-reset-comparison':'0x0601AAB5'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only',nargs='+',choices=sorted({**TYPES,**METHODS}))
    args=parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    aliases_path=BASE/'aliases.json'
    aliases = json.loads(aliases_path.read_text(encoding='utf-8')) if aliases_path.exists() else {}
    def readable(match):
        original = match[0]
        alias = 's_' + hashlib.sha256(original.encode()).hexdigest()[:8]
        aliases[alias] = original
        return alias
    for name, token in {**TYPES,**METHODS}.items():
        if args.only and name not in args.only:continue
        result = subprocess.run([str(DNSPY), '--no-color', '--show-all', '--no-async',
                                 '--md', token, str(DLL)], capture_output=True, check=True)
        source = result.stdout.decode('utf-8-sig').replace('\r\n', '\n')
        (BASE / (name + '.cs')).write_text(source, encoding='utf-8')
        renamed = re.sub(r'[\u0370-\u03ff\u1f00-\u1fff]+', readable, source)
        (BASE / (name + '.readable.cs')).write_text(renamed, encoding='utf-8')
        print(name, token, len(source), flush=True)
    (BASE / 'aliases.json').write_text(json.dumps(aliases, ensure_ascii=False, indent=2), encoding='utf-8')
    (BASE / 'source-index.json').write_text(json.dumps({'assembly_sha256': hashlib.sha256(DLL.read_bytes()).hexdigest(),
        'types': TYPES,'methods':METHODS}, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
