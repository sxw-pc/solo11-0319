from .support import DiskCase


ZERO_ZONE = {'zone': 'Flat', 'revision': 1,
             'begins': '2026-12-01T00:00:00Z', 'ends': '2029-01-02T00:00:00Z',
             'initial_offset': 0, 'changes': []}
FOLD_ZONE = {'zone': 'Foldtown', 'revision': 1,
             'begins': '2026-12-01T00:00:00Z', 'ends': '2029-01-02T00:00:00Z',
             'initial_offset': 0,
             'changes': [{'at': '2027-01-11T06:00:00Z', 'offset': -60}]}


class CertifiedEmptyHorizonCase(DiskCase):
    def install_zone(self, zone=ZERO_ZONE):
        return self.status('zone_installed', 'civil.install', **zone)

    def install_calendar(self):
        return self.status('calendar_installed', 'recurrence.calendar', calendar='shops',
                           revision=1, weekdays=list(range(7)), exceptions=[])

    def open(self, schedule='duty-bell', edit_contract=None):
        data = {'schedule': schedule, 'owner': 'planner', 'steward': 'clerk', 'begins': '2027-01-01'}
        if edit_contract is not None:
            data['edit_contract'] = edit_contract
        result = self.status('schedule_open', 'recurrence.open', **data)
        if edit_contract is not None:
            self.assertEqual(result['edit_contract'], edit_contract)
        return result

    def rule(self, effective='2027-01-01', local_time='18:00:00', fold='both',
             zone='Flat', zone_revision=1, gap='skip'):
        return {'schedule': 'duty-bell', 'actor': 'planner', 'effective': effective,
                'zone': zone, 'zone_revision': zone_revision, 'calendar': 'shops',
                'calendar_revision': 1, 'pattern': 'daily', 'step': 1,
                'local_time': local_time, 'gap': gap, 'fold': fold}

    def add_rule(self, effective, local_time, expected='rule_installed', fold='both', **changes):
        return self.status(expected, 'recurrence.rule',
                           **(self.rule(effective=effective, local_time=local_time, fold=fold) | changes))

    def configure(self, edit_contract=None, fold_zone=False, install_default_rule=True):
        self.install_zone(FOLD_ZONE if fold_zone else ZERO_ZONE)
        self.install_calendar()
        self.open(edit_contract=edit_contract)
        if install_default_rule:
            self.status('rule_installed', 'recurrence.rule',
                        **(self.rule(zone='Foldtown') if fold_zone else self.rule()))

    def authorize(self, book, operator):
        return self.status('recovery_authorized', 'settlement.authorize', schedule='duty-bell',
                           actor='clerk', book=book, operator=operator, mode='replay-all',
                           grace=0, acknowledged='2026-12-31T00:00:00Z')

    def settle(self, through, *, certify, book='duty-one', operator='op-a', batch='b1',
               base='2026-12-31T00:00:00Z', expected='settled'):
        return self.status(expected, 'settlement.settle', schedule='duty-bell', book=book,
                           actor=operator, batch=batch, base=base, through=through,
                           observed=through, certify=certify)

    def certificates(self, schedule='duty-bell'):
        return self.state()['empty_horizon_certificates']

    def certificate_branches(self, schedule='duty-bell'):
        return self.state()['empty_horizon_branches']

    def books(self):
        return {row['book']: row for row in self.state()['recovery_books']}


