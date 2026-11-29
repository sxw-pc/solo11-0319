import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from . import HANDLERS
from .audit import audit
from .store import connect, execute, read_snapshot


FIXTURES = Path(__file__).resolve().parent.parent / 'fixtures'


def run_scenario(db, file):
    commands = json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(commands, list):
        raise ValueError('scenario must contain a command array')
    return [{'id': command['id'], 'decision': execute(db, HANDLERS, command)} for command in commands]


def parser_for_cli():
    parser = argparse.ArgumentParser(description='Offline middleware workbench')
    parser.add_argument('--db', type=Path, required=True)
    sub = parser.add_subparsers(dest='group', required=True)
    sub.add_parser('audit', help='replay original inputs and compare persisted decisions and rows')
    sub.add_parser('snapshot', help='print materialized business rows')
    sub.add_parser('demo', help='apply bundled original-input scenario')
    scenario = sub.add_parser('scenario', help='apply a JSON command array')
    scenario.add_argument('file', type=Path)
    groups = sorted({action.split('.')[0] for action in HANDLERS})
    for group in groups:
        entry = sub.add_parser(group, help=f'operate the {group} subsystem')
        entry.add_argument('operation', choices=sorted(key.split('.')[1] for key in HANDLERS
                                                      if key.startswith(group + '.')))
        entry.add_argument('id', help='stable command identifier')
        entry.add_argument('data', help='JSON object, or @path to a UTF-8 JSON file')
    return parser


def process(args):
    if args.group == 'audit':
        result = audit(args.db, HANDLERS)
        return result, 0 if result['verified'] else 2
    if args.group == 'snapshot':
        return read_snapshot(args.db), 0
    with closing(connect(args.db)) as db:
        if args.group in ('demo', 'scenario'):
            source = FIXTURES / 'demo.json' if args.group == 'demo' else args.file
            return run_scenario(db, source), 0
        raw = Path(args.data[1:]).read_text(encoding='utf-8') if args.data.startswith('@') else args.data
        command = {'id': args.id, 'action': f'{args.group}.{args.operation}', 'data': json.loads(raw)}
        return execute(db, HANDLERS, command), 0


def main():
    args = parser_for_cli().parse_args()
    try:
        payload, code = process(args)
    except (OSError, ValueError, sqlite3.Error, KeyError) as error:
        payload, code = {'error': str(error)}, 2
    json.dump(payload, sys.stdout, ensure_ascii=True, sort_keys=True)
    sys.stdout.write('\n')
    return code


if __name__ == '__main__':
    raise SystemExit(main())

