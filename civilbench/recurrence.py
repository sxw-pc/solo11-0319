from datetime import datetime, timedelta
import json

from .civil import FOLDS, GAPS, periods, resolve, zone_record
from .input import canonical, choice, identity, integer, one, require
from .labels import clock, day


PATTERNS = ('daily', 'weekly', 'monthly')


def calendar_record(db, calendar, revision):
    identity(calendar)
    integer(revision, 1)
    return one(db, 'SELECT * FROM calendars WHERE calendar=? AND revision=?', (calendar, revision),
               'unknown_calendar_revision')


def install_calendar(db, calendar, revision, weekdays, exceptions):
    identity(calendar)
    integer(revision, 1)
    require(isinstance(weekdays, list) and len(weekdays) <= 7, 'invalid_weekdays')
    for weekday in weekdays:
        integer(weekday, 0, 6)
    require(len(set(weekdays)) == len(weekdays), 'duplicate_weekday')
    require(isinstance(exceptions, list) and len(exceptions) <= 4096, 'invalid_exceptions')
    rows, seen = [], set()
    for item in exceptions:
        require(isinstance(item, dict) and set(item) == {'day', 'effect', 'reason'}, 'invalid_exception')
        date = day(item['day'])
        require(date not in seen, 'duplicate_exception')
        seen.add(date)
        effect = choice(item['effect'], ('open', 'closed'))
        reason = identity(item['reason'])
        rows.append((calendar, revision, item['day'], effect, reason))
    require(not db.execute('SELECT 1 FROM calendars WHERE calendar=? AND revision=?', (calendar, revision)).fetchone(),
            'calendar_revision_exists')
    db.execute('INSERT INTO calendars VALUES (?,?,?)', (calendar, revision, canonical(sorted(weekdays))))
    db.executemany('INSERT INTO calendar_exceptions VALUES (?,?,?,?,?)', rows)
    return {'status': 'calendar_installed', 'revision': revision, 'exceptions': len(rows)}


def schedule_record(db, schedule):
    identity(schedule)
    return one(db, 'SELECT * FROM schedules WHERE schedule=?', (schedule,), 'unknown_schedule')


def open_schedule(db, schedule, owner, steward, begins):
    for value in (schedule, owner, steward):
        identity(value)
    day(begins)
    require(owner != steward, 'independent_steward_required')
    require(not db.execute('SELECT 1 FROM schedules WHERE schedule=?', (schedule,)).fetchone(), 'schedule_exists')
    db.execute('INSERT INTO schedules VALUES (?,?,?,?,NULL)', (schedule, owner, steward, begins))
    return {'status': 'schedule_open', 'begins': begins}


def install_rule(db, schedule, actor, effective, zone, zone_revision, calendar, calendar_revision,
                 pattern, step, local_time, gap, fold, month_day=None):
    spec = schedule_record(db, schedule)
    require(actor == spec['owner'], 'owner_required')
    day(effective)
    require(effective >= spec['begins'], 'before_schedule_start')
    require(spec['planned_through'] is None or effective > spec['planned_through'], 'plan_frozen')
    prior, = db.execute('SELECT max(effective) FROM rules WHERE schedule=?', (schedule,)).fetchone()
    require(effective == spec['begins'] if prior is None else effective > prior, 'rules_must_append')
    zone_record(db, zone, zone_revision)
    calendar_record(db, calendar, calendar_revision)
    choice(pattern, PATTERNS)
    integer(step, 1, 366)
    clock(local_time)
    choice(gap, GAPS)
    choice(fold, FOLDS)
    if pattern == 'monthly':
        integer(month_day, 1, 31)
    else:
        require(month_day is None, 'unexpected_month_day')
    db.execute('INSERT INTO rules VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (schedule, effective, zone, zone_revision, calendar, calendar_revision,
                pattern, step, month_day, local_time, gap, fold,))
    return {'status': 'rule_installed', 'effective': effective}


def matches(rule, current, anchor):
    difference = (current - anchor).days
    if rule['pattern'] == 'daily':
        return difference % rule['step'] == 0
    if rule['pattern'] == 'weekly':
        return difference % (rule['step'] * 7) == 0
    months = (current.year - anchor.year) * 12 + current.month - anchor.month
    return months % rule['step'] == 0 and current.day == rule['month_day']


def planning_terms(db, rule):
    zone = zone_record(db, rule['zone'], rule['zone_revision'])
    calendar = calendar_record(db, rule['calendar'], rule['calendar_revision'])
    exceptions = {row['day']: row for row in db.execute(
        'SELECT day,effect,reason FROM calendar_exceptions WHERE calendar=? AND revision=?',
        (calendar['calendar'], calendar['revision']))}
    return day(rule['effective']), clock(rule['local_time']), periods(db, zone), json.loads(calendar['weekdays']), exceptions


def plan(db, schedule, actor, through):
    spec = schedule_record(db, schedule)
    require(actor == spec['owner'], 'owner_required')
    finish = day(through)
    start = day(spec['planned_through']) + timedelta(days=1) if spec['planned_through'] else day(spec['begins'])
    require(start <= finish < start + timedelta(days=366), 'invalid_planning_span')
    rules = list(db.execute('SELECT * FROM rules WHERE schedule=? AND effective<=? ORDER BY effective',
                            (schedule, through)))
    require(bool(rules), 'no_schedule_rule')
    terms = [planning_terms(db, rule) for rule in rules]
    index = 0
    rows = []
    for distance in range((finish - start).days + 1):
        current = start + timedelta(days=distance)
        label = current.isoformat()
        while index + 1 < len(rules) and rules[index + 1]['effective'] <= label:
            index += 1
        rule = rules[index]
        anchor, at, window, weekdays, exceptions = terms[index]
        if not matches(rule, current, anchor):
            continue
        when = datetime.combine(current, at)
        exception = exceptions.get(label)
        closed = exception['effect'] == 'closed' if exception else current.weekday() not in weekdays
        if closed:
            reason = 'calendar_closed:' + (exception['reason'] if exception else 'weekday')
            branches = [{'branch': 0, 'at_utc': None, 'cause': reason}]
        else:
            branches = resolve(window, when, rule['gap_policy'], rule['fold_policy'])
        rows.extend((schedule, label, branch['branch'], rule['effective'], when.isoformat(),
                     branch['at_utc'], branch['cause']) for branch in branches)
    db.executemany('INSERT INTO occurrences VALUES (?,?,?,?,?,?,?)', rows)
    db.execute('UPDATE schedules SET planned_through=? WHERE schedule=?', (through, schedule))
    return {'status': 'planned', 'through': through, 'rows': len(rows),
            'voids': sum(row[-2] is None for row in rows)}


HANDLERS = {'recurrence.calendar': install_calendar, 'recurrence.open': open_schedule,
            'recurrence.rule': install_rule, 'recurrence.plan': plan}

