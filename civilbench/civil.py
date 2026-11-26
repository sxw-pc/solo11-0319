from datetime import timedelta

from .input import choice, identity, integer, one, require
from .labels import local, stamp, z


GAPS = ('skip', 'shift')
FOLDS = ('early', 'late', 'both')
MAX_OFFSET = 14 * 60


def zone_record(db, zone, revision):
    identity(zone)
    integer(revision, 1)
    return one(db, 'SELECT * FROM zones WHERE zone=? AND revision=?', (zone, revision),
               'unknown_zone_revision')


def install_zone(db, zone, revision, begins, ends, initial_offset, changes):
    identity(zone)
    integer(revision, 1)
    integer(initial_offset, -MAX_OFFSET, MAX_OFFSET)
    left, right = stamp(begins), stamp(ends)
    require(left < right, 'invalid_zone_range')
    require(isinstance(changes, list) and len(changes) <= 4096, 'invalid_transitions')
    previous_at, previous_offset = left, initial_offset
    rows, windows = [], []
    for change in changes:
        require(isinstance(change, dict) and set(change) == {'at', 'offset'}, 'invalid_transition')
        at = stamp(change['at'])
        offset = integer(change['offset'], -MAX_OFFSET, MAX_OFFSET)
        require(previous_at < at < right and offset != previous_offset, 'invalid_transition_order')
        before = at + timedelta(minutes=previous_offset)
        after = at + timedelta(minutes=offset)
        windows.append(tuple(sorted((before, after))))
        rows.append((zone, revision, change['at'], offset))
        previous_at, previous_offset = at, offset
    windows.sort()
    require(all(right <= next_left for (_, right), (next_left, _) in zip(windows, windows[1:])),
            'overlapping_transition_windows')
    require(not db.execute('SELECT 1 FROM zones WHERE zone=? AND revision=?', (zone, revision)).fetchone(),
            'zone_revision_exists')
    db.execute('INSERT INTO zones VALUES (?,?,?,?,?)', (zone, revision, begins, ends, initial_offset))
    db.executemany('INSERT INTO transitions VALUES (?,?,?,?)', rows)
    return {'status': 'zone_installed', 'revision': revision, 'transitions': len(rows)}


def periods(db, record):
    start, offset = stamp(record['begins']), record['initial_offset']
    result = []
    for row in db.execute('SELECT at_utc,offset_after FROM transitions WHERE zone=? AND revision=? ORDER BY at_utc',
                          (record['zone'], record['revision'])):
        end = stamp(row['at_utc'])
        result.append((start, end, offset))
        start, offset = end, row['offset_after']
    result.append((start, stamp(record['ends']), offset))
    return result


def candidates(window, label):
    # Full coverage means neither a candidate nor a local discontinuity can be hidden outside the edition.
    bound = timedelta(minutes=MAX_OFFSET)
    require(window[0][0] <= label - bound and label + bound < window[-1][1], 'outside_zone_coverage')
    result = []
    for start, end, minutes in window:
        instant = label - timedelta(minutes=minutes)
        if start <= instant < end:
            result.append(instant)
    return result


def resolve(window, label, gap, fold):
    found = candidates(window, label)
    if len(found) == 1:
        return [{'branch': 0, 'at_utc': z(found[0]), 'cause': 'unique'}]
    if len(found) == 2:
        branches = [{'branch': index, 'at_utc': z(instant), 'cause': f'fold_{side}'}
                    for index, (instant, side) in enumerate(zip(found, ('early', 'late')))]
        return branches if fold == 'both' else [branches[fold == 'late']]
    require(not found, 'invalid_fold_multiplicity')
    if gap == 'skip':
        return [{'branch': 0, 'at_utc': None, 'cause': 'gap_skipped'}]
    for (_, at, before), (_, end, after) in zip(window, window[1:]):
        low, high = at + timedelta(minutes=before), at + timedelta(minutes=after)
        if low <= label < high:
            instant = label - timedelta(minutes=before)
            require(instant < end, 'shift_crosses_transition')
            return [{'branch': 0, 'at_utc': z(instant), 'cause': 'gap_shifted'}]
    require(False, 'unresolved_local_label')


def adjudicate(db, zone, revision, label, gap, fold):
    record = zone_record(db, zone, revision)
    choice(gap, GAPS)
    choice(fold, FOLDS)
    return {'status': 'local_adjudicated', 'branches': resolve(periods(db, record), local(label), gap, fold)}


HANDLERS = {'civil.install': install_zone, 'civil.resolve': adjudicate}

