from datetime import datetime, timedelta
from itertools import combinations
import json

from .civil import FOLDS, GAPS, periods, resolve, zone_record
from .input import Refused, canonical, choice, identity, integer, one, require
from .labels import clock, day, stamp, z


PATTERNS = ('daily', 'weekly', 'monthly')
CONTRACTS = ('firm', 'deferred')
MAX_RESOURCES = 2
MAX_INTENTS = 8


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


def rule_for(db, schedule, label):
    # The latest rule effective on the local label owns it. Rules can only be installed beyond the
    # planned cursor, so the rule selected here is immutable once the label has been planned.
    return one(db, 'SELECT * FROM rules WHERE schedule=? AND effective<=? ORDER BY effective DESC LIMIT 1',
               (schedule, label), 'no_schedule_rule')


def intent_candidates(db, rule, label):
    anchor, at, window, weekdays, exceptions = planning_terms(db, rule)
    require(matches(rule, day(label), anchor), 'intent_not_due')
    exception = exceptions.get(label)
    closed = exception['effect'] == 'closed' if exception else day(label).weekday() not in weekdays
    if closed:
        cause = 'calendar_closed:' + (exception['reason'] if exception else 'weekday')
        raise Refused('reservation_calendar_closed', day=label, rule_effective=rule['effective'], cause=cause)
    branches = resolve(window, datetime.combine(day(label), at), rule['gap_policy'], rule['fold_policy'])
    found = [(branch['branch'], branch['at_utc'], branch['cause']) for branch in branches
             if branch['at_utc'] is not None]
    require(bool(found), 'reservation_gap_void', day=label, rule_effective=rule['effective'])
    return found


UNRESERVED = {'intent_not_due': 'not_due', 'outside_zone_coverage': 'outside_zone_coverage',
              'reservation_calendar_closed': 'calendar_closed', 'reservation_gap_void': 'gap_void'}


def install_resource(db, resource, capacity, slots):
    identity(resource)
    integer(capacity, 1, 64)
    require(isinstance(slots, list) and 1 <= len(slots) <= 4096, 'invalid_slots')
    for value in slots:
        stamp(value)
    require(len(set(slots)) == len(slots), 'duplicate_slot')
    require(not db.execute('SELECT 1 FROM resources WHERE resource=?', (resource,)).fetchone(), 'resource_exists')
    require(db.execute('SELECT count(*) FROM resources').fetchone()[0] < MAX_RESOURCES, 'too_many_resources')
    db.execute('INSERT INTO resources VALUES (?,?)', (resource, capacity))
    db.executemany('INSERT INTO resource_slots VALUES (?,?)', [(resource, value) for value in slots])
    return {'status': 'resource_installed', 'capacity': capacity, 'slots': len(slots)}


def resource_domain(db):
    domain = {}
    for row in db.execute('SELECT resource,capacity FROM resources ORDER BY resource'):
        domain[row['resource']] = {
            'capacity': row['capacity'],
            'slots': {slot['at_utc'] for slot in db.execute(
                'SELECT at_utc FROM resource_slots WHERE resource=?', (row['resource'],))}}
    return domain


def intent_key(intent):
    return intent['schedule'], intent['batch'], intent['day'], intent['effective']


def reservation_rows(db):
    intents = [dict(row) for row in db.execute(
        'SELECT * FROM reservation_intents ORDER BY schedule,batch,day,effective')]
    index = {intent_key(intent): intent for intent in intents}
    for intent in intents:
        intent['candidates'] = []
    for row in db.execute('SELECT * FROM reservation_candidates ORDER BY schedule,batch,day,effective,branch'):
        intent = index[(row['schedule'], row['batch'], row['day'], row['effective'])]
        intent['candidates'].append({'branch': row['branch'], 'at_utc': row['at_utc'], 'state': row['state']})
    return intents


