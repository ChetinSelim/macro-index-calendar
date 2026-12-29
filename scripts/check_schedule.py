"""Read-only comparison of a saved public snapshot and a local build."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

from src.calendar import validate_ics
from src.state import _revision_fingerprint


def keyed(state):
    records = {row['key']: row for row in state['events']}
    if len(records) != len(state['events']) or len({r['uid'] for r in records.values()}) != len(records):
        raise ValueError('Repeated key or UID in calendar state')
    return records


def check_feed(folder, state):
    raw = (folder / 'calendar.ics').read_bytes()
    events = validate_ics(raw, len(state['events'])).walk('VEVENT')
    by_uid = {str(e['uid']): e for e in events}
    counts = Counter()
    for row in state['events']:
        uid = row['uid']
        item = by_uid.get(uid)
        if item is None or item['sequence'] != row['sequence']:
            raise ValueError(f'ICS identity or sequence differs for {uid}')
        counts[row['category']] += 1
        if row['all_day']:
            start = date.fromisoformat(row['start'])
            end = date.fromisoformat(row.get('through', row['start'])) + timedelta(days=1)
        else:
            start = datetime.fromisoformat(row['start']).astimezone(timezone.utc)
            end = start + timedelta(minutes=15)
        if item.decoded('DTSTART') != start or item.decoded('DTEND') != end:
            raise ValueError(f'ICS time or duration differs for {uid}')
        if (item['X-DATE-CERTAINTY'] != row['certainty'] or item['X-EVENT-PHASE'] != row['phase']
                or item['X-SOURCE-CATEGORY'] != row['category']
                or bool(row.get('retained')) != (item.get('X-SOURCE-RETAINED') == 'TRUE')
                or item.walk('VALARM')[0].decoded('TRIGGER') != -timedelta(days=1)):
            raise ValueError(f'ICS metadata or alarm differs for {uid}')
    health = json.loads((folder / 'health.json').read_text())
    if (health['categories'] != state['health'] or health['generated_at'] != state['generated_at']
            or counts != Counter({k: h['count'] for k, h in state['health'].items()})):
        raise ValueError('Health or category counts differ from calendar state')
    if json.loads((folder / 'changes.json').read_text()) != state['changes']:
        raise ValueError('Change log differs from calendar state')


def compare_membership(previous, archive, folder):
    """Check one upgrade, including old public rows without explicit UIDs."""
    from src import membership
    from src.membership_history import _values

    def keyed_reviews(data):
        rows = {membership.uid(row): row for row in data['reviews']}
        if len(rows) != len(data['reviews']):
            raise ValueError('Duplicate membership UID')
        return rows

    old, new = keyed_reviews(previous), keyed_reviews(archive)
    if old.keys() - new.keys():
        raise ValueError('Lost a prior membership UID')
    if json.loads((folder / 'membership.json').read_text()) != archive:
        raise ValueError('Membership JSON differs from state')
    if (folder / 'membership.html').read_text() != membership.render(archive):
        raise ValueError('Membership page differs from state')
    raw = (folder / 'membership.ics').read_bytes()
    # Compare the actual wire format too. The ICS reader decodes %2C in
    # provider links, making parsed URL strings unsuitable for exact checks.
    if raw != membership.calendar(archive):
        raise ValueError('Membership ICS differs from state')
    items = {str(e['uid']): e for e in validate_ics(raw, len(new)).walk('VEVENT')}
    added, revisions = [], []
    for uid, row in new.items():
        event = items.get(uid)
        start = date.fromisoformat(row['date'])
        seq = row.get('sequence', 0)
        if (event is None or event.get('sequence', 0) != seq
                or event.decoded('DTSTART') != start or event.decoded('DTEND') != start + timedelta(days=1)
                or event.walk('VALARM')[0].decoded('TRIGGER') != -timedelta(days=1)
                or (event.get('STATUS') == 'TENTATIVE') != row.get('disputed', False)):
            raise ValueError(f'Membership ICS differs for {uid}')
        entry = dict(index=row['index'], date=row['date'], uid=uid)
        if uid not in old:
            if seq or row.get('history'):
                raise ValueError(f'New membership entry has prior revisions: {uid}')
            added.append(entry)
            continue
        prior = old[uid]
        before, after = _values(prior), _values(row)
        fields = [key for key in before if before[key] != after[key]]
        if seq != prior.get('sequence', 0) + int(bool(fields)):
            raise ValueError(f'Unexpected membership sequence for {uid}')
        history, prior_history = row.get('history', []), prior.get('history', [])
        if fields:
            if (not history or history[:-1] != prior_history or _values(history[-1]) != before
                    or history[-1]['sequence'] != prior.get('sequence', 0)):
                raise ValueError(f'Lost membership revision history for {uid}')
            revisions.append(dict(entry, fields=fields, sequence=seq))
        elif history != prior_history:
            raise ValueError(f'Unexpected membership history change for {uid}')
    return dict(total=len(new), unchanged=len(old) - len(revisions), added=added, revisions=revisions)


def compare(previous, folder):
    state = json.loads((folder / 'state.json').read_text())
    old, new = keyed(previous), keyed(state)
    check_feed(folder, state)
    revisions = []
    common = old.keys() & new.keys()
    for key in sorted(common):
        before, after = old[key], new[key]
        if before['uid'] != after['uid']:
            raise ValueError(f'UID changed for {key}')
        changed = _revision_fingerprint(before) != _revision_fingerprint(after)
        if after['sequence'] != before['sequence'] + int(changed):
            raise ValueError(f'Unexpected sequence for {key}')
        if changed:
            fields = ('start', 'through', 'phase', 'certainty', 'title', 'sequence')
            revisions.append({'key': key, 'uid': after['uid'], 'changes': {
                field: [before.get(field), after.get(field)] for field in fields
                if before.get(field) != after.get(field)}})
    report = dict(total=len(new), unchanged=len(common) - len(revisions), revisions=revisions,
                added=sorted(new.keys() - old.keys()), removed=sorted(old.keys() - new.keys()))
    if 'membership' in previous and 'membership' not in state:
        raise ValueError('Missing membership archive')
    if 'membership' in state:
        report['membership'] = compare_membership(previous.get('membership', {'reviews': []}),
                                                   state['membership'], folder)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('previous', type=Path, help='state.json used as --previous for this build')
    parser.add_argument('folder', type=Path, help='local --output directory')
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.previous.read_text()), args.folder), indent=2))
