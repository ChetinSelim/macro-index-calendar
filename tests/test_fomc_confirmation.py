from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from requests import HTTPError

from src.sources import fomc
from src.models import CATEGORIES, Event, SourceResult
from src.state import IntegrityError, reconcile
from src.calendar import build_calendar, validate_ics

CALENDAR = (Path(__file__).parents[1] / 'data/macro-fixtures/fomc.html').read_text()
MINUTES_URL = 'https://www.federalreserve.gov/monetarypolicy/fomcminutes20261028.htm'
# The old calendar fixture predates publication; append the now-published links.
CALENDAR += (f'<a href="{MINUTES_URL}">HTML</a>'
             '<a href="/monetarypolicy/files/fomcminutes20261028.pdf">PDF</a>')
# Minimal excerpt from the official October 2026 minutes; tests below vary dates.
AGREEMENT = ('It was agreed that the next meeting of the Committee would be held on '
             'Tuesday–Wednesday, December 8–9, 2026.')
NOW = datetime(2026, 12, 7, 20, tzinfo=timezone.utc)
HORIZON = date(2028, 5, 2)


def mock_sources(monkeypatch, text=AGREEMENT, blocked=False, calendar=CALENDAR):
    calls = []
    def get(url):
        if '/newsevents/' in url:
            month = datetime.strptime(url.split('/')[-1], '%Y-%B.htm')
            return SimpleNamespace(text=f'<div class="row-title"><h4>{month:%B %Y}</h4></div>')
        calls.append(url)
        if url == fomc.URL:
            return SimpleNamespace(text=calendar)
        if blocked:
            raise HTTPError('503 unavailable')
        assert url == MINUTES_URL
        return SimpleNamespace(content=f'<html><p>{text}</p></html>'.encode('utf-8'))
    monkeypatch.setattr(fomc, 'get', get)
    return calls


def result_set(fed, other=None):
    return [fed if c == 'fomc' else SourceResult(c, [other] if other and c == other.category else [], status='unavailable') for c in CATEGORIES]


def test_december_confirmation_preserves_uid_time_and_other_events(monkeypatch):
    calls = mock_sources(monkeypatch)
    initial = SourceResult('fomc', [e for e in fomc.parse(CALENDAR) if e.start.date() >= NOW.date()])
    other = Event('boe-example', 'boe', 'Unrelated policy decision', date(2026,12,17),
                  'https://www.bankofengland.co.uk/', 'Unrelated scheduled event must remain unchanged.')
    before = reconcile(result_set(initial, other), None, NOW, HORIZON)
    fed, = fomc.fetch(NOW.date(), HORIZON)
    after = reconcile(result_set(fed, other), before, NOW + timedelta(minutes=1), HORIZON)
    original = {r['uid']: r for r in before['events']}
    changed = [r for r in after['events'] if r['fingerprint'] != original[r['uid']]['fingerprint']]
    assert len(changed) == 1
    decision, = changed
    assert decision['uid'] == '2c952be7fbc89bfdea4fd289d83e90b4@macro-index-calendar'
    assert decision['start'] == '2026-12-09T14:00:00-05:00'
    assert decision['certainty'] == 'confirmed' and decision['sequence'] == 1
    assert MINUTES_URL in decision['description']
    assert 'tentative' not in decision['description']
    parsed = validate_ics(build_calendar(after['events'], NOW)).walk('VEVENT')
    live = next(e for e in parsed if str(e['UID']) == decision['uid'])
    assert str(live['SUMMARY']) == 'FOMC policy decision'
    assert str(live['STATUS']) == 'CONFIRMED'
    assert live.decoded('dtstart') == datetime(2026,12,9,19,tzinfo=ZoneInfo('Europe/London'))
    january = next(e for e in fed.events if e.start.date() == date(2027,1,27))
    assert january.certainty == 'provisional'
    assert calls == [fomc.URL, MINUTES_URL]  # HTML preferred; no needless PDF request.


@pytest.mark.parametrize('agreement,expected', [
    (AGREEMENT, date(2026,12,9)),
    (AGREEMENT.replace('December 8–9, 2026', 'January 26–27, 2027'), date(2027,1,27)),
    (AGREEMENT.replace('December 8–9, 2026', 'January 31–February 1, 2028'), date(2028,2,1)),
])
def test_explicit_confirmation_dates(agreement, expected):
    assert fomc.confirmed_next_date(agreement) == expected


def test_generic_tentative_note_does_not_confirm():
    with pytest.raises(ValueError, match='explicit'):
        fomc.confirmed_next_date('December 8–9, 2026. Each meeting date is tentative until confirmed at the preceding meeting.')


def test_date_disagreement_blocks_publication(monkeypatch):
    mock_sources(monkeypatch, text=AGREEMENT.replace('8–9', '9–10'))
    with pytest.raises(IntegrityError, match='disagree'):
        fomc.fetch(NOW.date(), HORIZON)


@pytest.mark.parametrize('blocked', [True, False])
def test_missing_confirmation_does_not_downgrade_verified_date(monkeypatch, blocked):
    mock_sources(monkeypatch)
    verified, = fomc.fetch(NOW.date(), HORIZON)
    before = reconcile(result_set(verified), None, NOW, HORIZON)
    # Either both sources fail or minutes links disappear; neither revokes confirmation.
    calendar = CALENDAR if blocked else CALENDAR.replace('fomcminutes20261028', 'removed20261028')
    mock_sources(monkeypatch, blocked=blocked, calendar=calendar)
    failed, = fomc.fetch(NOW.date(), HORIZON)
    assert failed.events[0].certainty == 'provisional'
    after = reconcile(result_set(failed), before, NOW + timedelta(minutes=1), HORIZON)
    decision = next(r for r in after['events'] if r['key'] == 'fomc:2026:meeting-8')
    assert decision['certainty'] == 'confirmed'
    assert decision['retained']
    assert decision['verified_at'] == NOW.isoformat()
    assert after['health']['fomc']['status'] == 'partial'


def test_confirmation_does_not_transfer_to_a_changed_date(monkeypatch):
    mock_sources(monkeypatch)
    verified, = fomc.fetch(NOW.date(), HORIZON)
    before = reconcile(result_set(verified), None, NOW, HORIZON)
    tentative = SourceResult('fomc', fomc.parse(CALENDAR))
    december = next(e for e in tentative.events if e.key == 'fomc:2026:meeting-8')
    december.start += timedelta(days=1)
    after = reconcile(result_set(tentative), before, NOW + timedelta(minutes=1), HORIZON)
    row = next(r for r in after['events'] if r['key'] == december.key)
    assert row['certainty'] == 'provisional'
    assert row['start'].startswith('2026-12-10')