def matching(flexible, occupancy, capacity):
    # Each slot is duplicated up to its remaining integer capacity; augmenting paths decide whether
    # every flexible promise can receive one distinct seat at the same time. Returns key -> slot.
    seats = {}

    def visit(key, seen):
        for slot in sorted(flexible.get(key, ())):
            for copy in range(max(0, capacity - occupancy.get(slot, 0))):
                seat = (slot, copy)
                if seat in seen:
                    continue
                seen.add(seat)
                if seat not in seats or visit(seats[seat], seen):
                    seats[seat] = key
                    return True
        return False

    for key in sorted(flexible):
        if not visit(key, set()):
            return None
    return {key: slot for (slot, _), key in seats.items()}


def assignable(domain, occupancy, flexible):
    for name, info in domain.items():
        if any(count > info['capacity'] for count in occupancy[name].values()):
            return None
        assigned = matching(flexible.get(name, {}), occupancy[name], info['capacity'])
        if assigned is None:
            return None
    return True


def reservation_obligations(db, exclude=frozenset()):
    # Settled and firm promises are fixed occupancy; deferred promises keep their whole open
    # candidate set until settlement. Unreserved attempts are not obligations.
    domain = resource_domain(db)
    occupancy = {name: {} for name in domain}
    flexible = {name: {} for name in domain}
    for intent in reservation_rows(db):
        key = intent_key(intent)
        if key in exclude:
            continue
        name = intent['resource']
        if intent['status'] == 'settled' or (intent['status'] == 'reserved'
                                             and intent['contract'] == 'firm'):
            require(intent['slot'] is not None, 'reservation_incomplete')
            occupancy[name][intent['slot']] = occupancy[name].get(intent['slot'], 0) + 1
        elif intent['status'] == 'reserved' and intent['contract'] == 'deferred':
            usable = {item['at_utc'] for item in intent['candidates']
                      if item['state'] == 'open'} & domain[name]['slots']
            flexible[name][key] = usable
    return domain, occupancy, flexible


def copy_obligations(occupancy, flexible):
    return ({name: dict(slots) for name, slots in occupancy.items()},
            {name: {key: set(slots) for key, slots in pending.items()} for name, pending in flexible.items()})


def choose_acceptance(db, requests, rejected, contract):
    # requests: key -> {'resource', 'candidates', 'usable'}. The batch is admitted as a whole: the
    # largest subset that can be delivered together with every existing outstanding promise wins.
    domain, occupancy, flexible = reservation_obligations(db)
    # Least-flexible intents are considered first, so a batch is never filled with flexible
    # intents that leave a constrained peer - admitted by the same batch - without any slot.
    eligible = sorted((key for key in requests if key not in rejected),
                      key=lambda key: (len(requests[key]['usable']), key))

    def layout(combo):
        occ, flex = copy_obligations(occupancy, flexible)
        for key in combo:
            flex[requests[key]['resource']][key] = set(requests[key]['usable'])
        if not assignable(domain, occ, flex):
            return None
        if contract != 'firm':
            return {}
        fixed = {}
        for name, info in domain.items():
            if not flex[name]:
                continue
            assigned = matching(flex[name], occ[name], info['capacity'])
            require(assigned is not None, 'reservation_infeasible')
            fixed.update({key: slot for key, slot in assigned.items() if key in combo})
        return fixed

    for size in range(len(eligible), -1, -1):
        for combo in combinations(eligible, size):
            fixed = layout(combo)
            if fixed is not None:
                return set(combo), fixed
    raise Refused('reservation_infeasible')


