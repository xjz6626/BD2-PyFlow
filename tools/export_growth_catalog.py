"""Export public design-table facts for local, account-free roster filtering."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from game_catalog import default_tables

# Installed client Proto.Net.Define_CharElementType (0x020046AB).
ELEMENTS = [{'id': 0, 'name': '水'}, {'id': 1, 'name': '火'},
            {'id': 2, 'name': '风'}, {'id': 3, 'name': '光'}, {'id': 4, 'name': '暗'}]


def growth_catalog(tables):
    growth = tables.rows('CharGrowthTable')
    characters = {}
    for ident, row in tables.rows('CharTable').items():
        cap = growth.get(row.charGrowthId)
        characters[str(ident)] = dict(element=int(row.element), rarity=int(row.grade),
                                      level_cap=int(cap.maxLevel) if cap is not None else None,
                                      is_temporary=int(getattr(row, 'type', 0)) == 1)
    return dict(schema=1, elements=ELEMENTS, characters=characters,
                costumes={str(ident): dict(level_cap=int(row.maxLevel))
                          for ident, row in tables.rows('CostumeTable').items()},
                source='CharTable.element/grade/charGrowthId/type + CharGrowthTable.maxLevel + CostumeTable.maxLevel; Define_CharElementType 0x020046AB; CharDBInfo.Temporary 0x0601B5DA')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'backend/static/game-icons/growth-catalog.json')
    args = parser.parse_args()
    catalog = growth_catalog(default_tables())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp = args.output.with_suffix('.tmp')
    temp.write_text(json.dumps(catalog, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(args.output)
    print(json.dumps(dict(characters=len(catalog['characters']), costumes=len(catalog['costumes']), game_requests=0)))


if __name__ == '__main__':
    main()
