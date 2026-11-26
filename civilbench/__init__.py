from . import civil, recurrence, settlement

HANDLERS = civil.HANDLERS | recurrence.HANDLERS | settlement.HANDLERS
