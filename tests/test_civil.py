from datetime import datetime, timedelta

from .calendar_case import CalendarCase, ZONE


class CivilTests(CalendarCase):
    def test_forward_boundary_skip_and_shift_match_distinct_legal_instants(self):
        self.zone()
        self.assertEqual(self.civil('2024-03-10T01:59:59')['branches'][0]['at_utc'], '2024-03-10T06:59:59Z')
        self.assertEqual(self.civil('2024-03-10T02:00:00')['branches'],
                         [{'branch': 0, 'at_utc': None, 'cause': 'gap_skipped'}])
        self.assertEqual(self.civil('2024-03-10T02:30:00', gap='shift')['branches'],
                         [{'branch': 0, 'at_utc': '2024-03-10T07:30:00Z', 'cause': 'gap_shifted'}])
        self.assertEqual(self.civil('2024-03-10T03:00:00')['branches'][0]['at_utc'], '2024-03-10T07:00:00Z')
        self.verify()

    def test_fold_uses_stable_branch_identity_across_three_views(self):
        self.zone()
        branches = self.civil('2024-11-03T01:30:00')['branches']
        self.assertEqual([(row['branch'], row['at_utc']) for row in branches],
                         [(0, '2024-11-03T05:30:00Z'), (1, '2024-11-03T06:30:00Z')])
        self.assertEqual(self.civil('2024-11-03T01:30:00', fold='early')['branches'], branches[:1])
        self.assertEqual(self.civil('2024-11-03T01:30:00', fold='late')['branches'], branches[1:])
        self.assertEqual(len(self.civil('2024-11-03T02:00:00')['branches']), 1)
        self.verify()

    def test_non_hour_offset_jump_uses_the_actual_discontinuity(self):
        self.zone(initial_offset=330, changes=[{'at': '2024-04-01T03:00:00Z', 'offset': 360}])
        new = self.civil('2024-04-01T08:45:00', gap='shift')['branches'][0]
        self.assertEqual((new['at_utc'], new['cause']), ('2024-04-01T03:15:00Z', 'gap_shifted'))
        self.assertEqual(self.civil('2024-04-01T09:00:00')['branches'][0]['at_utc'], '2024-04-01T03:00:00Z')
        self.verify()

    def test_invalid_edition_is_atomic_and_coverage_is_explicit(self):
        self.status('invalid_transition_order', 'civil.install', **(ZONE | {'changes': ZONE['changes'][::-1]}))
        self.assertEqual(self.state()['zones'], [])
        self.assertEqual(self.state()['transitions'], [])
        self.zone()
        self.civil('2024-01-01T01:00:00', expected='outside_zone_coverage')
        self.civil('2024-11-03T01:30:00', revision=2, expected='unknown_zone_revision')
        self.assertEqual(len(self.state()['transitions']), 2)
        self.verify()

    def test_close_transitions_with_intersecting_local_windows_are_refused(self):
        changes = [{'at': '2024-04-01T03:00:00Z', 'offset': 60},
                   {'at': '2024-04-01T03:30:00Z', 'offset': 0}]
        self.status('overlapping_transition_windows', 'civil.install',
                    **(ZONE | {'initial_offset': 0, 'changes': changes}))
        self.assertEqual(self.state()['transitions'], [])
        self.verify()

    def test_fixed_offset_resolution_matches_minute_arithmetic(self):
        for edition, offset in enumerate((-840, -210, 0, 345, 840), 1):
            self.zone(revision=edition, initial_offset=offset, changes=[])
            label = datetime(2024, 2, 29, 12, 36, 30)
            result = self.civil(label.isoformat(), revision=edition)['branches']
            self.assertEqual(result[0]['at_utc'], (label - timedelta(minutes=offset)).isoformat() + 'Z')
        self.verify()

