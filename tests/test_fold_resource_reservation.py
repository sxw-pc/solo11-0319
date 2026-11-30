from .calendar_case import CalendarCase

# Offset steps from 60 minutes to 0 so local 02:30 folds to UTC 01:30 and 02:30 on the change day.
ZONE = {'zone': 'Depot', 'revision': 1, 'begins': '2024-01-01T00:00:00Z', 'ends': '2024-12-31T00:00:00Z',
        'initial_offset': 60, 'changes': [{'at': '2024-11-03T02:00:00Z', 'offset': 0}]}
EARLY = '2024-11-03T01:30:00Z'
LATE = '2024-11-03T02:30:00Z'
BOTH = (EARLY, LATE)
DAY = '2024-11-03'


class ReservationCase(CalendarCase):
    def configure_depot(self, exceptions=None):
        self.status('zone_installed', 'civil.install', **ZONE)
        self.status('calendar_installed', 'recurrence.calendar', calendar='depot-days', revision=1,
                    weekdays=list(range(7)), exceptions=[] if exceptions is None else exceptions)
        self.schedule('flex', 'both')
        self.schedule('strict', 'early')

    def schedule(self, name, fold, effective=DAY, local_time='02:30:00', calendar='depot-days',
                 calendar_revision=1):
        self.status('schedule_open', 'recurrence.open', schedule=name, owner='planner', steward='clerk',
                    begins=effective)
        return self.status('rule_installed', 'recurrence.rule', schedule=name, actor='planner',
                           effective=effective, zone='Depot', zone_revision=1, calendar=calendar,
                           calendar_revision=calendar_revision, pattern='daily', step=1,
                           local_time=local_time, gap='skip', fold=fold)

    def resource(self, slots=BOTH, capacity=1, resource='bay'):
        return self.status('resource_installed', 'recurrence.resource', resource=resource,
                           capacity=capacity, slots=list(slots))

    def intent(self, schedule, effective=DAY, day=None):
        return {'schedule': schedule, 'day': day or effective, 'effective': effective}

    def reserve(self, batch, contract, intents, resource='bay', expected='reservations_recorded'):
        return self.status(expected, 'recurrence.reserve', actor='planner',
                           batch=batch, contract=contract, resource=resource, intents=intents)

    def report(self, batch):
        return self.status('reservation_report', 'recurrence.reservations', batch=batch)

    def plan(self, schedule, through=DAY, expected='planned', **data):
        return self.status(expected, 'recurrence.plan', actor='planner', schedule=schedule,
                           through=through, **data)

    def book(self, schedule, book='one', operator='duty'):
        return self.status('recovery_authorized', 'settlement.authorize', schedule=schedule, actor='clerk',
                           book=book, operator=operator, mode='replay-all', grace=0,
                           acknowledged='2024-11-01T00:00:00Z')

    def settle(self, schedule, through, observed, base='2024-11-01T00:00:00Z', batch='outage',
               book='one', actor='duty', expected='settled'):
        return self.status(expected, 'settlement.settle', schedule=schedule, book=book, actor=actor,
                           batch=batch, base=base, through=through, observed=observed)

    def settlements(self, batch):
        return [row for row in self.state()['settlements'] if row['batch'] == batch]

    def intent_row(self, batch, schedule):
        rows = [row for row in self.state()['reservation_intents']
                if row['batch'] == batch and row['schedule'] == schedule]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]


