"""Service observations are separately attested facts, never inferred from an issued handoff."""
from .input import identity, one, require
from .labels import stamp


def register(db, service, inspector):
    identity(service)
    identity(inspector)
    require(not db.execute('SELECT 1 FROM services WHERE service=?', (service,)).fetchone(), 'service_exists')
    db.execute("INSERT INTO services VALUES (?,?,'unknown',NULL)", (service, inspector))
    return {'status': 'service_registered', 'service': service}


def observe(db, service, inspector, receipt, at, state, evidence):
    item = one(db, 'SELECT * FROM services WHERE service=?', (service,), 'unknown_service')
    require(inspector == item['inspector'], 'inspector_required')
    require(state in ('up', 'down'), 'unknown_service_state')
    identity(receipt)
    identity(evidence)
    instant = stamp(at)
    require(item['last_at'] is None or instant > stamp(item['last_at']), 'service_observation_regressed')
    require(not db.execute('SELECT 1 FROM service_observations WHERE receipt=? OR evidence=?',
                           (receipt, evidence)).fetchone(), 'service_evidence_reused')
    db.execute('INSERT INTO service_observations VALUES (?,?,?,?,?)', (receipt, service, at, state, evidence))
    db.execute('UPDATE services SET state=?,last_at=? WHERE service=?', (state, at, service))
    return {'status': 'service_observed', 'service': service, 'state': state}


def attest(db, service, inspector, ticket, receipt, observation):
    item = one(db, 'SELECT * FROM services WHERE service=?', (service,), 'unknown_service')
    require(inspector == item['inspector'], 'inspector_required')
    job = one(db, 'SELECT h.*,a.target FROM handoffs h JOIN action_specs a USING(action) WHERE ticket=?',
              (ticket,), 'unknown_handoff')
    require(job['target'] == service and job['state'] == 'success', 'successful_target_handoff_required')
    obs = one(db, 'SELECT * FROM service_observations WHERE receipt=? AND service=?',
              (observation, service), 'service_observation_required')
    require(obs['state'] == 'up' and stamp(obs['at']) >= stamp(job['finished']), 'post_completion_up_required')
    identity(receipt)
    require(not db.execute('SELECT 1 FROM restoration_receipts WHERE receipt=? OR ticket=?',
                           (receipt, ticket)).fetchone(), 'restoration_already_attested')
    db.execute('INSERT INTO restoration_receipts VALUES (?,?,?,?)', (receipt, service, ticket, observation))
    return {'status': 'restoration_attested', 'service': service, 'ticket': ticket}


HANDLERS = {'service.register': register, 'service.observe': observe, 'service.attest': attest}
