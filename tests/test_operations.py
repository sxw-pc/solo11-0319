from .calendar_case import CalendarCase


class OperationsTests(CalendarCase):
    def status(self, expected, operation, **data):
        self.count += 1
        result = self.execute({"id": f"op-{self.count}", "action": operation, "data": data})
        self.assertEqual(result["status"], expected, result)
        return result

    def setup_action(self, ceiling=8):
        self.demo()
        self.status('action_defined', 'handoff.define', schedule='bell', actor='planner', action='restart', worker='exec', target='edge', units=3)
        self.status('allowance_granted', 'allowance.grant', action='restart', actor='clerk', version=1, ceiling=ceiling)
        self.status('service_registered', 'service.register', service='edge', inspector='observer')

    def offer(self, ticket='job', day='2024-11-02', branch=0, expected='handoff_offered'):
        return self.status(expected, 'handoff.offer', schedule='bell', book='replay', batch='outage', actor='continuity', day=day, branch=branch, action='restart', ticket=ticket)

    def test_complete_then_independent_restoration(self):
        self.setup_action()
        self.offer()
        self.status('handoff_started', 'handoff.begin', ticket='job', worker='exec', receipt='begin', at='2024-11-05T12:00:00Z')
        self.status('handoff_completed', 'handoff.finish', ticket='job', worker='exec', receipt='done', at='2024-11-05T12:01:00Z', outcome='success')
        self.status('service_observed', 'service.observe', service='edge', inspector='observer', receipt='up', at='2024-11-05T12:02:00Z', state='up', evidence='probe')
        self.status('restoration_attested', 'service.attest', service='edge', inspector='observer', ticket='job', receipt='restored', observation='up')
        self.verify()

    def test_budget_and_cross_book_duplicate_do_not_double_charge(self):
        self.setup_action(ceiling=3)
        self.offer()
        self.offer(ticket='duplicate', expected='effect_already_offered')
        self.offer(ticket='over', day='2024-11-03', expected='allowance_exhausted')
        balance=self.status('allowance_balance', 'allowance.balance', action='restart')
        self.assertEqual(balance['spent'], 3)
        self.assertEqual(len(self.state()['handoffs']), 1)
        self.verify()

    def test_unstarted_and_wrong_worker_never_complete(self):
        self.setup_action()
        self.offer()
        self.status('handoff_not_started', 'handoff.finish', ticket='job', worker='exec', receipt='done', at='2024-11-05T12:01:00Z', outcome='success')
        self.status('worker_required', 'handoff.begin', ticket='job', worker='impostor', receipt='bad', at='2024-11-05T12:00:00Z')
        self.assertEqual(self.state()['handoffs'][0]['state'], 'offered')
        self.verify()

    def test_failure_is_not_restoration_and_stale_observation_refused(self):
        self.setup_action()
        self.offer()
        self.status('handoff_started', 'handoff.begin', ticket='job', worker='exec', receipt='begin', at='2024-11-05T12:00:00Z')
        self.status('handoff_completed', 'handoff.finish', ticket='job', worker='exec', receipt='failed', at='2024-11-05T12:01:00Z', outcome='failed')
        self.status('service_observed', 'service.observe', service='edge', inspector='observer', receipt='up', at='2024-11-05T12:02:00Z', state='up', evidence='probe')
        self.status('successful_target_handoff_required', 'service.attest', service='edge', inspector='observer', ticket='job', receipt='restored', observation='up')
        self.status('service_observation_regressed', 'service.observe', service='edge', inspector='observer', receipt='old', at='2024-11-05T12:01:00Z', state='down', evidence='oldprobe')
        self.verify()
