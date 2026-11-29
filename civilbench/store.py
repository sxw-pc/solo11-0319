from contextlib import closing, contextmanager
from inspect import signature
import json
from pathlib import Path
import sqlite3

from .input import Refused, canonical, command_parts, digest


GENESIS = '0' * 64
SCHEMA = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
JOURNAL = """
CREATE TABLE IF NOT EXISTS command_journal (
    seq INTEGER PRIMARY KEY,
    command_id TEXT NOT NULL UNIQUE,
    original TEXT NOT NULL,
    outcome TEXT NOT NULL,
    link TEXT NOT NULL
);
"""


def connect(database, *, readonly=False):
    filename = Path(database).resolve().as_uri() + '?mode=ro' if readonly else database
    db = sqlite3.connect(filename, uri=readonly, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    if not readonly and db.execute('PRAGMA user_version').fetchone()[0] == 0:
        db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + JOURNAL + '\nPRAGMA user_version=1;\nCOMMIT;')
    return db


@contextmanager
def transaction(db, start):
    db.execute(start)
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def link_hash(previous, seq, command_id, raw, outcome):
    return digest(canonical([previous, seq, command_id, raw, outcome]).encode('ascii'))


def dispatch(db, handlers, action, data):
    db.execute('SAVEPOINT business')
    try:
        if action not in handlers:
            raise Refused('unknown_action', action=action)
        handler = handlers[action]
        try:
            signature(handler).bind(db, **data)
        except TypeError as error:
            raise Refused('invalid_fields') from error
        result = handler(db, **data)
    except Refused as error:
        db.execute('ROLLBACK TO business')
        result = error.outcome
    db.execute('RELEASE business')
    return result


def execute(db, handlers, command, *, interrupt=None):
    command_id, action, data = command_parts(command)
    raw = canonical(command)
    with transaction(db, 'BEGIN IMMEDIATE'):
        old = db.execute('SELECT original, outcome FROM command_journal WHERE command_id=?',
                         (command_id,)).fetchone()
        if old:
            if old['original'] != raw:
                return {'status': 'command_conflict', 'id': command_id}
            return json.loads(old['outcome'])
        result = dispatch(db, handlers, action, data)
        last = db.execute('SELECT seq, link FROM command_journal ORDER BY seq DESC LIMIT 1').fetchone()
        seq, parent = (last['seq'] + 1, last['link']) if last else (1, GENESIS)
        outcome = canonical(result)
        db.execute('INSERT INTO command_journal VALUES (?,?,?,?,?)',
                   (seq, command_id, raw, outcome, link_hash(parent, seq, command_id, raw, outcome)))
        if interrupt is not None:
            interrupt()
        return result


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def snapshot(db):
    tables = db.execute("SELECT name FROM sqlite_schema WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' AND name <> 'command_journal' ORDER BY name")
    result = {}
    for (table,) in tables:
        rows = [dict(row) for row in db.execute(f'SELECT * FROM {quote(table)}')]
        result[table] = sorted(rows, key=canonical)
    return result


def read_snapshot(database):
    with closing(connect(database, readonly=True)) as db, transaction(db, 'BEGIN'):
        return snapshot(db)