class LegalEarlySettlementTests(CertifiedEmptyHorizonCase):
    def test_certificate_lets_unplanned_morning_window_settle_ahead_of_first_evening_trigger(self):
        self.configure()
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')

        # Without the explicit proof the conservative 14-hour gate still holds.
        self.settle('2027-01-11T06:00:00Z', certify=False,
                    expected='coverage_incomplete')

        decided = self.settle('2027-01-11T06:00:00Z', certify=True)
        self.assertEqual(decided['empty_horizon'],
                         {'first_day': '2027-01-11', 'last_day': '2027-01-11',
                          'days_scanned': 1,
                          'evidence_digest': decided['empty_horizon']['evidence_digest']})
        self.assertEqual(len(decided['empty_horizon']['evidence_digest']), 64)
        # The ten materialized ticks (Jan 1 .. Jan 10, 18:00Z) settle, nothing
        # is fabricated for the unplanned date.
        self.assertEqual([row['day'] for row in decided['records']],
                         [f'2027-01-{day:02d}' for day in range(1, 11)])
        self.assertTrue(all(row['at_utc'].endswith('18:00:00Z') for row in decided['records']))
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-11T06:00:00Z')

        certs = self.certificates()
        self.assertEqual(len(certs), 1)
        cert = certs[0]
        self.assertEqual((cert['kind'], cert['seq'], cert['first_day'], cert['last_day'],
                          cert['through'], cert['base'], cert['rule_count']),
                         ('settlement', 1, '2027-01-11', '2027-01-11',
                          '2027-01-11T06:00:00Z', '2026-12-31T00:00:00Z', 1))
        scanned = self.certificate_branches()
        self.assertEqual(len(scanned), 1)
        branch = scanned[0]
        self.assertEqual((branch['day'], branch['at_utc'], branch['disposition'], branch['cause']),
                         ('2027-01-11', '2027-01-11T18:00:00Z', 'after_window', 'unique'))

        # Retry reenacts the retained decision and keeps the single certificate:
        # the new-rule tables must not be re-read into the old batch.
        retry = self.settle('2027-01-11T06:00:00Z', certify=True, expected='settlement_recovered')
        self.assertEqual(retry['records'], decided['records'])
        self.assertEqual(retry['empty_horizon'], decided['empty_horizon'])
        self.assertEqual(len(self.certificates()), 1)
        self.verify()


class RuleAppendProtectionTests(CertifiedEmptyHorizonCase):
    def test_frozen_contract_rejects_even_safe_edits_and_blocks_backfilled_triggers(self):
        self.configure(edit_contract='frozen')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')
        self.settle('2027-01-11T06:00:00Z', certify=True)

        # Frozen dates are committed: a future-evening rule that cannot intrude
        # is still refused to honour the date freeze promise.
        self.add_rule('2027-01-11', '20:00:00', expected='certified_horizon_frozen')

        refused = self.add_rule('2027-01-11', '05:00:00', expected='certified_horizon_frozen')
        self.assertEqual(refused['frozen_through'], '2027-01-11')
        self.assertEqual(len(self.state()['rules']), 1)
        # The settled cursor and its records are untouched.
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-11T06:00:00Z')
        self.verify()

    def test_editable_contract_reproves_safe_edits_but_refuses_intruding_triggers(self):
        self.configure(edit_contract='editable')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')
        settled = self.settle('2027-01-11T06:00:00Z', certify=True)
        original_digest = settled['empty_horizon']['evidence_digest']

        # An evening rule on Jan 12 stays after every settled UTC end; the open
        # horizon is re-proven and retained with the install.
        self.add_rule('2027-01-12', '20:00:00')
        certs = self.certificates()
        self.assertEqual(len(certs), 2)
        reproof = next(row for row in certs if row['kind'] == 'reproof')
        self.assertEqual((reproof['seq'], reproof['rule_count'], reproof['first_day'],
                          reproof['last_day']), (2, 2, '2027-01-11', '2027-01-11'))
        reproof_branches = [row for row in self.certificate_branches() if row['seq'] == 2]
        # Jan 11 remains governed by the original 18:00 rule; the candidate
        # starts Jan 12, which is outside this re-proven horizon.
        self.assertEqual(sorted(row['at_utc'] for row in reproof_branches),
                         ['2027-01-11T18:00:00Z'])
        self.assertTrue(all(row['disposition'] == 'after_window' for row in reproof_branches))
        # The original proof row remains the retained basis for the settled
        # batch; its stored branch evidence is never rewritten.
        original_cert = next(row for row in self.certificates() if row['kind'] == 'settlement')
        self.assertEqual(original_cert['evidence_digest'], original_digest)
        original_branches = [row for row in self.certificate_branches() if row['seq'] == 1]
        self.assertEqual(sorted(row['at_utc'] for row in original_branches),
                         ['2027-01-11T18:00:00Z'])
        self.assertNotEqual(reproof['evidence_digest'], original_digest)
        self.assertEqual(len(self.state()['rules']), 2)
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-11T06:00:00Z')
        self.verify()

    def test_editable_contract_refuses_an_early_trigger_on_a_proven_date(self):
        self.configure(edit_contract='editable')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')
        # A full-morning settlement is blocked by the Jan 11 18:00Z trigger; the
        # refusal proves the certificate check actually fires.
        self.settle('2027-01-12T06:00:00Z', certify=True,
                    expected='horizon_contains_trigger')

        # Clear the Jan 11 morning, materialize Jan 11, then reach the Jan 12
        # morning with that date proven empty.
        first = self.settle('2027-01-11T06:00:00Z', certify=True)
        self.assertEqual(first['empty_horizon']['last_day'], '2027-01-11')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-11')
        second = self.settle('2027-01-12T06:00:00Z', certify=True, batch='b2',
                             base='2027-01-11T06:00:00Z')
        self.assertEqual(second['empty_horizon']['first_day'], '2027-01-12')

        # A 05:00 rule on Jan 12 would backfill a trigger into the settled
        # UTC window: refused, rolled back, cursor and proof left untouched.
        refused = self.add_rule('2027-01-12', '05:00:00',
                                expected='rule_intrudes_settled_horizon')
        self.assertEqual(refused['book'], 'duty-one')
        self.assertEqual(refused['day'], '2027-01-12')
        self.assertEqual(refused['at_utc'], '2027-01-12T05:00:00Z')
        self.assertEqual(len(self.state()['rules']), 1)
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-12T06:00:00Z')
        self.verify()


