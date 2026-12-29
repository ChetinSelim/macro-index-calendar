"""Fed monthly listing fixtures are minimal excerpts, never inferred release dates."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from src.calendar import build_calendar, validate_ics
from src.main import publish
from src.models import CATEGORIES, SourceResult
from src.sources import fomc
from src.sources.fomc_minutes import month_url, parse_month
from src.state import IntegrityError, reconcile

FED = Path('data/macro-fixtures/fomc.html').read_text()
DECISIONS = {e.start.date(): e for e in fomc.parse(FED)}
NOW = datetime(2026, 12, 28, 17, tzinfo=timezone.utc)
DEC = NOW.date()
JAN = date(2027, 1, 1)
HORIZON = date(2028, 5, 1)
# https://www.federalreserve.gov/newsevents/2026-december.htm
ROW = '''<div class="row">
  <div class="col-xs-2"><p>2:00 p.m.</p></div>
  <div class="col-xs-7"><p>FOMC Minutes</p><p><p>Meeting of December 8-9</p></p></div>
  <div class="col-xs-3"><p>30</p></div>
</div>'''


def page(month, row=''):
    return f'<div class="row-title"><h4>{month:%B %Y}</h4></div>{row}'


def fetch(monkeypatch, row=ROW, january='', horizon=HORIZON):
    responses = {fomc.URL: FED, month_url(DEC): page(DEC, row), month_url(JAN): page(JAN, january)}
    def get(url):
        if url == month_url(DEC) and row is None:
            raise OSError('monthly calendar offline')
        return SimpleNamespace(text=responses[url])
    monkeypatch.setattr(fomc, 'get', get)
    result, = fomc.fetch(DEC, horizon)
    return result


def snapshot(result, prior=None, now=NOW, horizon=HORIZON):
    sources = [result if c == 'fomc' else SourceResult(c, status='unavailable') for c in CATEGORIES]
    return reconcile(sources, prior, now, horizon)


def minutes(state):
    release, = [e for e in state['events'] if e['phase'] == 'minutes']
    return release


def test_official_minutes_do_not_change_any_decision(monkeypatch):
    decisions = [e for day, e in DECISIONS.items() if DEC <= day <= HORIZON]
    baseline = snapshot(SourceResult('fomc', decisions))
    fed = fetch(monkeypatch)
    assert fed.status == 'ok'
    state = snapshot(fed, baseline)
    assert [r for r in state['events'] if r['phase'] != 'minutes'] == baseline['events']
    assert all(e['certainty'] == 'provisional' for e in baseline['events'])
    release = minutes(state)
    assert release['key'] == 'fomc:2026:meeting-8:minutes'
    assert release['certainty'] == 'confirmed'
    assert release['source_url'] == month_url(DEC)
    assert release['start'] == '2026-12-30T14:00:00-05:00'
    calendar = validate_ics(build_calendar(state['events'], NOW), len(decisions) + 1)
    event, = [e for e in calendar.walk('VEVENT') if e['X-EVENT-PHASE'] == 'minutes']
    assert event['SUMMARY'] == 'FOMC minutes release'
    assert event['STATUS'] == 'CONFIRMED'
    assert event.decoded('DTSTART') == datetime(2026, 12, 30, 19, tzinfo=timezone.utc)
    assert event.walk('VALARM')[0].decoded('TRIGGER') == -timedelta(days=1)


def test_release_reschedule_keeps_uid_increments_sequence(monkeypatch):
    before = snapshot(fetch(monkeypatch))
    moved = ROW.replace('30</p>', '31</p>').replace('2:00 p.m.', '1:15 p.m.')
    after = snapshot(fetch(monkeypatch, moved), before, NOW + timedelta(minutes=5))
    assert minutes(before)['uid'] == minutes(after)['uid']
    assert minutes(after)['sequence'] == 1
    assert minutes(after)['start'] == '2026-12-31T13:15:00-05:00'


@pytest.mark.parametrize('row', [None, '', ROW.replace('2:00 p.m.', 'TBA'),
                                  ROW + ROW.replace('30</p>', '31</p>')])
def test_release_disappears_or_becomes_uncertain(monkeypatch, row):
    horizon = date(2027, 1, 30)  # one decision and one minutes event
    before = snapshot(fetch(monkeypatch, horizon=horizon), horizon=horizon)
    after = snapshot(fetch(monkeypatch, row, horizon=horizon), before, NOW + timedelta(minutes=3), horizon)
    assert after['health']['fomc']['status'] == 'partial'
    assert minutes(after)['retained']
    assert minutes(after)['verified_at'] == minutes(before)['verified_at']
    assert minutes(after)['uid'] == minutes(before)['uid']
    assert len(after['events']) == 2


def test_no_calendar_entry_means_no_projection(monkeypatch):
    fed = fetch(monkeypatch, '')
    assert fed.events and not any(e.phase == 'minutes' for e in fed.events)
    assert all(e.certainty == 'provisional' for e in fed.events)


def test_announced_next_month_release_and_horizon(monkeypatch):
    january = ROW.replace('30</p>', '4</p>')
    assert minutes(snapshot(fetch(monkeypatch, '', january)))['start'].startswith('2027-01-04')
    short = fetch(monkeypatch, '', january, date(2027, 1, 3))
    assert not short.events
    conflict = fetch(monkeypatch, ROW, january)
    assert conflict.status == 'partial' and not any(e.phase == 'minutes' for e in conflict.events)


@pytest.mark.parametrize('invalid', [
    ROW.replace('December 8-9', 'December 9-10'),
    ROW.replace('2:00 p.m.', ''),
    ROW.replace('30</p>', '30, 31</p>'),
    ROW.replace('FOMC Minutes', 'FOMC Minutes (tentative)'),
    ROW.replace('2:00 p.m.', '2:00 p.m. approximate'),
    ROW.replace('30</p>', '9</p>'),
])
def test_no_guessing_invalid_minutes_rows(invalid):
    with pytest.raises(ValueError):
        parse_month(page(DEC, invalid), DEC, DECISIONS)


def test_month_identity_and_daylight_saving():
    with pytest.raises(ValueError):
        parse_month(page(JAN, ROW), DEC, DECISIONS)
    july = date(2026, 7, 1)
    row = ROW.replace('December 8-9', 'June 16–17').replace('30</p>', '8</p>')
    event, = parse_month(page(july, row + row), july, DECISIONS)
    assert event.start.astimezone(timezone.utc) == datetime(2026, 7, 8, 18, tzinfo=timezone.utc)


def test_minutes_cannot_mask_major_loss_of_decisions(monkeypatch):
    fed = fetch(monkeypatch)
    before = snapshot(fed)
    fed.events = [e for e in fed.events if e.phase == 'minutes'] + fed.events[:6]
    with pytest.raises(IntegrityError, match='lost'):
        snapshot(fed, before)


def test_whole_fed_outage_retains_then_expires_minutes(monkeypatch):
    before = snapshot(fetch(monkeypatch))
    failed = SourceResult('fomc', status='unavailable', notes=['Fed unavailable'])
    after = snapshot(failed, before, NOW + timedelta(days=1))
    assert minutes(after)['verified_at'] == minutes(before)['verified_at']
    assert all(e['retained'] for e in after['events'])
    expired = snapshot(failed, after, NOW + timedelta(days=3))
    assert all(e['phase'] != 'minutes' for e in expired['events'])


def test_unpublished_next_month_calendar_does_not_weaken_current_release(monkeypatch):
    from requests import HTTPError

    def get(url):
        if url == month_url(JAN):
            raise HTTPError(response=SimpleNamespace(status_code=404))
        return SimpleNamespace(text={fomc.URL: FED, month_url(DEC): page(DEC, ROW)}[url])

    monkeypatch.setattr(fomc, 'get', get)
    result, = fomc.fetch(DEC, HORIZON)
    assert result.status == 'ok'
    assert minutes(snapshot(result))['certainty'] == 'confirmed'
    assert any('January 2027 calendar not yet available' in note for note in result.notes)


def test_generated_site_and_feed_survive_monthly_outage(tmp_path, monkeypatch):
    baseline = snapshot(fetch(monkeypatch, ''))
    fresh = snapshot(fetch(monkeypatch), baseline)
    outage = snapshot(fetch(monkeypatch, None), fresh, NOW + timedelta(hours=1))

    def identity(r):
        return r['uid'], r['start'], r['sequence']

    decisions = {identity(r) for r in baseline['events']}
    release = minutes(fresh)
    for name, state in [('fresh', fresh), ('outage', outage)]:
        output = tmp_path / name
        publish(state, output, 'https://example.org', datetime.fromisoformat(state['generated_at']))
        saved = json.loads((output / 'state.json').read_text())
        assert {identity(r) for r in saved['events'] if r['phase'] != 'minutes'} == decisions
        assert minutes(saved)['verified_at'] == release['verified_at']
        health = json.loads((output / 'health.json').read_text())['categories']['fomc']
        assert health['count'] == len(decisions) + 1
        assert health['status'] == ('partial' if name == 'outage' else 'ok')
        calendar = validate_ics((output / 'calendar.ics').read_bytes(), health['count'])
        event, = [e for e in calendar.walk('VEVENT') if e['X-EVENT-PHASE'] == 'minutes']
        assert str(event['uid']) == release['uid']
        assert str(event['url']) == month_url(DEC)
        assert event.decoded('dtstart') == datetime(2026, 12, 30, 19, tzinfo=timezone.utc)
        assert ('X-SOURCE-RETAINED' in event) == (name == 'outage')
        page_html = BeautifulSoup((output / 'index.html').read_text(), 'html.parser')
        row, = [r for r in page_html.select('tbody tr') if 'FOMC minutes release' in r.text]
        assert '2026-12-30 19:00 GMT' in row.text
        assert 'minutes · confirmed' in row.text
        assert month_url(DEC) in [a['href'] for a in page_html.select('a[href]')]