def reserve(db, actor, batch, contract, intents, resource):
    identity(actor)
    identity(batch)
    choice(contract, CONTRACTS)
    require(isinstance(intents, list) and 1 <= len(intents) <= MAX_INTENTS, 'invalid_intents')
    domain = resource_domain(db)
    require(resource in domain, 'unknown_resource')
    require(not db.execute('SELECT 1 FROM reservation_batches WHERE batch=?', (batch,)).fetchone(),
            'reservation_batch_exists')
    requests, rejected, seen = {}, {}, set()
    for item in intents:
        require(isinstance(item, dict) and set(item) == {'schedule', 'day', 'effective'}, 'invalid_intent')
        schedule = identity(item['schedule'])
        label, effective = day(item['day']).isoformat(), day(item['effective']).isoformat()
        key = (schedule, label, effective)
        require(key not in seen, 'duplicate_intent')
        seen.add(key)
        spec = schedule_record(db, schedule)
        require(actor == spec['owner'], 'owner_required')
        require(not db.execute("SELECT 1 FROM reservation_intents WHERE schedule=? AND day=? AND effective=? "
                               "AND status IN ('reserved','settled')", key).fetchone(), 'intent_already_reserved')
        rule = rule_for(db, schedule, label)
        require(rule['effective'] == effective, 'intent_rule_mismatch')
        try:
            candidates = intent_candidates(db, rule, label)
        except Refused as error:
            reason = UNRESERVED.get(error.outcome['status'])
            if reason is None:
                raise
            requests[key] = {'resource': resource, 'candidates': [], 'usable': set()}
            rejected[key] = reason
            continue
        usable = {z(stamp(at)) for _, at, _ in candidates} & domain[resource]['slots']
        requests[key] = {'resource': resource, 'candidates': candidates, 'usable': usable}
        if not usable:
            rejected[key] = 'no_resource_slot'
    selected, fixed = choose_acceptance(db, requests, rejected, contract)
    db.execute('INSERT INTO reservation_batches VALUES (?,?)', (batch, contract))
    summary = []
    for key in sorted(requests, key=lambda item: (item[1], item[2], item[0])):
        schedule, label, effective = key
        accepted = key in selected
        slot = fixed.get(key)
        branch = None
        if slot is not None:
            branch = next(item[0] for item in requests[key]['candidates'] if z(stamp(item[1])) == slot)
        reason = None if accepted else rejected.get(key, 'capacity')
        summary.append({'schedule': schedule, 'day': label, 'rule': effective,
                        'status': 'reserved' if accepted else 'unreserved',
                        'reason': reason, 'slot': slot, 'branch': branch})
        db.execute('INSERT INTO reservation_intents VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (schedule, batch, label, effective, resource, contract,
                    'reserved' if accepted else 'unreserved', reason, slot, branch))
        for candidate_branch, at, _ in requests[key]['candidates']:
            if not accepted:
                state = 'unreserved'
            elif contract == 'firm':
                state = 'fixed' if z(stamp(at)) == slot else 'released'
            else:
                state = 'open'
            db.execute('INSERT INTO reservation_candidates VALUES (?,?,?,?,?,?,?)',
                       (schedule, batch, label, effective, candidate_branch, z(stamp(at)), state))
    return {'status': 'reservations_recorded', 'batch': batch, 'contract': contract,
            'reserved': len(selected), 'unreserved': len(requests) - len(selected), 'intents': summary}


def reservation_report(db, batch):
    identity(batch)
    header = one(db, 'SELECT * FROM reservation_batches WHERE batch=?', (batch,), 'unknown_reservation_batch')
    entries = []
    for row in db.execute('SELECT * FROM reservation_intents WHERE batch=? ORDER BY schedule,day,effective',
                          (batch,)):
        candidates = [dict(item) for item in db.execute(
            'SELECT branch,at_utc,state FROM reservation_candidates WHERE batch=? AND schedule=? AND day=? '
            'AND effective=? ORDER BY branch', (batch, row['schedule'], row['day'], row['effective']))]
        entries.append({'schedule': row['schedule'], 'day': row['day'], 'rule': row['effective'],
                        'resource': row['resource'], 'contract': row['contract'], 'status': row['status'],
                        'reason': row['reason'], 'slot': row['slot'], 'branch': row['branch'],
                        'candidates': candidates})
    return {'status': 'reservation_report', 'batch': batch, 'contract': header['contract'], 'intents': entries}


def commit_freeze(db, intent, slot, branch):
    key = (intent['schedule'], intent['batch'], intent['day'], intent['effective'])
    db.execute("UPDATE reservation_intents SET status='settled',slot=?,branch=? "
               'WHERE schedule=? AND batch=? AND day=? AND effective=?', (slot, branch) + key)
    db.execute("UPDATE reservation_candidates SET state='settled' WHERE schedule=? AND batch=? AND day=? "
               'AND effective=? AND branch=?', key + (branch,))
    db.execute("UPDATE reservation_candidates SET state='released' WHERE schedule=? AND batch=? AND day=? "
               'AND effective=? AND branch<>?', key + (branch,))