class FoldBranchTests(CertifiedEmptyHorizonCase):
    def install_fold_rule(self, fold):
        return self.status('rule_installed', 'recurrence.rule',
                           **self.rule(local_time='05:30:00', fold=fold, zone='Foldtown'))

    def test_fold_late_branch_inside_window_is_not_hidden_by_early_resolution(self):
        # The fold happens at 06:00Z: local 05:30 resolves to 05:30Z (early)
        # and 06:30Z (late).
        self.configure(edit_contract='editable', fold_zone=True, install_default_rule=False)
        self.install_fold_rule('both')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')

        # End 05:00Z precedes both legal instants: the proof succeeds only after
        # enumerating every branch, and keeps both rather than the earliest one.
        early = self.settle('2027-01-11T05:00:00Z', certify=True)
        self.assertEqual(early['empty_horizon']['last_day'], '2027-01-11')
        branches = sorted((row['branch'], row['at_utc'], row['disposition'], row['cause'])
                          for row in self.certificate_branches())
        self.assertEqual(branches,
                         [(0, '2027-01-11T05:30:00Z', 'after_window', 'fold_early'),
                          (1, '2027-01-11T06:30:00Z', 'after_window', 'fold_late')])

        # A second book with an end between the instants must be refused: the
        # early branch is inside even though the late one is still beyond it.
        self.authorize('duty-two', 'op-b')
        refused = self.settle('2027-01-11T06:00:00Z', certify=True, book='duty-two',
                              operator='op-b', batch='b2', base='2026-12-31T00:00:00Z',
                              expected='horizon_contains_trigger')
        self.assertEqual((refused['day'], refused['at_utc']),
                         ('2027-01-11', '2027-01-11T05:30:00Z'))
        self.assertEqual(len([c for c in self.certificates() if c['book'] == 'duty-two']), 0)
        self.assertEqual(self.books()['duty-two']['acknowledged_through'], '2026-12-31T00:00:00Z')

    def test_late_only_rule_still_caught_when_its_materialized_branch_is_outside(self):
        # With fold='late' the occurrence row materializes at 06:30Z, but the
        # suppressed early instant 05:30Z is still a legal branch of that label.
        self.configure(edit_contract='editable', fold_zone=True, install_default_rule=False)
        self.install_fold_rule('late')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        # Jan 10 precedes the transition and resolves uniquely as branch 0;
        # nothing about Jan 11 has been materialized yet.
        self.assertTrue(all(row['day'] != '2027-01-11' for row in self.state()['occurrences']))
        self.authorize('duty-one', 'op-a')
        refused = self.settle('2027-01-11T06:00:00Z', certify=True,
                              expected='horizon_contains_trigger')
        self.assertEqual(refused['at_utc'], '2027-01-11T05:30:00Z')
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2026-12-31T00:00:00Z')
        self.assertEqual(self.state()['settlements'], [])
        self.verify()