class SameBatchTests(ReservationCase):
    def test_joint_batch_gives_early_only_intent_the_early_slot(self):
        self.configure_depot()
        self.resource()
        result = self.reserve('fallback', 'firm', [self.intent('flex'), self.intent('strict')])
        self.assertEqual((result['reserved'], result['unreserved']), (2, 0))
        self.assertEqual(self.intent_row('fallback', 'strict')['branch'], 0)
        self.assertEqual(self.intent_row('fallback', 'strict')['slot'], EARLY)
        self.assertEqual(self.intent_row('fallback', 'flex')['branch'], 1)
        self.assertEqual(self.intent_row('fallback', 'flex')['slot'], LATE)

    def test_deferred_batch_keeps_both_candidates_open(self):
        self.configure_depot()
        self.resource()
        self.reserve('fallback', 'deferred', [self.intent('flex'), self.intent('strict')])
        states = {(row['schedule'], row['branch'], row['state'])
                  for row in self.state()['reservation_candidates']}
        self.assertEqual(states, {('flex', 0, 'open'), ('flex', 1, 'open'), ('strict', 0, 'open')})

    def test_capacity_two_admits_two_early_only_intents_at_one_instant(self):
        self.configure_depot()
        self.schedule('strict2', 'early')
        self.resource(capacity=2)
        result = self.reserve('pair', 'firm', [self.intent('strict'), self.intent('strict2')])
        self.assertEqual((result['reserved'], result['unreserved']), (2, 0))
        self.assertEqual({row['slot'] for row in self.report('pair')['intents']}, {EARLY})

    def test_three_intents_never_exceed_integer_capacity(self):
        self.configure_depot()
        self.schedule('strict2', 'early')
        self.schedule('flex2', 'both')
        self.resource()
        # Two slots at capacity one can serve two of the three intents, and joint matching must find
        # that pairing instead of seating the two flexible intents first and refusing the strict one.
        result = self.reserve('crowd', 'firm',
                              [self.intent('flex'), self.intent('strict'), self.intent('flex2')])
        self.assertEqual((result['reserved'], result['unreserved']), (2, 1))
        admitted = {row['schedule']: row for row in self.report('crowd')['intents']
                    if row['status'] == 'reserved'}
        self.assertEqual(admitted['strict']['branch'], 0)
        self.assertEqual(len({row['slot'] for row in admitted.values()}), 2)
        refused = [row for row in self.report('crowd')['intents'] if row['status'] == 'unreserved']
        self.assertEqual((refused[0]['reason'], refused[0]['slot']), ('capacity', None))

    def test_at_most_eight_intents_per_batch(self):
        self.configure_depot()
        self.resource()
        for number in range(1, 8):
            self.schedule(f'extra{number}', 'early', effective=f'2024-12-{number:02d}')
        self.schedule('extra8', 'early', effective='2024-12-08')
        intents = [self.intent(f'extra{number}', effective=f'2024-12-{number:02d}') for number in range(1, 9)]
        self.status('invalid_intents', 'recurrence.reserve', actor='planner', batch='nine',
                    contract='firm', resource='bay', intents=intents + [self.intent('flex')])

    def test_at_most_two_resources(self):
        self.configure_depot()
        self.resource()
        self.resource(resource='bay2')
        self.status('too_many_resources', 'recurrence.resource', resource='bay3', capacity=1, slots=list(BOTH))

    def test_plan_can_record_reservations_with_the_same_joint_accounting(self):
        self.configure_depot()
        self.resource()
        first = self.plan('flex', resource='bay', contract='firm', batch='planned',
                          intents=[{'day': DAY, 'effective': DAY}])
        self.assertEqual(first['reservation']['reserved'], 1)
        self.assertEqual(self.intent_row('planned', 'flex')['branch'], 0)
        self.plan('strict', resource='bay', contract='firm', batch='planned2',
                  intents=[{'day': DAY, 'effective': DAY}])
        # The flexible plan-level promise was fixed to the early slot, so the strict intent cannot
        # be delivered and is explicitly unreserved.
        self.assertEqual(self.intent_row('planned2', 'strict')['status'], 'unreserved')