def freeze_reservations(db, schedule, base, through):
    # Settle picks one branch per accepted intent, freezes it, and releases the intent's other
    # opportunities. A choice is only frozen if every other unsettled promise and every settled
    # occupancy still has a simultaneous assignment.
    domain = resource_domain(db)
    relevant = []
    for intent in reservation_rows(db):
        if intent['schedule'] != schedule or intent['status'] != 'reserved':
            continue
        if intent['contract'] == 'firm':
            if intent['slot'] is not None and base < intent['slot'] <= through:
                relevant.append(intent)
        else:
            options = [item['at_utc'] for item in intent['candidates']
                       if item['state'] == 'open' and item['at_utc'] in domain[intent['resource']]['slots']
                       and base < item['at_utc'] <= through]
            if options:
                relevant.append(intent)
    frozen = {}
    for intent in sorted(relevant, key=lambda item: (item['day'], item['effective'], item['batch'])):
        key = intent_key(intent)
        resource = intent['resource']
        if intent['contract'] == 'firm':
            slot, branch = intent['slot'], intent['branch']
            trial, occupancy, flexible = reservation_obligations(db, exclude={key})
            occupancy[resource][slot] = occupancy[resource].get(slot, 0) + 1
            require(assignable(trial, occupancy, flexible), 'reservation_infeasible',
                    day=intent['day'], effective=intent['effective'])
            commit_freeze(db, intent, slot, branch)
            frozen[(intent['day'], intent['effective'])] = (branch, slot)
            continue
        slots = sorted({item['at_utc'] for item in intent['candidates']
                        if item['state'] == 'open' and item['at_utc'] in domain[resource]['slots']
                        and base < item['at_utc'] <= through})
        for slot in slots:
            trial, occupancy, flexible = reservation_obligations(db, exclude={key})
            occupancy[resource][slot] = occupancy[resource].get(slot, 0) + 1
            if assignable(trial, occupancy, flexible):
                branch = next(item['branch'] for item in intent['candidates'] if item['at_utc'] == slot)
                commit_freeze(db, intent, slot, branch)
                frozen[(intent['day'], intent['effective'])] = (branch, slot)
                break
        else:
            raise Refused('reservation_infeasible', day=intent['day'], effective=intent['effective'])
    return frozen


def reservation_decisions(db, schedule):
    # The strongest recorded intent state owns a (day, rule) pair when settlement filters occurrences.
    rank = {'unreserved': 0, 'reserved': 1, 'settled': 2}
    decisions = {}
    for row in db.execute('SELECT day,effective,status,branch FROM reservation_intents WHERE schedule=?',
                          (schedule,)):
        key = (row['day'], row['effective'])
        if key not in decisions or rank[row['status']] > rank[decisions[key][0]]:
            decisions[key] = (row['status'], row['branch'])
    return decisions


def plan(db, schedule, actor, through, resource=None, contract=None, batch=None, intents=None):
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
    result = {'status': 'planned', 'through': through, 'rows': len(rows),
              'voids': sum(row[-2] is None for row in rows)}
    reserving = [value is not None for value in (resource, contract, batch, intents)]
    require(all(reserving) or not any(reserving), 'incomplete_reservation_request')
    if any(reserving):
        require(batch is not None, 'batch_required')
        result['reservation'] = reserve(db, actor, batch, contract,
                                             [intent | {'schedule': intent.get('schedule', schedule)}
                                              for intent in intents], resource)
    return result


HANDLERS = {'recurrence.calendar': install_calendar, 'recurrence.open': open_schedule,
            'recurrence.rule': install_rule, 'recurrence.plan': plan,
            'recurrence.resource': install_resource, 'recurrence.reserve': reserve,
            'recurrence.reservations': reservation_report}