class MultiLedgerProtectionTests(CertifiedEmptyHorizonCase):
    def test_each_cursor_advances_alone_and_protects_every_book_horizon(self):
        self.configure(edit_contract='editable')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')
        self.authorize('duty-two', 'op-b')
        self.authorize('duty-three', 'op-c')
        self.assertEqual(len(self.books()), 3)

        # A fourth book exceeds the declared ledger limit.
        self.status('operator_book_limit', 'settlement.authorize', schedule='duty-bell',
                    actor='clerk', book='duty-four', operator='op-d', mode='replay-all',
                    grace=0, acknowledged='2026-12-31T00:00:00Z')

        # Both books settle while the shared plan cursor still ends at Jan 10,
        # so each certificate proves the same unplanned date over its own span.
        first = self.settle('2027-01-11T06:00:00Z', certify=True)
        self.assertEqual(len(first['records']), 10)
        self.assertEqual(first['empty_horizon']['last_day'], '2027-01-11')
        second = self.settle('2027-01-11T12:00:00Z', certify=True, book='duty-two',
                             operator='op-b', batch='b2')
        self.assertEqual(second['empty_horizon']['last_day'], '2027-01-11')
        self.assertEqual(len(second['records']), 10)
        self.assertEqual(self.books()['duty-three']['acknowledged_through'], '2026-12-31T00:00:00Z')

        # Book one then materializes Jan 11 and reaches the Jan 12 morning in a
        # second batch, deepening only its own cursor and proving Jan 12 empty.
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-11')
        deeper = self.settle('2027-01-12T06:00:00Z', certify=True, batch='b2',
                             base='2027-01-11T06:00:00Z')
        self.assertEqual(deeper['empty_horizon'], {
            'first_day': '2027-01-12', 'last_day': '2027-01-12',
            'days_scanned': 1, 'evidence_digest': deeper['empty_horizon']['evidence_digest']})
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-12T06:00:00Z')
        self.assertEqual(self.books()['duty-two']['acknowledged_through'], '2027-01-11T12:00:00Z')

        # A 05:00 rule starting Jan 12 is outside book two's Jan 11 horizon but
        # intrudes on book one's Jan 12 06:00Z window: the install must protect
        # every book, not just the shallowest cursor, and name the harmed book.
        refused = self.add_rule('2027-01-12', '05:00:00',
                                expected='rule_intrudes_settled_horizon')
        self.assertEqual(refused['book'], 'duty-one')
        self.assertEqual(refused['day'], '2027-01-12')
        self.assertEqual(refused['at_utc'], '2027-01-12T05:00:00Z')
        self.assertEqual(len(self.state()['rules']), 1)

        # The refused attempt changed no operator's records and moved no cursor.
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-12T06:00:00Z')
        self.assertEqual(self.books()['duty-two']['acknowledged_through'], '2027-01-11T12:00:00Z')
        self.assertEqual(self.books()['duty-three']['acknowledged_through'], '2026-12-31T00:00:00Z')

        # A 20:00 rule stays outside every settled UTC window and is accepted,
        # with one reproof certificate per already-settled book.
        self.add_rule('2027-01-12', '20:00:00')
        reproofs = [row for row in self.certificates() if row['kind'] == 'reproof']
        self.assertEqual(sorted(row['book'] for row in reproofs), ['duty-one', 'duty-two'])
        self.assertEqual(len(self.state()['rules']), 2)
        self.verify()


class ScopeLimitTests(CertifiedEmptyHorizonCase):
    def test_three_future_rule_segments_and_366_day_proof_span_are_enforced(self):
        self.configure(edit_contract='editable')
        self.status('planned', 'recurrence.plan', schedule='duty-bell', actor='planner',
                    through='2027-01-10')
        self.authorize('duty-one', 'op-a')
        self.settle('2027-01-11T06:00:00Z', certify=True)
        # The original rule is inside the planned prefix, so three future
        # segments remain available.
        for index, effective in enumerate(('2027-01-12', '2027-01-13', '2027-01-14')):
            self.add_rule(effective, '20:00:00')
        self.assertEqual(len(self.state()['rules']), 4)
        self.add_rule('2027-01-15', '20:00:00', expected='future_rule_limit')
        self.assertEqual(len(self.state()['rules']), 4)

        # A proof cannot span more than 366 unplanned local dates.
        far = self.settle('2028-01-13T00:00:00Z', certify=True, batch='far',
                          base='2027-01-11T06:00:00Z', expected='proof_span_invalid')
        self.assertEqual(far['status'], 'proof_span_invalid')
        self.assertEqual(self.books()['duty-one']['acknowledged_through'], '2027-01-11T06:00:00Z')
        self.verify()
