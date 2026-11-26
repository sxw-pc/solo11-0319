from contextlib import closing
import json
import sqlite3

from civilbench.input import canonical
from civilbench.store import GENESIS, link_hash
from .support import DiskCase


class IntegrityTests(DiskCase):
    def test_rebuild_does_not_modify_original(self):
        decisions = self.demo()
        first = self.database.read_bytes()
        state = self.state()
        result = self.json_cli('audit')
        self.assertEqual(len(decisions), result['commands'])
        self.assertTrue(result['business_rows']['settlements'])
        self.assertEqual(first, self.database.read_bytes())
        self.assertEqual(state, self.state())
        self.assertEqual(self.demo(), decisions)
        self.assertEqual(self.state(), state)

    def test_deleted_materialized_row_detected_by_cli(self):
        self.demo()
        damaged = self.copy()
        self.mutate(damaged, 'DELETE FROM settlements')
        result = self.json_cli('audit', database=damaged, exit_code=2)
        self.assertFalse(result['verified'])
        table = next(row for row in result['differences'] if row.get('table') == 'settlements')
        self.assertEqual(table['actual_rows'], 0)
        self.assertGreater(table['rebuilt_rows'], 0)
        self.verify()

    def test_changed_original_command_detected_even_if_new_input_is_valid_json(self):
        self.demo()
        damaged = self.copy()
        self.mutate(damaged, "UPDATE command_journal SET original=json_set(original,'$.action','obsolete.op') WHERE seq=1")
        result = self.json_cli('audit', database=damaged, exit_code=2)
        self.assertFalse(result['verified'])
        kinds = {row['kind'] for row in result['differences']}
        self.assertIn('journal_link_mismatch', kinds)
        self.assertIn('decision_mismatch', kinds)
        self.verify()

    def test_changed_outcome_detected_after_relinking_chain(self):
        self.demo()
        damaged = self.copy()
        with closing(sqlite3.connect(damaged)) as db, db:
            rows = db.execute('SELECT seq,command_id,original,outcome FROM command_journal ORDER BY seq').fetchall()
            parent = GENESIS
            for seq, command_id, original, outcome in rows:
                if seq == 2:
                    outcome = canonical({'status': 'fabricated'})
                parent = link_hash(parent, seq, command_id, original, outcome)
                db.execute('UPDATE command_journal SET outcome=?,link=? WHERE seq=?', (outcome, parent, seq))
        result = self.json_cli('audit', database=damaged, exit_code=2)
        self.assertEqual(result['differences'], [{'kind': 'decision_mismatch', 'seq': 2}])

    def test_command_identity_collision_does_not_overwrite_original(self):
        self.demo()
        with closing(sqlite3.connect(self.database)) as db:
            raw, = db.execute('SELECT original FROM command_journal WHERE seq=1').fetchone()
        original = json.loads(raw)
        decision = self.execute(original)
        conflict = self.execute(dict(original, action='obsolete.op'))
        self.assertEqual(conflict, {'status': 'command_conflict', 'id': original['id']})
        self.assertEqual(self.execute(original), decision)
        self.verify()

