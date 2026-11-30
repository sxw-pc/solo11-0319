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

CREATE TABLE IF NOT EXISTS resources (
    resource TEXT PRIMARY KEY,
    capacity INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS resource_slots (
    resource TEXT NOT NULL REFERENCES resources(resource),
    at_utc TEXT NOT NULL,
    PRIMARY KEY (resource,at_utc)
);
CREATE TABLE IF NOT EXISTS reservation_batches (
    batch TEXT PRIMARY KEY,
    contract TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reservation_intents (
    schedule TEXT NOT NULL,
    batch TEXT NOT NULL,
    day TEXT NOT NULL,
    effective TEXT NOT NULL,
    resource TEXT NOT NULL,
    contract TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    slot TEXT,
    branch INTEGER,
    PRIMARY KEY (schedule,batch,day,effective),
    FOREIGN KEY (batch) REFERENCES reservation_batches(batch),
    FOREIGN KEY (resource) REFERENCES resources(resource)
);
CREATE TABLE IF NOT EXISTS reservation_candidates (
    schedule TEXT NOT NULL,
    batch TEXT NOT NULL,
    day TEXT NOT NULL,
    effective TEXT NOT NULL,
    branch INTEGER NOT NULL,
    at_utc TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (schedule,batch,day,effective,branch),
    FOREIGN KEY (schedule,batch,day,effective)
        REFERENCES reservation_intents(schedule,batch,day,effective)
);
