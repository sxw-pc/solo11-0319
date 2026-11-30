from datetime import datetime, timedelta
import json

from .civil import FOLDS, GAPS, periods, resolve, zone_record
from .input import canonical, choice, digest, identity, integer, one, require
from .labels import clock, day, midnight, stamp


PATTERNS = ('daily', 'weekly', 'monthly')
EDIT_CONTRACTS = ('frozen', 'editable')
MAX_FUTURE_RULES = 3
MAX_HORIZON_DAYS = 366
MAX_OPERATOR_BOOKS = 3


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


def open_schedule(db, schedule, owner, steward, begins, edit_contract='frozen'):
    for value in (schedule, owner, steward):
        identity(value)
    day(begins)
    choice(edit_contract, EDIT_CONTRACTS)
    require(owner != steward, 'independent_steward_required')
    require(not db.execute('SELECT 1 FROM schedules WHERE schedule=?', (schedule,)).fetchone(), 'schedule_exists')
    db.execute('INSERT INTO schedules VALUES (?,?,?,?,?,?)',
               (schedule, owner, steward, begins, None, edit_contract))
    return {'status': 'schedule_open', 'begins': begins, 'edit_contract': edit_contract}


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
    candidate = {'schedule': schedule, 'effective': effective, 'zone': zone,
                 'zone_revision': zone_revision, 'calendar': calendar,
                 'calendar_revision': calendar_revision, 'pattern': pattern, 'step': step,
                 'month_day': month_day, 'local_time': local_time,
                 'gap_policy': gap, 'fold_policy': fold}
    # Reject early, before any insert, when the candidate would add a trigger
    # inside a settled UTC window; retain the re-proven horizons with the rule.
    reproof = protect_rule_horizon(db, spec, candidate)
    db.execute('INSERT INTO rules VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (schedule, effective, zone, zone_revision, calendar, calendar_revision,
                pattern, step, month_day, local_time, gap, fold,))
    for item in reproof:
        persist_certificate(db, spec, item)
    return {'status': 'rule_installed', 'effective': effective}


def _rule_basis(rule):
    return {key: rule[key] for key in ('effective', 'zone', 'zone_revision', 'calendar',
                                       'calendar_revision', 'pattern', 'step', 'month_day',
                                       'local_time', 'gap_policy', 'fold_policy')}


def _terms_cache(db, rules):
    # The resolved terms also depend on the rule's own anchor and clock time;
    # keying only on zone/calendar revisions would make two rules that reuse the
    # same editions silently inherit the first rule's local time.
    cache = {}
    for rule in rules:
        key = (rule['zone'], rule['zone_revision'], rule['calendar'], rule['calendar_revision'],
               rule['effective'], rule['local_time'])
        if key not in cache:
            cache[key] = planning_terms(db, rule)
    return cache


def horizon_span(first_day, last_day):
    span = (last_day - first_day).days + 1
    require(1 <= span <= MAX_HORIZON_DAYS, 'proof_span_invalid')
    return [first_day + timedelta(days=offset) for offset in range(span)]


def horizon_endpoints(spec, end):
    # A local date D can only feed the settled window when its midnight could be
    # at or before the window end; D = end.date() is the last such candidate.
    first_day = day(spec['planned_through']) + timedelta(days=1)
    return first_day, end.date()


def enumerate_horizon(db, rules, first_day, last_day):
    """Every legal UTC branch of the candidate rules over unplanned local dates.

    Resolution always uses fold 'both': a rule whose fold policy materializes a
    single branch must not let the sibling legal instant hide inside a settled
    window. Closed calendar days and skipped gaps are recorded as void branches
    so the evidence shows why they cannot trigger.
    """
    ordered = sorted(rules, key=lambda rule: rule['effective'])
    terms = _terms_cache(db, ordered)
    index = 0
    days = []
    for current in horizon_span(first_day, last_day):
        label = current.isoformat()
        while index + 1 < len(ordered) and ordered[index + 1]['effective'] <= label:
            index += 1
        rule = ordered[index]
        terms_key = (rule['zone'], rule['zone_revision'], rule['calendar'], rule['calendar_revision'],
                     rule['effective'], rule['local_time'])
        anchor, at, window, weekdays, exceptions = terms[terms_key]
        entry = {'day': label, 'rule_effective': rule['effective'],
                 'eligible': False, 'local_label': None, 'branches': []}
        if matches(rule, current, anchor):
            when = datetime.combine(current, at)
            entry['eligible'] = True
            entry['local_label'] = when.isoformat()
            exception = exceptions.get(label)
            closed = exception['effect'] == 'closed' if exception else current.weekday() not in weekdays
            if closed:
                entry['branches'] = [{'branch': 0, 'at_utc': None,
                                      'cause': 'calendar_closed:' + (exception['reason'] if exception
                                                                     else 'weekday')}]
            else:
                entry['branches'] = resolve(window, when, rule['gap_policy'], 'both')
        days.append(entry)
    basis = canonical([_rule_basis(rule) for rule in ordered])
    evidence = digest(canonical([basis, [[entry['day'], entry['rule_effective'], entry['eligible'],
                                         entry['local_label'],
                                         [[branch['branch'], branch['at_utc'], branch['cause']]
                                          for branch in entry['branches']]]
                                        for entry in days]]).encode('ascii'))
    return days, evidence


