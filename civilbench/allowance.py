"""Action allowances are durable admission budgets, separate from actual execution evidence."""
from .input import identity, integer, one, require
from .recurrence import schedule_record


def grant(db, action, actor, version, ceiling):
    spec = one(db, 'SELECT * FROM action_specs WHERE action=?', (action,), 'unknown_action_spec')
    schedule = schedule_record(db, spec['schedule'])
    require(actor == schedule['steward'], 'steward_required')
    integer(version, 1)
    integer(ceiling, 0, 1000000000)
    old = db.execute('SELECT * FROM action_allowances WHERE action=?', (action,)).fetchone()
    require(version == (old['version'] + 1 if old else 1), 'allowance_version_changed')
    spent = old['spent'] if old else 0
    require(ceiling >= spent, 'ceiling_below_committed')
    db.execute('INSERT INTO action_allowances VALUES (?,?,?,?) ON CONFLICT(action) DO UPDATE SET '
               'version=excluded.version,ceiling=excluded.ceiling', (action, version, ceiling, spent))
    return {'status': 'allowance_granted', 'version': version, 'available': ceiling - spent}


def reserve(db, action, ticket, units):
    budget = one(db, 'SELECT * FROM action_allowances WHERE action=?', (action,), 'allowance_required')
    require(budget['spent'] + units <= budget['ceiling'], 'allowance_exhausted')
    db.execute('INSERT INTO allowance_charges VALUES (?,?,?,?)', (ticket, action, budget['version'], units))
    db.execute('UPDATE action_allowances SET spent=spent+? WHERE action=?', (units, action))


def balance(db, action):
    row = one(db, 'SELECT * FROM action_allowances WHERE action=?', (action,), 'allowance_required')
    return {'status': 'allowance_balance', **dict(row), 'available': row['ceiling'] - row['spent']}


HANDLERS = {'allowance.grant': grant, 'allowance.balance': balance}
