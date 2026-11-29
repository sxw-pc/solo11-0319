from . import civil, recurrence, settlement

HANDLERS = civil.HANDLERS | recurrence.HANDLERS | settlement.HANDLERS
from . import allowance, handoff, service
HANDLERS |= allowance.HANDLERS | handoff.HANDLERS | service.HANDLERS