class SequentialBatchTests(ReservationCase):
    def test_deferred_acceptance_keeps_a_place_and_later_serves_new_request(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        result = self.reserve('B', 'deferred', [self.intent('strict')])
        self.assertEqual((result['reserved'], result['unreserved']), (1, 0))
        # A deferred acceptance promises a candidate set, not a fixed instant.
        self.assertIsNone(self.intent_row('B', 'strict')['slot'])
        # A must now be settled on the late branch, leaving the early instant to B.
        self.book('flex')
        self.plan('flex')
        settled = self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        self.assertEqual([row['at_utc'] for row in settled['records']], [LATE])
        self.assertEqual((self.intent_row('A', 'flex')['branch'], self.intent_row('A', 'flex')['slot']),
                         (1, LATE))
        self.book('strict')
        self.plan('strict')
        fixed = self.settle('strict', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z',
                            batch='strict-outage')
        self.assertEqual([row['at_utc'] for row in fixed['records']], [EARLY])
        self.assertEqual((self.intent_row('B', 'strict')['branch'], self.intent_row('B', 'strict')['slot']),
                         (0, EARLY))
        self.verify()

    def test_firm_commitment_blocks_the_later_strict_request(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'firm', [self.intent('flex')])
        self.assertEqual((self.intent_row('A', 'flex')['branch'], self.intent_row('A', 'flex')['slot']),
                         (0, EARLY))
        result = self.reserve('B', 'firm', [self.intent('strict')])
        self.assertEqual((result['reserved'], result['unreserved']), (0, 1))
        refused = self.report('B')['intents'][0]
        self.assertEqual((refused['status'], refused['reason'], refused['slot']),
                         ('unreserved', 'capacity', None))
        # The earlier firm promise cannot be quietly moved to the late branch for the newcomer.
        self.assertEqual((self.intent_row('A', 'flex')['branch'], self.intent_row('A', 'flex')['slot']),
                         (0, EARLY))

    def test_settled_occupancy_survives_a_later_batch(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.book('flex')
        self.plan('flex')
        self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        self.assertEqual(self.intent_row('A', 'flex')['slot'], EARLY)
        # A is frozen on early; both instants are now spoken for at capacity one.
        result = self.reserve('B', 'firm', [self.intent('strict')])
        self.assertEqual((result['reserved'], result['unreserved']), (0, 1))
        self.assertEqual(self.report('B')['intents'][0]['reason'], 'capacity')
        # Raising capacity to two on a separate resource still admits the strict request.
        self.resource(resource='wide', capacity=2)
        result = self.reserve('C', 'firm', [self.intent('strict')], resource='wide')
        self.assertEqual(result['reserved'], 1)
        self.verify()

    def test_old_deferred_promise_is_not_sacrificed_for_a_new_batch(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.reserve('B', 'firm', [self.intent('strict')])
        # B took early; A keeps its promise by being fixed to late on settlement.
        self.book('flex')
        self.plan('flex')
        self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        self.assertEqual(self.intent_row('A', 'flex')['slot'], LATE)
        self.verify()


class RefusalTests(ReservationCase):
    def test_closed_day_records_explicit_unreserved_intent(self):
        self.configure_depot(exceptions=[{'day': DAY, 'effect': 'closed', 'reason': 'holiday'}])
        self.resource()
        result = self.reserve('closed', 'firm', [self.intent('flex')])
        self.assertEqual((result['reserved'], result['unreserved']), (0, 1))
        row = self.report('closed')['intents'][0]
        self.assertEqual((row['status'], row['reason']), ('unreserved', 'calendar_closed'))
        self.assertIsNone(row['slot'])
        self.assertEqual(self.state()['reservation_candidates'], [])

    def test_missing_zone_coverage_records_explicit_unreserved_intent(self):
        self.configure_depot()
        # Local 2024-12-31 00:30 would require an offset of at least 30 minutes beyond the edition's
        # last second, so the resolver cannot rule out an alternative candidate.
        self.schedule('edge', 'early', effective='2024-12-31')
        self.resource()
        result = self.reserve('edge', 'firm', [self.intent('edge', effective='2024-12-31',
                                                           day='2024-12-31')])
        self.assertEqual(result['unreserved'], 1)
        self.assertEqual(self.report('edge')['intents'][0]['reason'], 'outside_zone_coverage')

    def test_all_explicit_slots_full_yields_unreserved_without_extra_branch(self):
        self.configure_depot()
        self.resource(slots=(EARLY,))
        self.schedule('strict2', 'early')
        self.reserve('first', 'firm', [self.intent('strict')])
        result = self.reserve('late-only', 'firm', [self.intent('strict2')])
        self.assertEqual(result['unreserved'], 1)
        self.assertEqual(self.report('late-only')['intents'][0]['reason'], 'capacity')
        candidates = [row for row in self.state()['reservation_candidates'] if row['batch'] == 'late-only']
        self.assertEqual([(row['branch'], row['state']) for row in candidates], [(0, 'unreserved')])
        # fold=both still produced two plan occurrences; a resource only ever exposes explicit slots.
        self.plan('flex')
        self.assertEqual(len([row for row in self.state()['occurrences'] if row['schedule'] == 'flex']), 2)

    def test_rule_identity_is_fixed_by_the_intent(self):
        self.configure_depot()
        self.resource()
        self.plan('flex')
        self.schedule('late-rule', 'both', effective='2024-11-04')
        self.reserve('stale', 'firm', [self.intent('late-rule', day='2024-11-04', effective=DAY)],
                     expected='intent_rule_mismatch')
        self.assertEqual(self.state()['reservation_batches'], [])

    def test_plan_without_reservation_is_unchanged(self):
        self.configure_depot()
        self.plan('flex')
        self.assertEqual(self.state()['reservation_intents'], [])
        self.assertEqual(self.state()['reservation_batches'], [])


class SettlementFreezeTests(ReservationCase):
    def test_freeze_releases_only_the_other_branch_of_the_same_intent(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.book('flex')
        self.plan('flex')
        self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        states = {(row['branch'], row['state']) for row in self.state()['reservation_candidates']}
        self.assertEqual(states, {(0, 'settled'), (1, 'released')})
        self.assertEqual(self.intent_row('A', 'flex')['slot'], EARLY)
        self.assertEqual(len([row for row in self.state()['occurrences'] if row['schedule'] == 'flex']), 2)
        self.verify()

    def test_second_settlement_does_not_replay_the_released_branch(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.book('flex')
        self.plan('flex', through='2024-11-05')
        first = self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        self.assertEqual([row['at_utc'] for row in first['records']], [EARLY])
        second = self.settle('flex', '2024-11-05T03:00:00Z', '2024-11-05T04:00:00Z',
                             base='2024-11-03T03:00:00Z', batch='next')
        self.assertEqual([row['at_utc'] for row in second['records']],
                         ['2024-11-04T02:30:00Z', '2024-11-05T02:30:00Z'])
        self.verify()

    def test_unreserved_intent_never_settles(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'firm', [self.intent('flex')])
        self.reserve('B', 'firm', [self.intent('strict')], expected='reservations_recorded')
        self.assertEqual(self.intent_row('B', 'strict')['status'], 'unreserved')
        self.book('strict')
        self.plan('strict')
        settled = self.settle('strict', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        self.assertEqual(settled['records'], [])
        self.verify()

    def test_settlement_outside_the_reserved_window_leaves_the_promise_open(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.book('flex')
        self.plan('flex', through='2024-11-05')
        early = self.settle('flex', '2024-11-03T00:00:00Z', '2024-11-03T01:00:00Z', batch='before')
        self.assertEqual(early['records'], [])
        self.assertEqual(self.intent_row('A', 'flex')['status'], 'reserved')
        later = self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z',
                            base='2024-11-03T00:00:00Z', batch='during')
        self.assertEqual([row['at_utc'] for row in later['records']], [EARLY])
        self.verify()


class AuditTests(ReservationCase):
    def test_audit_rebuilds_reservation_state_and_freeze(self):
        self.configure_depot()
        self.resource()
        self.reserve('A', 'deferred', [self.intent('flex')])
        self.reserve('B', 'firm', [self.intent('strict')])
        self.book('flex')
        self.plan('flex')
        self.settle('flex', '2024-11-03T03:00:00Z', '2024-11-03T04:00:00Z')
        state = self.state()
        self.assertTrue(state['reservation_intents'])
        self.assertTrue(state['reservation_candidates'])
        result = self.verify()
        self.assertGreater(result['business_rows']['reservation_intents'], 0)
        self.assertGreater(result['business_rows']['reservation_candidates'], 0)
