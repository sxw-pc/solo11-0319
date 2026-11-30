# Civil Calendar Trigger Bench

A local calendar adjudicator with three SQLite-backed subsystems. Civil adjudication resolves wall labels against explicit, revisioned offset transitions. Recurrence planning combines those results with versioned schedules and calendar exceptions. Settlement books decide how each authorized operator accounts for missed occurrences after a disruption.

## Run offline

Use Python 3.11 or later from the repository root. The workbench reads explicit offset rules and uses neither the host time-zone database nor the wall clock. It produces settlement records in SQLite and has no worker dispatch, leases, or queues.

```text
python -B -m civilbench --db calendar.sqlite demo
python -B -m civilbench --db calendar.sqlite snapshot
python -B -m civilbench --db calendar.sqlite audit
python -B -m unittest discover -s tests -v -t .
```

The demo resolves a skipped and shifted spring label and both branches of the autumn fold. A settlement request initially waits for more civil-date planning coverage. Once coverage extends, one authorized book preserves all missed occurrences and a second book coalesces earlier misses. Both retain explicit dispositions. The holiday exception remains visible in the plan as a void. Running the demo again against the same database returns the original decisions by command identity.

## Subsystems

| Entry | Commands | Business state |
| --- | --- | --- |
| civil | install, resolve | Immutable edition and UTC transition rows |
| recurrence | calendar, open, rule, plan, resource, reserve, reservations | Calendar editions and exceptions, schedule rules, plan horizon and occurrence branches, shared-resource reservations |
| settlement | authorize, settle, report | Operator books, cursors, recovery batches and per-occurrence decisions |

Each operation takes a stable command ID and a JSON object. An argument beginning with @ reads the object from a UTF-8 file. Each object in a scenario array includes id, action and data. Examine fixtures/demo.json for legal field names and fixture command order.

```text
python -B -m civilbench --db calendar.sqlite civil install local-zone @zone.json
python -B -m civilbench --db calendar.sqlite recurrence plan november @plan.json
python -B -m civilbench --db calendar.sqlite settlement settle restore-1 @settle.json
python -B -m civilbench --db calendar.sqlite scenario fixtures/recovery-prefix.json
```

## Civil and calendar rules

An edition specifies inclusive begins, exclusive ends, an initial UTC offset in minutes, and strictly increasing UTC changes. UTC labels use YYYY-MM-DDTHH:MM:SSZ. Local labels omit Z. Offsets are bounded by 14 hours in either direction and editions reject overlapping discontinuity windows. Near edition edges the resolver requires enough coverage to rule out an alternative offset candidate. This makes replay independent of external time-zone updates and keeps limited test editions explicit.

A forward gap can be skipped or moved forward by the actual offset change. A fold can select early, late or both. Branch 0 means the earlier occurrence when folded and branch 1 always means the later one, even for a late-only rule. Ordinary and shifted labels use branch 0. Gap skips and calendar closures have no UTC instant and remain queryable as distinct plan rows.

A calendar defines eligible weekdays, Monday 0 through Sunday 6. Date exceptions override the weekday filter for dates selected by recurrence. Daily and weekly rules use the effective local date as their interval anchor. Monthly rules use the effective month and a configured day of month. Months without the requested day produce no occurrence. Calendar editions and zone editions are immutable. Rules append strictly after the planned cursor. Planning advances an inclusive local-date horizon atomically, in spans of at most 366 days.

## Missed-tick settlement

The schedule steward issues a book for a unique operator with a frozen recovery policy and grace period in seconds. Each settlement supplies an explicit observation instant and covers a half-open UTC interval (base, through]. The base must match the book cursor and observation must be at or after through. The coverage check conservatively rules out a future plan date producing an earlier UTC occurrence using the maximum supported offset.

A tick exactly at the grace threshold is current. Each older tick receives a replay, coalesced, or expired action, depending on book policy. Coalescing keeps the latest eligible missed occurrence in the submitted settlement window, ordered by UTC then civil date and branch. Each book advances independently, so one book's settlement cannot settle another book's ticks. Recovery reads the committed batch's records using its original identity and operator.

## Shared-resource reservations

A maintenance intent is one civil label plus the rule revision that owns it. `fold=both` still
plans two independent occurrences; a reservation lets the intent be delivered by either of them at
most once. `recurrence.resource` installs up to two resources with an integer capacity and explicit
UTC slots. `recurrence.reserve` submits one batch of at most eight intents against one resource, and
`recurrence.plan` can record the same batch alongside planning. Candidate UTC instants come only
from the installed zone edition and the owning rule's calendar; a closed day, missing zone coverage,
a gap void, or an intent whose instants are not installed for the resource is recorded `unreserved`
with that reason and never moves to another day or invents a branch.

Batches are accounted jointly: acceptance is a maximum matching of every new intent plus every
still-open promise onto the discrete slots, so a constrained intent is not refused because a
flexible peer was greedily seated first, and no slot is promised beyond its integer capacity. A
`firm` contract fixes its instant when admitted and is immutable thereafter. A `deferred` contract
keeps its feasible candidate set open, so a later batch can still be admitted while the older
promise is guaranteed some slot. Settlement of an accepted intent selects one branch, freezes it,
and releases only that intent's other candidates; the chosen branch is the only one that becomes a
settlement tick. Settled occupancy and every unsettled promise stay feasible for later batches, and
audit replays all of it from the command journal.

## Replay and interruption

Successful decisions and domain refusals share a transactional command journal. Retrying an identical command reenacts its recorded response. A new command ID reevaluates against changed evidence. Audit uses a fresh database, replays every original command, and compares both the stored decisions and every persisted business table. It reports JSON differences and status 2 for a mismatch. Tests exercise invalid zone editions, immutable calendar revisions, missing planning horizon, process exit before settlement commit, cursor boundaries and tampered copies.

