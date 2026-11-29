from contextlib import closing
import json
import sqlite3

from .input import canonical, command_parts
from .store import GENESIS, connect, execute, link_hash, snapshot, transaction


def read_history(database):
    with closing(connect(database, readonly=True)) as db, transaction(db, 'BEGIN'):
        entries = [dict(row) for row in db.execute('SELECT * FROM command_journal ORDER BY seq')]
        return entries, snapshot(db)


def rebuild(entries, handlers, db):
    previous = GENESIS
    differences = []
    for seq, row in enumerate(entries, 1):
        expected = link_hash(previous, row['seq'], row['command_id'], row['original'], row['outcome'])
        if row['seq'] != seq or row['link'] != expected:
            differences.append({'kind': 'journal_link_mismatch', 'seq': row['seq']})
        previous = row['link']
        try:
            command = json.loads(row['original'])
            command_id, _, _ = command_parts(command)
            if command_id != row['command_id'] or canonical(command) != row['original']:
                raise ValueError('command identity or encoding differs')
            restored = canonical(execute(db, handlers, command))
        except (ValueError, TypeError, sqlite3.Error) as error:
            differences.append({'kind': 'command_mismatch', 'seq': seq, 'detail': str(error)})
            continue
        if restored != row['outcome']:
            differences.append({'kind': 'decision_mismatch', 'seq': seq})
    return differences


def compare(actual, replayed):
    differences = []
    for table in sorted(actual.keys() | replayed.keys()):
        original = actual.get(table)
        rebuilt = replayed.get(table)
        if original == rebuilt:
            continue
        differences.append({'kind': 'state_mismatch', 'table': table,
                            'actual_rows': None if original is None else len(original),
                            'rebuilt_rows': None if rebuilt is None else len(rebuilt)})
    return differences


def audit(database, handlers):
    try:
        entries, actual = read_history(database)
        with closing(connect(':memory:')) as memory:
            differences = rebuild(entries, handlers, memory) + compare(actual, snapshot(memory))
    except (ValueError, TypeError, sqlite3.Error) as error:
        return {'verified': False, 'differences': [{'kind': 'storage_mismatch', 'detail': str(error)}]}
    return {'verified': not differences, 'commands': len(entries), 'differences': differences,
            'business_rows': {table: len(rows) for table, rows in actual.items()}}

