"""Prepare/inspect a new local content bundle without gameplay requests."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status', action='store_true', help='Only show the last scan; no extraction or network')
    args = parser.parse_args()
    from content_adapter import scan, status
    from game_catalog import default_tables
    report = status() if args.status else scan(default_tables())
    report.pop('extraction', None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report.get('status') in ('failed', 'review_required') else 0


if __name__ == '__main__':
    raise SystemExit(main())
