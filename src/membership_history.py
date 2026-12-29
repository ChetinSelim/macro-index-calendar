"""Revision tracking for the separate index-membership subscription.

A notice may describe several effective dates. Date and URL are safe identities
only at first publication. Keep that original UID after a supported correction.
"""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import re
from urllib.parse import urlsplit

FIELDS = ('index', 'date', 'announced', 'links', 'added', 'removed', 'note')
UID_SUFFIX = '@membership.macro-index-calendar'

# This release explicitly reports completed trading at the close. A dated
# schedule, a final list or a same-day announcement alone cannot do that.
DECEMBER_COMPLETION = (
    'https://www.lseg.com/en/about-us/new-at-lseg/'
    'apple-reclaims-top-spot-in-the-russell-100-following-the-semi-annual-russell-reconstitution'
)


def uid(row):
    if 'uid' in row:
        return row['uid']
    raw = row['index'] + row['date'] + row['links'][0]
    return sha256(raw.encode()).hexdigest() + UID_SUFFIX


def _values(row):
    return {**{field: row[field] for field in FIELDS}, 'disputed': row.get('disputed', False)}


def _validate(row, indexes):
    if not isinstance(row.get('disputed', False), bool):
        raise ValueError('Invalid dispute marker')
    if row['index'] not in indexes or not row['links']:
        raise ValueError('Invalid membership notice')
    for link in row['links']:
        parts = urlsplit(link)
        if parts.scheme != 'https' or not parts.hostname or parts.username is not None:
            raise ValueError('Invalid membership source')
    effective = date.fromisoformat(row['date'])
    if row['announced'] and date.fromisoformat(row['announced']) > effective:
        raise ValueError('Announcement after effective date')
    if not re.fullmatch(r'[0-9a-f]{64}' + re.escape(UID_SUFFIX), uid(row)):
        raise ValueError('Invalid membership UID')
    if not isinstance(row.get('sequence', 0), int) or row.get('sequence', 0) < 0:
        raise ValueError('Invalid membership sequence')


def _apply_evidence(row, seed, today):
    """A dated, reviewed retrospective confirms the cycle only, never individual names."""
    row.pop('implementation_evidence', None)
    evidence = seed.get('implementation_evidence')
    if not evidence:
        return
    parts = urlsplit(evidence['url'])
    effective = date.fromisoformat(row['date'])
    reviewed = date.fromisoformat(evidence['reviewed_on'])
    published = date.fromisoformat(evidence['published_on']) if evidence.get('published_on') else None
    same_day_recap = (published == effective == date(2026, 12, 11)
                      and evidence['url'] == DECEMBER_COMPLETION)
    if (row['index'] != 'Russell 3000' or evidence['scope'] != 'cycle'
            or evidence['date'] != row['date'] or row.get('disputed')
            or parts.scheme != 'https' or parts.netloc != 'www.lseg.com'
            or reviewed <= effective or (published and not effective < published <= reviewed and not same_day_recap)
            or (evidence['url'] == DECEMBER_COMPLETION and not same_day_recap)):
        raise ValueError('Invalid retrospective implementation evidence')
    if reviewed <= today:
        row['implementation_evidence'] = dict(evidence)


def _symbols(row):
    """Match only explicit, directional ticker lists, never name fragments."""
    if row['index'] not in ('Nasdaq-100', 'S&P 500'):
        return None
    moves = []
    for side in ('added', 'removed'):
        for name in row[side]:
            match = re.search(r'\(([A-Z][A-Z0-9.-]{0,11})\)$', name)
            if not match:
                return None
            moves.append((side, match[1]))
    return tuple(sorted(moves)) or None


def _revision(old, incoming, now, origin):
    values = _values(incoming)
    if old:
        for side in ('added', 'removed'):
            if sorted(old[side]) == sorted(values[side]):
                values[side] = old[side]  # order alone is not a schedule change
    row = dict(old or {}, **values, origin=origin)
    if not row['disputed']:
        del row['disputed']
    row['uid'] = uid(old or values)
    row['sequence'] = old.get('sequence', 0) if old else 0
    if old and _values(old) != values:
        entry = dict(_values(old), sequence=row['sequence'], replaced_at=now,
                     origin=old.get('origin', 'archive'), observed=old.get('observed'))
        row['history'] = old.get('history', []) + [entry]
        row['sequence'] += 1
        row['modified'] = now
        row.pop('observed', None)
    if origin == 'provider':
        row['observed'] = now
        if not old:
            row['modified'] = now
    return row


def _safe_batches(live, checks, records, flag):
    """A partial multi-day table must not move one leg onto another."""
    batches = defaultdict(list)
    for row in live:
        _validate(row, checks)
        batch = batches[row['index'], row['links'][0]]
        if row not in batch:
            batch.append(row)
    for (index, url), batch in batches.items():
        prior = [r for r in records.values() if r['index'] == index and r['links'][0] == url]
        dates = {row['date'] for row in batch}
        moves = [m for row in batch if (m := _symbols(row))]
        if len(dates) != len(batch) or len(set(moves)) != len(moves):
            flag(index, 'conflicting rows for the same notice')
            continue
        if any(r['date'] not in dates and _symbols(r) not in moves for r in prior):
            flag(index, 'cannot match every prior effective date')
            continue
        if any(_symbols(r) and _symbols(r) == _symbols(row) and r['date'] != row['date']
               and r['date'] in dates for row in batch for r in prior):
            flag(index, 'ambiguous date reassignment')
            continue
        yield from batch


