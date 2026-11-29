from .calendar_case import CalendarCase, RULE


class RecurrenceTests(CalendarCase):
    def test_calendar_revisions_apply_only_at_unplanned_effective_boundary(self):
        self.configure()
        self.plan('2024-11-03')
        self.calendar(revision=2, weekdays=[], exceptions=[{'day': '2024-11-05', 'effect': 'open', 'reason': 'override'}])
        new = RULE | {'effective': '2024-11-03', 'calendar_revision': 2}
        self.status('plan_frozen', 'recurrence.rule', **new)
        self.status('rule_installed', 'recurrence.rule', **(new | {'effective': '2024-11-04'}))
        self.assertEqual(self.plan('2024-11-05')['voids'], 1)
        rows = {(row['day'], row['branch']): row for row in self.state()['occurrences']}
        self.assertEqual(rows[('2024-11-03', 1)]['cause'], 'fold_late')
        self.assertEqual(rows[('2024-11-04', 0)]['cause'], 'calendar_closed:weekday')
        self.assertEqual(rows[('2024-11-05', 0)]['at_utc'], '2024-11-05T06:30:00Z')
        self.verify()

    def test_monthly_day_31_skips_absent_dates_and_does_not_roll_into_next_month(self):
        self.configure(effective='2024-01-31', pattern='monthly', month_day=31)
        self.assertEqual(self.plan('2024-05-31')['rows'], 3)
        self.assertEqual(sorted(row['day'] for row in self.state()['occurrences']),
                         ['2024-01-31', '2024-03-31', '2024-05-31'])
        self.verify()

    def test_weekly_rule_is_anchored_to_effective_local_date(self):
        self.configure(pattern='weekly', step=2)
        self.plan('2024-12-01')
        self.assertEqual(sorted(row['day'] for row in self.state()['occurrences']),
                         ['2024-11-02', '2024-11-16', '2024-11-30'])
        self.verify()

    def test_incomplete_zone_coverage_rolls_back_prior_days_in_same_plan(self):
        self.configure(effective='2024-12-29', local_time='23:30:00')
        self.plan('2025-01-01', expected='outside_zone_coverage')
        self.assertIsNone(self.state()['schedules'][0]['planned_through'])
        self.assertEqual(self.state()['occurrences'], [])
        self.assertEqual(self.plan('2024-12-31')['rows'], 3)
        self.verify()

    def test_duplicate_calendar_exceptions_leave_no_revision(self):
        dates = [{'day': '2024-11-04', 'effect': value, 'reason': 'maintenance'} for value in ('open', 'closed')]
        self.status('duplicate_exception', 'recurrence.calendar', calendar='shops', revision=2,
                    weekdays=[], exceptions=dates)
        self.assertEqual(self.state()['calendars'], [])
        self.assertEqual(self.state()['calendar_exceptions'], [])
        self.verify()

