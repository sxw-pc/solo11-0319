"""A settled tick can be handed to a named offline executor; no process is launched."""
from .input import identity, integer, one, require
from .labels import stamp
from .recurrence import schedule_record


def define(db, schedule, actor, action, worker, target, units):
    spec = schedule_record(db, schedule)
    require(actor == spec['owner'], 'owner_required')
    for value in (action, worker, target):
        identity(value)
    integer(units, 1, 1000000)
    require(not db.execute('SELECT 1 FROM action_specs WHERE action=?', (action,)).fetchone(), 'action_exists')
    db.execute('INSERT INTO action_specs VALUES (?,?,?,?,?)', (action, schedule, worker, target, units))
    return {'status': 'action_defined', 'action': action, 'target': target}


def offer(db, schedule, book, batch, actor, day, branch, action, ticket):
    from .settlement import operator_book
    from .allowance import reserve
    operator_book(db, schedule, book, actor)
    identity(ticket)
    spec = one(db, 'SELECT * FROM action_specs WHERE action=? AND schedule=?', (action, schedule), 'unknown_action_spec')
    settled = one(db, 'SELECT * FROM settlements WHERE schedule=? AND book=? AND batch=? AND day=? AND branch=?',
                  (schedule, book, batch, day, branch), 'tick_not_settled')
    require(settled['action'] in ('current_tick', 'replay_tick'), 'tick_not_deliverable')
    require(not db.execute('SELECT 1 FROM handoffs WHERE action=? AND day=? AND branch=?',
                           (action, day, branch)).fetchone(), 'effect_already_offered')
    reserve(db, action, ticket, spec['units'])
    db.execute("INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,'offered',NULL,NULL,NULL)",
               (ticket, action, day, branch, book, batch, spec['units']))
    return {'status': 'handoff_offered', 'ticket': ticket, 'worker': spec['worker'], 'target': spec['target']}


def begin(db, ticket, worker, receipt, at):
    row = one(db, 'SELECT h.*,a.worker FROM handoffs h JOIN action_specs a USING(action) WHERE ticket=?',
              (ticket,), 'unknown_handoff')
    require(worker == row['worker'], 'worker_required')
    require(row['state'] == 'offered', 'handoff_not_offered')
    identity(receipt)
    stamp(at)
    require(not db.execute('SELECT 1 FROM execution_receipts WHERE receipt=?', (receipt,)).fetchone(), 'receipt_reused')
    db.execute('INSERT INTO execution_receipts VALUES (?,?,?,?,?)', (receipt, ticket, 'begin', at, worker))
    db.execute("UPDATE handoffs SET state='started',started=? WHERE ticket=?", (at, ticket))
    return {'status': 'handoff_started', 'ticket': ticket}


def finish(db, ticket, worker, receipt, at, outcome):
    row = one(db, 'SELECT h.*,a.worker FROM handoffs h JOIN action_specs a USING(action) WHERE ticket=?',
              (ticket,), 'unknown_handoff')
    require(worker == row['worker'], 'worker_required')
    require(row['state'] == 'started', 'handoff_not_started')
    require(outcome in ('success', 'failed'), 'unknown_outcome')
    identity(receipt)
    require(stamp(at) >= stamp(row['started']), 'completion_before_start')
    require(not db.execute('SELECT 1 FROM execution_receipts WHERE receipt=?', (receipt,)).fetchone(), 'receipt_reused')
    db.execute('INSERT INTO execution_receipts VALUES (?,?,?,?,?)', (receipt, ticket, outcome, at, worker))
    db.execute('UPDATE handoffs SET state=?,finished=?,outcome_receipt=? WHERE ticket=?', (outcome, at, receipt, ticket))
    return {'status': 'handoff_completed', 'ticket': ticket, 'outcome': outcome, 'receipt': receipt}


HANDLERS = {'handoff.define': define, 'handoff.offer': offer, 'handoff.begin': begin, 'handoff.finish': finish}
