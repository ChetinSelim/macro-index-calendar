"""Source availability changes should not simulate a schedule revision."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from src.calendar import build_calendar, validate_ics
from src.models import CATEGORIES, Event, SourceResult
from src.sources import bls
from src.state import reconcile

NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
END = date(2028, 5, 31)
REVIEW = Event('msci:2027-02:effective', 'msci', 'MSCI February review',
               date(2027, 3, 1), 'https://www.msci.com/example',
               'Official effective date for the February review.', phase='effective')


def advance(source, previous=None, hours=0):
    results = [source if c == source.category else SourceResult(c, status='unavailable')
               for c in CATEGORIES]
    return reconcile(results, previous, NOW + timedelta(hours=hours), END)


def event(state):
    return validate_ics(build_calendar(state['events'], NOW), 1).walk('VEVENT')[0]


def test_repeated_loss_and_recovery_are_health_changes_only():
    live = SourceResult('msci', [REVIEW])
    missing = SourceResult('msci', status='unavailable')
    start = advance(live)
    first = advance(missing, start, 1)
    second = advance(missing, first, 2)
    recovered = advance(live, second, 3)
    repeated = advance(live, recovered, 4)
    assert event(first)['X-SOURCE-RETAINED'] == 'TRUE'
    assert 'X-SOURCE-RETAINED' not in event(recovered)
    assert event(first).to_ical() == event(second).to_ical()
    assert event(recovered).to_ical() == event(repeated).to_ical()
    assert event(first).decoded('LAST-MODIFIED') == NOW + timedelta(hours=1)
    assert event(recovered).decoded('LAST-MODIFIED') == NOW + timedelta(hours=3)
    assert first['health']['msci']['last_success'] == NOW.isoformat()
    assert repeated['health']['msci']['last_success'] == (NOW + timedelta(hours=4)).isoformat()
    for state in (start, first, second, recovered, repeated):
        assert not state['changes']
        assert event(state)['uid'] == event(start)['uid']
        assert event(state)['sequence'] == 0


@pytest.mark.parametrize('category', ['nfp', 'cpi'])
def test_bls_seed_to_live_does_not_reschedule_same_release(category):
    stamp = '2026-11-02T18:32:34Z'
    fresh = bls._event(category, '2026-12', datetime(2027, 1, 8, 8, 30, tzinfo=bls.NY), bls.URLS[category])
    archived = replace(fresh, description=fresh.description + bls.review_note(stamp))
    old = advance(SourceResult(category, [archived], status='partial', verified_at=stamp))
    live = advance(SourceResult(category, [fresh]), old, 1)
    assert not live['changes'] and event(live)['sequence'] == 0
    assert event(live)['uid'] == event(old)['uid']
    assert 'Offline official schedule' in event(old)['description']
    assert 'Offline official schedule' not in event(live)['description']
    assert live['events'][0]['verified_at'] != stamp


@pytest.mark.parametrize('change', [
    dict(start=REVIEW.start + timedelta(days=1)), dict(certainty='provisional'),
    dict(title='MSCI revised review title'), dict(description='Official change in implementation timing.'),
])
def test_correction_after_outage_advances_sequence_exactly_once(change):
    old = advance(SourceResult('msci', [REVIEW]))
    outage = advance(SourceResult('msci', status='unavailable'), old, 1)
    corrected = SourceResult('msci', [replace(REVIEW, **change)])
    new = advance(corrected, outage, 2)
    repeat = advance(corrected, new, 3)
    assert len(repeat['changes']) == 1
    assert event(old)['uid'] == event(new)['uid']
    assert event(new)['sequence'] == event(repeat)['sequence'] == 1
    assert event(new).to_ical() == event(repeat).to_ical()


def test_archive_shortcut_is_metadata_but_actual_membership_changes_are_material():
    old = advance(SourceResult('msci', [REVIEW]))
    outage = advance(SourceResult('msci', status='unavailable'), old, 1)
    link = '\nIndex membership history: https://example.org/index/membership.html'
    linked = replace(REVIEW, description=REVIEW.description + link)
    initial = advance(SourceResult('msci', [linked]), outage, 2)
    assert initial['changes'] == [] and event(initial)['sequence'] == 0
    assert link in event(initial)['description']
    named = replace(linked, description=linked.description + '\nAdded — Sample Inc. (SAM)')
    revised = advance(SourceResult('msci', [named]), initial, 3)
    assert event(revised)['sequence'] == 1 and len(revised['changes']) == 1


def test_russell_edition_only_refresh_does_not_change_sequence():
    from src.sources import russell
    current = russell.calculate(NOW.date(), END)[0]
    previous = replace(current, description=current.description.replace(russell.CITATION, russell.OLD_CITATION))
    initial = advance(SourceResult('russell', [previous]))
    updated = advance(SourceResult('russell', [current]), initial, 1)
    assert event(updated)['sequence'] == 0 and not updated['changes']
    assert 'Appendix E' in event(updated)['description']
    edited = replace(current, description=current.description.replace('fourth Friday', 'third Friday'))
    modified = advance(SourceResult('russell', [edited]), updated, 2)
    assert event(modified)['sequence'] == 1
