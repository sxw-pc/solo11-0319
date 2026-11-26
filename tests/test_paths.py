from .calendar_case import CalendarCase, BASE, RULE


class VerticalTests(CalendarCase):
    def test_incomplete_horizon_recovers_to_distinct_authorized_missed_tick_books(self):
        prefix = self.run_fixture('recovery-prefix.json')
        self.assertEqual({row['id']: row['decision']['status'] for row in prefix}['coverage-hold'],
                         'coverage_incomplete')
        self.assertEqual(self.state()['settlements'], [])
        self.settle('2024-11-04T09:00:00Z', '2024-11-05T12:00:00Z', 'operator_required',
                    book='summary', actor='continuity')
        all_rows = self.settle('2024-11-04T09:00:00Z', '2024-11-05T12:00:00Z', book='replay',
                               actor='continuity')['records']
        latest = self.settle('2024-11-04T09:00:00Z', '2024-11-05T12:00:00Z', book='summary',
                             actor='summary-clerk')['records']
        self.assertEqual([(row['day'], row['branch']) for row in all_rows],
                         [('2024-11-02', 0), ('2024-11-03', 0), ('2024-11-03', 1)])
        self.assertEqual([row['action'] for row in all_rows], ['replay_tick'] * 3)
        self.assertEqual([row['action'] for row in latest], ['coalesced_tick', 'coalesced_tick', 'replay_tick'])
        self.assertEqual(len(self.state()['settlements']), 6)
        self.assertTrue(any(row['cause'] == 'calendar_closed:service-day' for row in self.state()['occurrences']))
        self.verify()

    def test_fold_settlement_recovers_after_process_exits_before_commit(self):
        self.configure()
        self.plan('2024-11-05')
        self.authorize()
        endpoint = '2024-11-03T06:30:00Z'
        cmd = self.command('settlement.settle', schedule='bell', actor='duty', book='one',
                           batch='outage', base=BASE, through=endpoint, observed=endpoint)
        before = self.state()
        self.crash(cmd)
        self.assertEqual(self.state(), before)
        decided = self.execute(cmd)
        self.assertEqual(self.execute(cmd), decided)
        self.assertEqual([row['action'] for row in decided['records']], ['replay_tick', 'replay_tick', 'current_tick'])
        recovered = self.status('settlement_recovered', 'settlement.report', schedule='bell', book='one',
                                actor='duty', batch='outage')
        self.assertEqual(recovered['records'], decided['records'])
        self.assertEqual(self.state()['recovery_books'][0]['acknowledged_through'], endpoint)
        self.verify()

    def test_gap_void_and_shifted_tick_remain_distinct_across_rule_revisions(self):
        self.configure(effective='2024-03-10', local_time='02:30:00', gap='skip')
        self.authorize(baseline='2024-03-09T00:00:00Z')
        self.plan('2024-03-10')
        self.status('plan_frozen', 'recurrence.rule', **(self.rule_terms('2024-03-10', 'shift')))
        self.zone(revision=2, initial_offset=-240,
                  changes=[{'at': '2024-03-12T06:00:00Z', 'offset': -180}])
        revised = self.rule_terms('2024-03-11', 'shift') | {'zone_revision': 2}
        self.status('rule_installed', 'recurrence.rule', **revised)
        self.plan('2024-03-13')
        settled = self.settle('2024-03-12T08:00:00Z', '2024-03-12T08:00:00Z', base='2024-03-09T00:00:00Z')
        self.assertEqual([row['at_utc'] for row in settled['records']],
                         ['2024-03-11T06:30:00Z', '2024-03-12T06:30:00Z'])
        rows = {row['day']: row for row in self.state()['occurrences']}
        self.assertIsNone(rows['2024-03-10']['at_utc'])
        self.assertEqual(rows['2024-03-10']['cause'], 'gap_skipped')
        self.assertEqual(rows['2024-03-11']['effective'], '2024-03-11')
        self.assertEqual(rows['2024-03-12']['cause'], 'gap_shifted')
        self.verify()

    def rule_terms(self, effective, gap):
        return RULE | {'effective': effective, 'local_time': '02:30:00', 'gap': gap}

    def test_exclusive_resume_cursor_does_not_replay_a_previous_boundary_tick(self):
        self.configure()
        self.plan('2024-11-05')
        self.authorize(mode='drop-missed', grace=3600)
        boundary = '2024-11-03T05:30:00Z'
        first = self.settle(boundary, '2024-11-03T06:30:00Z')
        self.assertEqual([row['action'] for row in first['records']], ['expired_tick', 'current_tick'])
        through = '2024-11-03T07:00:00Z'
        self.settle(through, through, 'settlement_base_conflict', batch='later')
        second = self.settle(through, through, base=boundary, batch='later')
        self.assertEqual([(row['branch'], row['action']) for row in second['records']], [(1, 'current_tick')])
        self.assertEqual(len(self.state()['settlements']), 3)
        self.verify()