def reconcile_reviews(existing, seeds, live, now, checks):
    """Return the archive and add diagnostics for unsafe automatic changes."""
    records = {}
    stamp = now.isoformat()
    for row in existing:
        _validate(row, checks)
        key = uid(row)
        if key in records:
            raise ValueError('Duplicate archived membership UID')
        records[key] = dict(row, uid=key, sequence=row.get('sequence', 0),
                            origin=row.get('origin', 'archive'))
        # Only the currently reviewed evidence set may grant confirmation.
        records[key].pop('implementation_evidence', None)

    def matches(incoming):
        return [r for r in records.values() if r['index'] == incoming['index']
                and r['links'][0] == incoming['links'][0]]

    def mirrors(incoming):
        moves = _symbols(incoming)
        if not moves:
            return []
        return [r for r in records.values() if r['index'] == incoming['index']
                and r['date'] == incoming['date'] and _symbols(r) == moves]

    def overlaps(incoming, key):
        symbols = {ticker for _, ticker in _symbols(incoming) or ()}
        return bool(symbols) and any(
            r['index'] == incoming['index'] and r['date'] == incoming['date']
            and uid(r) != key and any(ticker in symbols for _, ticker in _symbols(r) or ())
            for r in records.values())

    def flag(index, reason):
        if reason not in checks[index]:
            checks[index] += ' · Review required: ' + reason

    reviewed = set()
    for row in seeds:
        _validate(row, checks)
        # A human-reviewed correction can explicitly name the original event.
        key = row.get('supersedes', uid(row))
        old = records.get(key)
        if old is None and 'supersedes' not in row:
            # The reviewed copy may come from a different wire service.
            # Preserve the published source and UID when the facts agree.
            same = mirrors(row)
            if len(same) > 1:
                raise ValueError('Ambiguous reviewed correction. Identify the original UID.')
            if same:
                old = same[0]
                key = uid(old)
                if old['links'][0] != row['links'][0] and not row.get('disputed'):
                    row = dict(row, links=old['links'])
        if old and old['index'] != row['index']:
            raise ValueError('Cross-index membership correction')
        if key in reviewed:
            raise ValueError('Duplicate reviewed membership identity')
        if overlaps(row, key):
            flag(row['index'], 'overlapping constituents across notices')
            continue
        updated = _revision(old, row, stamp, 'reviewed')
        updated['uid'] = key
        _apply_evidence(updated, row, now.date())
        _validate(updated, checks)
        records[key] = updated
        reviewed.add(key)

    for incoming in _safe_batches(live, checks, records, flag):
        index = incoming['index']
        if any(r['index'] == index and any(v['links'][0] == incoming['links'][0]
               and v['date'] == incoming['date'] for v in r.get('history', []))
               and r['links'][0] != incoming['links'][0] for r in records.values()):
            flag(index, 'superseded source returned')
            continue
        same_source = matches(incoming)
        exact = [r for r in same_source if r['date'] == incoming['date']]
        moves = _symbols(incoming)
        same_moves = [r for r in same_source if moves and _symbols(r) == moves]
        if len(exact) > 1 or len(same_moves) > 1:
            flag(index, 'ambiguous notice identity')
            continue
        old = next(iter(exact or same_moves), None)
        if old is None and mirrors(incoming):
            continue
        if index == 'Russell 3000' and not old and any(
                r['index'] == index and r['date'][:7] == incoming['date'][:7]
                for r in records.values()):
            flag(index, 'new final list links for an archived cycle')
            continue
        if overlaps(incoming, uid(old) if old else None):
            flag(index, 'overlapping constituents across notices')
            continue
        if old:
            if uid(old) in reviewed:
                # Curated subsets and notes must survive machine extraction.
                if old['date'] != incoming['date']:
                    flag(index, 'provider date conflicts with reviewed record')
                elif moves and _symbols(old) != moves:
                    flag(index, 'provider constituents conflict with reviewed record')
                elif old.get('disputed'):
                    flag(index, 'provider timing needs clarification')
                else:
                    old['observed'] = stamp
                continue
            if old['announced'] and (not incoming['announced'] or incoming['announced'] < old['announced']):
                flag(index, 'older or undated revision')
                continue
            if any(old[side] and len(incoming[side]) < len(old[side]) for side in ('added', 'removed')):
                flag(index, 'incomplete replacement table')
                continue
            if any(_values(v) == _values(incoming) or (
                    v['date'] == incoming['date'] != old['date'] and _symbols(v) == moves
                    and (incoming['announced'] or '') <= (old['announced'] or ''))
                   for v in old.get('history', [])):
                flag(index, 'superseded revision returned')
                continue
        updated = _revision(old, incoming, stamp, 'provider')
        if old and old['date'] != updated['date']:
            updated.pop('implementation_evidence', None)
        if not old and updated['uid'] in records:
            flag(index, 'original event date reused')
            continue
        records[updated['uid']] = updated
    return sorted(records.values(), key=lambda row: row['date'], reverse=True)
