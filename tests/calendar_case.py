import json

from .support import DiskCase, ROOT


DEMO = json.loads((ROOT / 'fixtures' / 'demo.json').read_text(encoding='utf-8'))
ZONE = DEMO[0]['data']
RULE = DEMO[7]['data']
BASE = '2024-11-01T00:00:00Z'


class CalendarCase(DiskCase):
    def zone(self, **changes):
        return self.status('zone_installed', 'civil.install', **(ZONE | changes))

    def civil(self, label, gap='skip', fold='both', expected='local_adjudicated', revision=1):
        return self.status(expected, 'civil.resolve', zone='Harbor', revision=revision,
                           label=label, gap=gap, fold=fold)

    def configure(self, **changes):
        self.zone()
        self.calendar()
        terms = RULE | changes
        self.status('schedule_open', 'recurrence.open', schedule='bell', owner='planner',
                    steward='clerk', begins=terms['effective'])
        self.status('rule_installed', 'recurrence.rule', **terms)

    def calendar(self, revision=1, weekdays=None, exceptions=None):
        return self.status('calendar_installed', 'recurrence.calendar', calendar='shops', revision=revision,
                           weekdays=list(range(7)) if weekdays is None else weekdays,
                           exceptions=[] if exceptions is None else exceptions)

    def plan(self, through, expected='planned'):
        return self.status(expected, 'recurrence.plan', actor='planner', schedule='bell', through=through)

    def authorize(self, mode='replay-all', grace=0, book='one', operator='duty', baseline=BASE):
        return self.status('recovery_authorized', 'settlement.authorize', schedule='bell', actor='clerk',
                           book=book, operator=operator, mode=mode, grace=grace, acknowledged=baseline)

    def settle(self, through, observed, expected='settled', base=BASE, batch='outage',
               book='one', actor='duty'):
        return self.status(expected, 'settlement.settle', schedule='bell', book=book, actor=actor,
                           batch=batch, base=base, through=through, observed=observed)

