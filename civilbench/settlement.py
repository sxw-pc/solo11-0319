from datetime import timedelta

from .civil import MAX_OFFSET
from .input import choice, identity, integer, one, require
from .labels import day, midnight, stamp
from .recurrence import freeze_reservations, reservation_decisions, schedule_record


MODES = ('replay-all', 'latest-missed', 'drop-missed')


def authorize(db, schedule, actor, book, operator, mode, grace, acknowledged):
    spec = schedule_record(db, schedule)
    require(actor == spec['steward'], 'steward_required')
    identity(book)
    identity(operator)
    require(operator not in (spec['owner'], spec['steward']), 'independent_operator_required')
    choice(mode, MODES)
    integer(grace, 0, 86400)
    first = midnight(day(spec['begins'])) - timedelta(minutes=MAX_OFFSET)
    require(stamp(acknowledged) < first, 'baseline_might_omit_tick')
    require(not db.execute('SELECT 1 FROM recovery_books WHERE schedule=? AND (book=? OR operator=?)',
                           (schedule, book, operator)).fetchone(), 'book_or_operator_exists')
    db.execute('INSERT INTO recovery_books VALUES (?,?,?,?,?,?,NULL)',
               (schedule, book, operator, mode, grace, acknowledged))
    return {'status': 'recovery_authorized', 'book': book, 'mode': mode}


def operator_book(db, schedule, book, actor):
    identity(schedule)
    identity(book)
    row = one(db, 'SELECT * FROM recovery_books WHERE schedule=? AND book=?', (schedule, book),
              'unknown_recovery_book')
    require(row['operator'] == actor, 'operator_required')
    return row


def assign(rows, mode, cutoff):
    missed = [i for i, row in enumerate(rows) if stamp(row['at_utc']) < cutoff]
    last = missed[-1] if missed else None
    selected = set(missed)
    decisions = []
    for index in range(len(rows)):
        if index not in selected:
            action = 'current_tick'
        elif mode == 'replay-all':
            action = 'replay_tick'
        elif mode == 'latest-missed':
            action = 'replay_tick' if index == last else 'coalesced_tick'
        else:
            action = 'expired_tick'
        decisions.append(action)
    return decisions


def settle(db, schedule, book, actor, batch, base, through, observed):
    authority = operator_book(db, schedule, book, actor)
    spec = schedule_record(db, schedule)
    identity(batch)
    opened, end, as_of = map(stamp, (base, through, observed))
    require(opened < end <= as_of, 'invalid_settlement_window')
    prior = db.execute('SELECT * FROM settlement_batches WHERE schedule=? AND book=? AND batch=?',
                       (schedule, book, batch)).fetchone()
    if prior:
        require((prior['base'], prior['through'], prior['observed']) == (base, through, observed), 'batch_conflict')
        return report(db, schedule, book, actor, batch)
    require(base == authority['acknowledged_through'], 'settlement_base_conflict',
            expected=authority['acknowledged_through'])
    if authority['last_batch']:
        last, = db.execute('SELECT observed FROM settlement_batches WHERE schedule=? AND book=? AND batch=?',
                           (schedule, book, authority['last_batch'])).fetchone()
        require(observed >= last, 'observation_regressed')
    require(spec['planned_through'] is not None, 'coverage_unknown')
    next_day = day(spec['planned_through']) + timedelta(days=1)
    earliest_unplanned = midnight(next_day) - timedelta(minutes=MAX_OFFSET)
    require(end < earliest_unplanned, 'coverage_incomplete', planned_through=spec['planned_through'])
    frozen = freeze_reservations(db, schedule, base, through)
    rows = reservation_rows(db, schedule, base, through, frozen)
    actions = assign(rows, authority['mode'], as_of - timedelta(seconds=authority['grace']))
    db.execute('INSERT INTO settlement_batches VALUES (?,?,?,?,?,?)', (schedule, book, batch, base, through, observed))
    db.executemany('INSERT INTO settlements VALUES (?,?,?,?,?,?,?)',
                   [(schedule, book, row['day'], row['branch'], row['at_utc'], batch, action)
                    for row, action in zip(rows, actions)])
    db.execute('UPDATE recovery_books SET acknowledged_through=?,last_batch=? WHERE schedule=? AND book=?',
               (through, batch, schedule, book))
    return report_result(db, schedule, book, actor, batch, 'settled')


def reservation_rows(db, schedule, base, through, frozen):
    # One civil intent is delivered once: only the branch frozen at acceptance or chosen now is a
    # settlement tick, and only for occurrences owned by the intent's fixed rule revision.
    decisions = reservation_decisions(db, schedule)
    rows = []
    for row in db.execute('SELECT day,branch,at_utc,effective FROM occurrences WHERE schedule=? '
                          'AND at_utc>? AND at_utc<=? ORDER BY at_utc,day,branch', (schedule, base, through)):
        decision = decisions.get((row['day'], row['effective']))
        if decision is not None:
            status, branch = decision
            if status == 'unreserved':
                continue
            if status == 'reserved':
                if (row['day'], row['effective']) not in frozen:
                    continue
                branch = frozen[(row['day'], row['effective'])][0]
            if row['branch'] != branch:
                continue
        rows.append(row)
    return rows


def report_result(db, schedule, book, actor, batch, status):
    operator_book(db, schedule, book, actor)
    identity(batch)
    result = one(db, 'SELECT * FROM settlement_batches WHERE schedule=? AND book=? AND batch=?',
                 (schedule, book, batch), 'unknown_batch')
    records = db.execute('SELECT day,branch,at_utc,action FROM settlements WHERE schedule=? AND book=? AND batch=? '
                         'ORDER BY at_utc,day,branch', (schedule, book, batch))
    return {'status': status, 'base': result['base'], 'through': result['through'], 'observed': result['observed'],
            'records': [dict(row) for row in records]}


def report(db, schedule, book, actor, batch):
    return report_result(db, schedule, book, actor, batch, 'settlement_recovered')


HANDLERS = {'settlement.authorize': authorize, 'settlement.settle': settle, 'settlement.report': report}

