"""Regression checks for the read-only comparison of both public feeds."""
import json
from datetime import datetime, timezone

import pytest

from scripts.check_schedule import compare_membership
from src import membership
from src.membership_history import reconcile_reviews


def sample():
    return dict(index=membership.SP, date='2027-01-04', announced='2026-12-29',
                links=['https://example.org/news/one%2C-two'],
                added=['Example (EX)'], removed=['Retiring (OLD)'], note='Before market open.')


def corrected():
    now = datetime(2026, 12, 29, 22, tzinfo=timezone.utc)
    old = sample()
    checks = {k: 'checked' for k in membership.SITES}
    rows = reconcile_reviews([old], [], [dict(old, date='2027-01-05')], now, checks)
    return dict(reviews=rows, checks=checks, checked=now.isoformat())


def save(folder, archive):
    (folder / 'membership.json').write_text(json.dumps(archive))
    (folder / 'membership.html').write_text(membership.render(archive))
    (folder / 'membership.ics').write_bytes(membership.calendar(archive))


@pytest.mark.parametrize('fault', ['history', 'sequence', 'identity', 'edited_history', 'page', 'feed', 'json'])
def test_reject_inconsistent_archive_and_public_files(tmp_path, fault):
    prior = dict(reviews=[sample()])
    archive = corrected()
    row, = archive['reviews']
    if fault == 'history':
        row.pop('history')
    elif fault == 'sequence':
        row['sequence'] += 1
    elif fault == 'identity':
        row['uid'] = 'changed@example.org'
    elif fault == 'edited_history':
        row['history'][0]['removed'] = []
    save(tmp_path, archive)
    if fault == 'page':
        (tmp_path / 'membership.html').write_text('wrong archive')
    elif fault == 'feed':
        (tmp_path / 'membership.ics').write_bytes(membership.calendar(prior))
    elif fault == 'json':
        (tmp_path / 'membership.json').write_text(json.dumps(prior))
    with pytest.raises(ValueError):
        compare_membership(prior, archive, tmp_path)


def test_percent_encoded_link_does_not_hide_a_revision(tmp_path):
    archive = corrected()
    save(tmp_path, archive)
    result = compare_membership(dict(reviews=[sample()]), archive, tmp_path)
    assert result['revisions'][0]['fields'] == ['date']
    assert compare_membership(archive, archive, tmp_path)['unchanged'] == 1