def branch_disposition(at_utc, opened, end):
    if at_utc is None:
        return 'void'
    instant = stamp(at_utc)
    if instant <= opened:
        return 'before_window'
    if instant <= end:
        return 'within_window'
    return 'after_window'


def intruding_branches(days, opened, end):
    hits = []
    for entry in days:
        for branch in entry['branches']:
            if branch['at_utc'] is not None and opened < stamp(branch['at_utc']) <= end:
                hits.append((entry, branch))
    return hits


def _protected_books(db, schedule):
    # Retain every individual half-open batch window: a candidate trigger
    # intrudes if it lands in any of them, while the union span would wrongly
    # reject a trigger sitting in the gap between two settled batches.
    protected = []
    for book in db.execute('SELECT * FROM recovery_books WHERE schedule=?', (schedule,)):
        windows = [(stamp(row['base']), stamp(row['through']))
                   for row in db.execute('SELECT base,through FROM settlement_batches '
                                         'WHERE schedule=? AND book=? ORDER BY through',
                                         (schedule, book['book']))]
        if windows:
            protected.append((book['book'], book['last_batch'], windows))
    return protected


def _inside_any_window(instant, windows):
    return any(opened < instant <= end for opened, end in windows)


def protect_rule_horizon(db, spec, candidate):
    """Reject any rule that would add a trigger inside a settled UTC window and
    return the re-proven empty horizons that must be retained with the install.
    """
    schedule = spec['schedule']
    if spec['planned_through'] is not None:
        future, = db.execute('SELECT count(*) FROM rules WHERE schedule=? AND effective>?',
                             (schedule, spec['planned_through'])).fetchone()
        require(future < MAX_FUTURE_RULES, 'future_rule_limit')
    existing = list(db.execute('SELECT * FROM rules WHERE schedule=? ORDER BY effective', (schedule,)))
    candidate_rules = existing + [candidate]
    protected = _protected_books(db, schedule)
    if spec['edit_contract'] == 'frozen' and protected:
        frozen_to, = db.execute('SELECT max(last_day) FROM empty_horizon_certificates '
                                'WHERE schedule=?', (schedule,)).fetchone()
        if frozen_to is not None:
            require(day(candidate['effective']) > day(frozen_to), 'certified_horizon_frozen',
                    frozen_through=frozen_to)
    reproof = []
    for book, last_batch, windows in protected:
        span_start, span_end = windows[0][0], max(end for _, end in windows)
        first_day, last_day = _book_horizon_endpoints(db, schedule, book, spec, span_end)
        days, evidence = enumerate_horizon(db, candidate_rules, first_day, last_day)
        # The candidate may only add branch instants; an instant already
        # produced by the existing rules was materialized or certified before
        # and cannot be a new intrusion into a settled window.
        prior_days, _ = enumerate_horizon(db, existing, first_day, last_day)
        prior_instants = {branch['at_utc'] for entry in prior_days for branch in entry['branches']
                          if branch['at_utc'] is not None}
        hits = []
        for entry in days:
            for branch in entry['branches']:
                if (branch['at_utc'] is not None and branch['at_utc'] not in prior_instants
                        and _inside_any_window(stamp(branch['at_utc']), windows)):
                    hits.append((entry, branch))
        if hits:
            require(False, 'rule_intrudes_settled_horizon', book=book,
                    day=hits[0][0]['day'], at_utc=hits[0][1]['at_utc'])
        reproof.append({'book': book, 'batch': last_batch, 'opened': span_start, 'end': span_end,
                        'first_day': first_day, 'last_day': last_day, 'days': days,
                        'evidence': evidence, 'rule_count': len(candidate_rules)})
    return reproof


def _book_horizon_endpoints(db, schedule, book, spec, end):
    # Re-prove every local date this book ever certified, even when later
    # planning has since moved the plan cursor: those dates are the ones whose
    # empty-window promise could be broken by an appended rule.
    bounds = db.execute('SELECT min(first_day) AS lo, max(last_day) AS hi '
                        'FROM empty_horizon_certificates WHERE schedule=? AND book=?',
                        (schedule, book)).fetchone()
    if bounds['lo'] is None:
        return horizon_endpoints(spec, end)
    return day(bounds['lo']), max(day(bounds['hi']), end.date())


def next_certificate_seq(db, schedule, book, batch):
    row = db.execute('SELECT max(seq) AS seq FROM empty_horizon_certificates '
                     'WHERE schedule=? AND book=? AND batch=?', (schedule, book, batch)).fetchone()
    return (row['seq'] or 0) + 1


def persist_certificate(db, spec, item, kind='reproof'):
    schedule = spec['schedule']
    book, batch = item['book'], item['batch']
    seq = next_certificate_seq(db, schedule, book, batch)
    db.execute('INSERT INTO empty_horizon_certificates VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (schedule, book, batch, seq, kind, item['opened'].isoformat(timespec='seconds') + 'Z',
                item['end'].isoformat(timespec='seconds') + 'Z', item['first_day'].isoformat(),
                item['last_day'].isoformat(), item['rule_count'], item['evidence']))
    for entry in item['days']:
        for branch in entry['branches']:
            db.execute('INSERT INTO empty_horizon_branches VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (schedule, book, batch, seq, entry['day'], branch['branch'],
                        entry['rule_effective'], entry['local_label'], branch['at_utc'],
                        branch['cause'], branch_disposition(branch['at_utc'], item['opened'],
                                                             item['end'])))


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

