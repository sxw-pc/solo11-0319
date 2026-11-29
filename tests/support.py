from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from civilbench import HANDLERS
from civilbench.audit import audit
from civilbench.store import connect, execute, read_snapshot


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = 'civilbench'


class DiskCase(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.database = self.root / 'ledger.sqlite'
        self.count = 0

    def command(self, action, **data):
        self.count += 1
        return {'id': f'test-{self.count}', 'action': action, 'data': data}

    def apply(self, action, **data):
        return self.execute(self.command(action, **data))

    def execute(self, command, *, interrupt=None):
        with closing(connect(self.database)) as db:
            return execute(db, HANDLERS, command, interrupt=interrupt)

    def status(self, expected, action, **data):
        result = self.apply(action, **data)
        self.assertEqual(result['status'], expected, result)
        return result

    def state(self):
        return read_snapshot(self.database)

    def verify(self):
        result = audit(self.database, HANDLERS)
        self.assertTrue(result['verified'], result)
        self.assertEqual(result['differences'], [])
        return result

    def cli(self, *args, database=None):
        return subprocess.run([sys.executable, '-B', '-m', PACKAGE, '--db',
                               str(database or self.database), *args], cwd=ROOT,
                              text=True, encoding='utf-8', capture_output=True, check=False)

    def json_cli(self, *args, database=None, exit_code=0):
        result = self.cli(*args, database=database)
        self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def demo(self):
        return self.json_cli('demo')

    def copy(self, name='copy.sqlite'):
        copy = self.root / name
        with closing(sqlite3.connect(self.database)) as original, closing(sqlite3.connect(copy)) as clone:
            original.backup(clone)
        return copy

    def mutate(self, path, sql, args=()):
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(sql, args)

    def run_fixture(self, name):
        return self.json_cli('scenario', str(ROOT / 'fixtures' / name))

    def crash(self, command):
        script = (
            'import json, os, sys; from civilbench import HANDLERS; '
            'from civilbench.store import connect, execute; '
            'execute(connect(sys.argv[1]), HANDLERS, json.loads(sys.argv[2]), '
            'interrupt=lambda: os._exit(41))'
        )
        run = subprocess.run([sys.executable, '-B', '-c', script, str(self.database),
                              json.dumps(command)], cwd=ROOT, capture_output=True)
        self.assertEqual(run.returncode, 41, run.stderr)

