from datetime import timedelta

from .civil import MAX_OFFSET
from .input import choice, identity, integer, one, require
from .labels import day, midnight, stamp
from .recurrence import (MAX_OPERATOR_BOOKS, enumerate_horizon, horizon_endpoints,
                         horizon_span, intruding_branches, persist_certificate,
                         schedule_record)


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
    book_count, = db.execute('SELECT count(*) FROM recovery_books WHERE schedule=?', (schedule,)).fetchone()
    require(book_count < MAX_OPERATOR_BOOKS, 'operator_book_limit')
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


def settle(db, schedule, book, actor, batch, base, through, observed, certify=False):
    authority = operator_book(db, schedule, book, actor)
    spec = schedule_record(db, schedule)
    identity(batch)
    opened, end, as_of = map(stamp, (base, through, observed))
    require(opened < end <= as_of, 'invalid_settlement_window')
    prior = db.execute('SELECT * FROM settlement_batches WHERE schedule=? AND book=? AND batch=?',
                       (schedule, book, batch)).fetchone()
    if prior:
        require((prior['base'], prior['through'], prior['observed']) == (base, through, observed), 'batch_conflict')
        recovered = report(db, schedule, book, actor, batch)
        cert = db.execute('SELECT * FROM empty_horizon_certificates WHERE schedule=? AND book=? AND batch=? '
                          'AND kind=? ORDER BY seq LIMIT 1',
                          (schedule, book, batch, 'settlement')).fetchone()
        if cert is not None:
            scanned = (day(cert['last_day']) - day(cert['first_day'])).days + 1
            recovered['empty_horizon'] = {'first_day': cert['first_day'], 'last_day': cert['last_day'],
                                          'days_scanned': scanned,
                                          'evidence_digest': cert['evidence_digest']}
        return recovered
    require(base == authority['acknowledged_through'], 'settlement_base_conflict',
            expected=authority['acknowledged_through'])
    if authority['last_batch']:
        last, = db.execute('SELECT observed FROM settlement_batches WHERE schedule=? AND book=? AND batch=?',
                           (schedule, book, authority['last_batch'])).fetchone()
        require(observed >= last, 'observation_regressed')
    require(spec['planned_through'] is not None, 'coverage_unknown')
    next_day = day(spec['planned_through']) + timedelta(days=1)
    earliest_unplanned = midnight(next_day) - timedelta(minutes=MAX_OFFSET)
    certificate = None
    rules = []
    if end >= earliest_unplanned:
        # Beyond the conservative 14-hour gate only an explicit empty-horizon
        # proof over every legal UTC branch may extend the settlement end.
        require(bool(certify), 'coverage_incomplete', planned_through=spec['planned_through'])
        first_day, last_day = horizon_endpoints(spec, end)
        if first_day <= last_day:
            horizon_span(first_day, last_day)
            rules = list(db.execute('SELECT * FROM rules WHERE schedule=? ORDER BY effective', (schedule,)))
            days, evidence = enumerate_horizon(db, rules, first_day, last_day)
            hits = intruding_branches(days, opened, end)
            if hits:
                require(False, 'horizon_contains_trigger', day=hits[0][0]['day'],
                        at_utc=hits[0][1]['at_utc'])
            certificate = {'book': book, 'batch': batch, 'opened': opened, 'end': end,
                           'first_day': first_day, 'last_day': last_day, 'days': days,
                           'evidence': evidence, 'rule_count': len(rules)}
    rows = list(db.execute('SELECT day,branch,at_utc FROM occurrences WHERE schedule=? AND at_utc>? AND at_utc<=? '
                           'ORDER BY at_utc,day,branch', (schedule, base, through)))
    actions = assign(rows, authority['mode'], as_of - timedelta(seconds=authority['grace']))
    db.execute('INSERT INTO settlement_batches VALUES (?,?,?,?,?,?)', (schedule, book, batch, base, through, observed))
    db.executemany('INSERT INTO settlements VALUES (?,?,?,?,?,?,?)',
                   [(schedule, book, row['day'], row['branch'], row['at_utc'], batch, action)
                    for row, action in zip(rows, actions)])
    if certificate is not None:
        # Proof and settlement share this transaction; retries reuse the journal
        # and never re-read later rules to rewrite the retained basis.
        persist_certificate(db, spec, certificate, kind='settlement')
    db.execute('UPDATE recovery_books SET acknowledged_through=?,last_batch=? WHERE schedule=? AND book=?',
               (through, batch, schedule, book))
    result = report_result(db, schedule, book, actor, batch, 'settled')
    if certificate is not None:
        result['empty_horizon'] = {'first_day': certificate['first_day'].isoformat(),
                                   'last_day': certificate['last_day'].isoformat(),
                                   'days_scanned': len(certificate['days']),
                                   'evidence_digest': certificate['evidence']}
    return result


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

