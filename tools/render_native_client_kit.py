"""Render an isolated, unbuilt native-worker source kit from a proven token map.

This never patches the installed game, enables a worker, or sends game IO.
Rendering is deliberately separate from rebuilding and regression acceptance.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
CORE_FILES = (
    'native_battle_bootstrap.ps1', 'native_battle_actions.ps1',
    'native_pve_rounds.ps1', 'native_permanent_rounds.ps1',
    'native_roguelike_rounds.ps1', 'native_totalwar.ps1',
    'native_display_projection.cs', 'native_source_statistics.cs',
    'native_source_statistics.ps1', 'native_source_terminal.cs',
    'native_source_terminal.ps1',
)
TOKEN = re.compile(r'(?<![\w])0[xX](?:02|04|06|0[aA]|2[bB])[0-9a-fA-F]{6}(?![\w])')
ALIAS_PATH = 'local-validation/2026-11-15/battle-engine/aliases.json'
PROOF_FIELD = '0x0400050E'
PROOF_LITERALS = {'getter_il': '027B0E0500042A', 'setter_il': '02037D0E0500042A'}


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical_token(value: str) -> str:
    # A complete structure map may also carry Property/Event metadata used to
    # prove alias names. Only TOKEN's explicit source inventory is rewritten.
    if (not isinstance(value, str) or re.fullmatch(r'0[xX][0-9a-fA-F]{8}', value) is None
            or int(value[2:4], 16) > 0x2C):
        raise ValueError(f'Invalid metadata token: {value!r}')
    return '0x' + value[2:].upper()


def _quoted_end(text: str, start: int, quote: str, language: str) -> int:
    """Find one regular string/character literal, retaining original contents."""
    index = start + 1
    verbatim = language == 'cs' and start > 0 and text[start - 1] == '@'
    while index < len(text):
        char = text[index]
        if language == 'ps1' and char == '`' and quote == '"':
            index += 2
            continue
        if language == 'cs' and not verbatim and char == '\\':
            index += 2
            continue
        if char == quote:
            if index + 1 < len(text) and text[index + 1] == quote and (
                    language == 'ps1' and quote == "'" or verbatim):
                index += 2
                continue
            return index + 1
        index += 1
    raise ValueError('Unterminated source string; refusing to guess token boundaries')


def source_spans(text: str, language: str):
    """Yield code, literal and comment spans for the controlled PS/C# sources.

    PowerShell Add-Type here-strings are parsed as embedded C#, so runtime
    numeric tokens there are included while their C# labels stay unchanged.
    """
    index = 0
    code_start = 0
    while index < len(text):
        kind, end = None, None
        if language == 'ps1' and text.startswith('<#', index):
            close = text.find('#>', index + 2)
            if close < 0:
                raise ValueError('Unterminated PowerShell block comment')
            kind, end = 'comment', close + 2
        elif language == 'ps1' and text[index] == '#':
            close = text.find('\n', index)
            kind, end = 'comment', len(text) if close < 0 else close
        elif language == 'cs' and text.startswith('//', index):
            close = text.find('\n', index)
            kind, end = 'comment', len(text) if close < 0 else close
        elif language == 'cs' and text.startswith('/*', index):
            close = text.find('*/', index + 2)
            if close < 0:
                raise ValueError('Unterminated C# block comment')
            kind, end = 'comment', close + 2
        elif language == 'ps1' and text[index:index + 2] in ("@'", '@"'):
            marker = text[index + 1] + '@'
            match = re.search(r'(?m)^' + re.escape(marker) + r'(?=\s|$)', text[index + 2:])
            if match is None:
                raise ValueError('Unterminated PowerShell here-string')
            close = index + 2 + match.start()
            if code_start < index:
                yield 'code', code_start, index
            yield 'literal', index, index + 2
            for embedded_kind, first, last in source_spans(text[index + 2:close], 'cs'):
                yield embedded_kind, index + 2 + first, index + 2 + last
            yield 'literal', close, close + 2
            index = close + 2
            code_start = index
            continue
        elif text[index] in ('"', "'"):
            kind = 'literal'
            end = _quoted_end(text, index, text[index], language)
        if kind is not None:
            if code_start < index:
                yield 'code', code_start, index
            yield kind, index, end
            index = end
            code_start = index
        else:
            index += 1
    if code_start < len(text):
        yield 'code', code_start, len(text)


def token_occurrences(text: str, filename: str):
    """Identify executable tokens and the few known operational token strings."""
    language = 'cs' if filename.endswith('.cs') else 'ps1'
    for kind, first, last in source_spans(text, language):
        for match in TOKEN.finditer(text, first, last):
            start, end = match.span()
            line_start = text.rfind('\n', 0, start) + 1
            line_end = text.find('\n', end)
            if line_end < 0:
                line_end = len(text)
            line = text[line_start:line_end]
            external = (kind == 'code' and
                        re.search(r'\$(?:unity|u)\.ResolveToken\s*\(\s*\[uint32\]\s*$', text[line_start:start]) is not None)
            operational_literal = (kind == 'literal' and
                                   (re.search(r'\$entry\.token\s+-(?:eq|in)\b', line) is not None
                                    or '$fullIL[' in line))
            yield dict(token=canonical_token(match.group()), start=start, end=end,
                       line=text.count('\n', 0, start) + 1,
                       kind='external' if external else 'runtime_literal' if operational_literal else kind,
                       required=not external and (kind == 'code' or operational_literal))


def collect_inventory(source_root=ROOT, files=CORE_FILES):
    source_root = Path(source_root)
    aliases = json.loads((source_root / ALIAS_PATH).read_text('utf-8-sig'))
    sources, occurrences, referenced = {}, {}, set()
    for name in files:
        path = source_root / 'tools' / name
        text = path.read_text('utf-8-sig')
        sources[name] = text
        occurrences[name] = list(token_occurrences(text, name))
        # All symbolic aliases used by native helpers appear as whole words.
        words = set(re.findall(r'(?<![\w])[A-Za-z_][A-Za-z_0-9]*(?![\w])', text))
        referenced.update(words & aliases.keys())
    return dict(schema=1, files=list(files),
                required_tokens=sorted({PROOF_FIELD} | {r['token'] for rows in occurrences.values() for r in rows if r['required']}),
                required_aliases={key: aliases[key] for key in sorted(referenced)},
                occurrences=occurrences, source_sha256={name: sha256((source_root / 'tools' / name).read_bytes()) for name in sources},
                game_requests_sent=0)


def _normalized_map(mapping):
    tokens = {}
    for old, new in mapping.get('tokens', {}).items():
        old, new = canonical_token(old), canonical_token(new)
        if old[:4] != new[:4]:
            raise ValueError(f'Metadata token kind changed: {old} -> {new}')
        if old in tokens and tokens[old] != new:
            raise ValueError(f'Ambiguous metadata token: {old}')
        tokens[old] = new
    names = mapping.get('names', {})
    if not isinstance(names, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v or
                                          any(c in v for c in '\r\n\0') for k, v in names.items()):
        raise ValueError('Invalid or ambiguous native-name mapping')
    return tokens, names


def translate_source(text, filename, tokens, proof):
    edits = [(row['start'], row['end'], tokens[row['token']])
             for row in token_occurrences(text, filename) if row['required']]
    for first, last, replacement in reversed(edits):
        text = text[:first] + replacement + text[last:]
    if filename in ('native_pve_rounds.ps1', 'native_permanent_rounds.ps1', 'native_roguelike_rounds.ps1'):
        for field, old in PROOF_LITERALS.items():
            if text.count("'" + old + "'") != 1:
                raise ValueError(f'{filename}: original initialization IL literal changed')
            text = text.replace("'" + old + "'", "'" + proof[field] + "'")
    text = text.replace("'" + ALIAS_PATH + "'", '"$PSScriptRoot/../aliases.json"')
    if ALIAS_PATH in text:
        raise ValueError(f'{filename}: unresolved legacy aliases path')
    return text


def render_kit(mapping, output, *, assembly_sha, source_root=ROOT, files=CORE_FILES):
    source_root, output = Path(source_root), Path(output)
    assembly_sha = str(assembly_sha).lower()
    if re.fullmatch(r'[0-9a-f]{64}', assembly_sha) is None:
        raise ValueError('Target source assembly SHA256 is required')
    tokens, names = _normalized_map(mapping)
    inventory = collect_inventory(source_root, files)
    missing_tokens = sorted(set(inventory['required_tokens']) - tokens.keys())
    missing_aliases = {key: old for key, old in inventory['required_aliases'].items() if old not in names}
    if missing_tokens or missing_aliases:
        raise ValueError(json.dumps(dict(error='Native source map is incomplete; no kit written',
                                        missing_tokens=missing_tokens, missing_aliases=missing_aliases), ensure_ascii=False))
    if output.exists():
        raise ValueError('Output already exists; choose a new isolated source-kit directory')
    original_init = json.loads((source_root / 'tools/native_battle_initialization.json').read_text('utf-8'))
    proof = copy.deepcopy(original_init['native_proof'])
    old_operand = int(PROOF_FIELD, 16).to_bytes(4, 'little').hex().upper()
    new_operand = int(tokens[PROOF_FIELD], 16).to_bytes(4, 'little').hex().upper()
    for field, expected in PROOF_LITERALS.items():
        if proof.get(field) != expected or expected.count(old_operand) != 1:
            raise ValueError('Original initialization field IL contract changed')
        proof[field] = expected.replace(old_operand, new_operand)
    rendered = {}
    for name in files:
        original = (source_root / 'tools' / name).read_text('utf-8-sig')
        rendered['tools/' + name] = translate_source(original, name, tokens, proof).encode('utf-8')
    translated_aliases = {key: names[value] for key, value in inventory['required_aliases'].items()}
    rendered['aliases.json'] = (json.dumps(translated_aliases, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    required_map = {old: tokens[old] for old in inventory['required_tokens']}
    rendered['token-map.json'] = (json.dumps(dict(schema=1, tokens=required_map), indent=2) + '\n').encode('utf-8')
    original_init['source_client_sha256'] = assembly_sha
    original_init['native_proof'] = proof
    original_init['scripts'] = {name: sha256(rendered['tools/' + name]) for name in original_init['scripts']}
    rendered['tools/native_battle_initialization.json'] = (json.dumps(original_init, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    manifest = dict(schema=1, status='rendered_unbuilt', ready=False, source_client_sha256=assembly_sha,
                    assembly_sha256=assembly_sha,
                    mapping_sha256=sha256(json.dumps(mapping, sort_keys=True, ensure_ascii=False).encode('utf-8')),
                    source_sha256=inventory['source_sha256'], files={name: sha256(raw) for name, raw in rendered.items()},
                    translated_tokens=len(inventory['required_tokens']), translated_aliases=len(translated_aliases),
                    external_tokens=[dict(file=name, **row) for name, rows in inventory['occurrences'].items() for row in rows if row['kind'] == 'external'],
                    initialization=dict(original=copy.deepcopy(json.loads((source_root / 'tools/native_battle_initialization.json').read_text('utf-8'))['native_proof']), translated=proof),
                    token_map=required_map,
                    game_requests_sent=0, mutation_requests_sent=0)
    output.mkdir(parents=True)
    for name, raw in rendered.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(raw)
    (output / 'kit-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', 'utf-8')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=ROOT)
    parser.add_argument('--inventory-only', type=Path)
    parser.add_argument('--mapping', type=Path)
    parser.add_argument('--assembly-sha')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.inventory_only:
        report = collect_inventory(args.source_root)
        args.inventory_only.parent.mkdir(parents=True, exist_ok=True)
        args.inventory_only.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', 'utf-8')
        print(json.dumps(dict(required_tokens=len(report['required_tokens']), required_aliases=len(report['required_aliases']),
                              inventory=str(args.inventory_only), game_requests_sent=0), ensure_ascii=False))
        return
    if not args.mapping or not args.output or not args.assembly_sha:
        parser.error('--mapping, --assembly-sha and --output are required when rendering')
    try:
        result = render_kit(json.loads(args.mapping.read_text('utf-8-sig')), args.output,
                            assembly_sha=args.assembly_sha, source_root=args.source_root)
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps(dict(status=result['status'], ready=result['ready'], output=str(args.output),
                          translated_tokens=result['translated_tokens'], translated_aliases=result['translated_aliases'],
                          game_requests_sent=0), ensure_ascii=False))


if __name__ == '__main__':
    main()
