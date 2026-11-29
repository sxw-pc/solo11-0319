CREATE TABLE IF NOT EXISTS zones (
    zone TEXT NOT NULL,
    revision INTEGER NOT NULL,
    begins TEXT NOT NULL,
    ends TEXT NOT NULL,
    initial_offset INTEGER NOT NULL,
    PRIMARY KEY (zone,revision)
);
CREATE TABLE IF NOT EXISTS transitions (
    zone TEXT NOT NULL,
    revision INTEGER NOT NULL,
    at_utc TEXT NOT NULL,
    offset_after INTEGER NOT NULL,
    PRIMARY KEY (zone,revision,at_utc),
    FOREIGN KEY (zone,revision) REFERENCES zones(zone,revision)
);
CREATE TABLE IF NOT EXISTS calendars (
    calendar TEXT NOT NULL,
    revision INTEGER NOT NULL,
    weekdays TEXT NOT NULL,
    PRIMARY KEY (calendar,revision)
);
CREATE TABLE IF NOT EXISTS calendar_exceptions (
    calendar TEXT NOT NULL,
    revision INTEGER NOT NULL,
    day TEXT NOT NULL,
    effect TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (calendar,revision,day),
    FOREIGN KEY (calendar,revision) REFERENCES calendars(calendar,revision)
);
CREATE TABLE IF NOT EXISTS schedules (
    schedule TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    steward TEXT NOT NULL,
    begins TEXT NOT NULL,
    planned_through TEXT
);
CREATE TABLE IF NOT EXISTS rules (
    schedule TEXT NOT NULL REFERENCES schedules(schedule),
    effective TEXT NOT NULL,
    zone TEXT NOT NULL,
    zone_revision INTEGER NOT NULL,
    calendar TEXT NOT NULL,
    calendar_revision INTEGER NOT NULL,
    pattern TEXT NOT NULL,
    step INTEGER NOT NULL,
    month_day INTEGER,
    local_time TEXT NOT NULL,
    gap_policy TEXT NOT NULL,
    fold_policy TEXT NOT NULL,
    PRIMARY KEY (schedule,effective),
    FOREIGN KEY (zone,zone_revision) REFERENCES zones(zone,revision),
    FOREIGN KEY (calendar,calendar_revision) REFERENCES calendars(calendar,revision)
);
CREATE TABLE IF NOT EXISTS occurrences (
    schedule TEXT NOT NULL,
    day TEXT NOT NULL,
    branch INTEGER NOT NULL,
    effective TEXT NOT NULL,
    local_label TEXT NOT NULL,
    at_utc TEXT,
    cause TEXT NOT NULL,
    PRIMARY KEY (schedule,day,branch),
    FOREIGN KEY (schedule,effective) REFERENCES rules(schedule,effective)
);
CREATE INDEX IF NOT EXISTS occurrences_due ON occurrences(schedule,at_utc,day,branch);
CREATE TABLE IF NOT EXISTS recovery_books (
    schedule TEXT NOT NULL REFERENCES schedules(schedule),
    book TEXT NOT NULL,
    operator TEXT NOT NULL,
    mode TEXT NOT NULL,
    grace INTEGER NOT NULL,
    acknowledged_through TEXT NOT NULL,
    last_batch TEXT,
    PRIMARY KEY (schedule,book)
);
CREATE TABLE IF NOT EXISTS settlement_batches (
    schedule TEXT NOT NULL,
    book TEXT NOT NULL,
    batch TEXT NOT NULL,
    base TEXT NOT NULL,
    through TEXT NOT NULL,
    observed TEXT NOT NULL,
    PRIMARY KEY (schedule,book,batch),
    FOREIGN KEY (schedule,book) REFERENCES recovery_books(schedule,book)
);
CREATE TABLE IF NOT EXISTS settlements (
    schedule TEXT NOT NULL,
    book TEXT NOT NULL,
    day TEXT NOT NULL,
    branch INTEGER NOT NULL,
    at_utc TEXT NOT NULL,
    batch TEXT NOT NULL,
    action TEXT NOT NULL,
    PRIMARY KEY (schedule,book,day,branch),
    FOREIGN KEY (schedule,book,batch) REFERENCES settlement_batches(schedule,book,batch),
    FOREIGN KEY (schedule,day,branch) REFERENCES occurrences(schedule,day,branch)
);

CREATE TABLE action_specs(action TEXT PRIMARY KEY,schedule TEXT NOT NULL REFERENCES schedules,worker TEXT NOT NULL,target TEXT NOT NULL,units INTEGER NOT NULL);
CREATE TABLE action_allowances(action TEXT PRIMARY KEY REFERENCES action_specs,version INTEGER NOT NULL,ceiling INTEGER NOT NULL,spent INTEGER NOT NULL);
CREATE TABLE allowance_charges(ticket TEXT PRIMARY KEY,action TEXT NOT NULL REFERENCES action_specs,version INTEGER NOT NULL,units INTEGER NOT NULL);
CREATE TABLE handoffs(ticket TEXT PRIMARY KEY,action TEXT NOT NULL REFERENCES action_specs,day TEXT NOT NULL,branch INTEGER NOT NULL,book TEXT NOT NULL,batch TEXT NOT NULL,units INTEGER NOT NULL,state TEXT NOT NULL,started TEXT,finished TEXT,outcome_receipt TEXT,UNIQUE(action,day,branch));
CREATE TABLE execution_receipts(receipt TEXT PRIMARY KEY,ticket TEXT NOT NULL REFERENCES handoffs,kind TEXT NOT NULL,at TEXT NOT NULL,worker TEXT NOT NULL);
CREATE TABLE services(service TEXT PRIMARY KEY,inspector TEXT NOT NULL,state TEXT NOT NULL,last_at TEXT);
CREATE TABLE service_observations(receipt TEXT PRIMARY KEY,service TEXT NOT NULL REFERENCES services,at TEXT NOT NULL,state TEXT NOT NULL,evidence TEXT NOT NULL UNIQUE);
CREATE TABLE restoration_receipts(receipt TEXT PRIMARY KEY,service TEXT NOT NULL REFERENCES services,ticket TEXT NOT NULL UNIQUE REFERENCES handoffs,observation TEXT NOT NULL REFERENCES service_observations(receipt));
