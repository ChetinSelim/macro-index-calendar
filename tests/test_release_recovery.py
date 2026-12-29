"""Exercise the live / alternate / stale paths with fixed official times."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import main
from src.calendar import build_calendar, validate_ics
from src.models import CATEGORIES, SourceResult
from src.sources import bls, bea
from src.state import reconcile

FIX = Path('data/macro-fixtures')
NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
END = date(2027, 12, 31)


def snapshot(result, old=None, hour=0):
    return reconcile([result if c == result.category else SourceResult(c, status='unavailable')
                      for c in CATEGORIES], old, NOW + timedelta(hours=hour), END)


def entries(state):
    rows = state['events']
    return {str(e['uid']): e for e in validate_ics(build_calendar(rows, NOW), len(rows)).walk('VEVENT')}


@pytest.mark.parametrize('broken', ['offline', 'conflict', 'cancelled', 'old'])
def test_bea_switching_to_html_does_not_reschedule_pce(monkeypatch, broken):
    feed = (FIX / 'bea.ics').read_bytes()
    def fetch(url):
        if url == bea.ICS_URL:
            if not feed:
                raise OSError('offline')
            return SimpleNamespace(content=feed)
        return SimpleNamespace(text=(FIX / ('bea.html' if url == bea.URL else 'bea-next.html')).read_text())
    monkeypatch.setattr(bea, 'get', fetch)
    def step(old=None, hour=0):
        result, = bea.fetch(NOW.date(), END)
        return snapshot(result, old, hour)
    before = step()
    original = feed
    block = b'BEGIN:VEVENT\r\nSUMMARY:Personal Income and Outlays\\, February 2027\r\nDTSTART:20270330T123000Z\r\nEND:VEVENT\r\n'
    if broken == 'offline':
        feed = None
    elif broken == 'old':
        feed = b'BEGIN:VCALENDAR\r\n' + block.replace(b'2027', b'2025') + b'END:VCALENDAR\r\n'
    else:
        if broken == 'cancelled':
            block = block.replace(b'SUMMARY:', b'STATUS:CANCELLED\r\nSUMMARY:')
        feed = feed.replace(b'END:VCALENDAR', block + b'END:VCALENDAR')
    fallback = step(before, 1)
    assert {e['source_url'] for e in fallback['events']} == {bea.NEXT_URL}
    feed = original
    recovered = step(fallback, 2)
    for state in (fallback, recovered):
        assert entries(before).keys() == entries(state).keys()
        assert len(state['events']) == 12 and not state['changes']
        assert all(e['sequence'] == 0 for e in state['events'])
    monkeypatch.setattr(bea, 'get', lambda url: SimpleNamespace(text='no table', content=b'bad'))
    failed, = main.fetch_one('bea', ['pce'], NOW.date(), END)
    assert failed.status == 'unavailable'
    assert all(e['retained'] for e in snapshot(failed, recovered, 3)['events'])


def test_bls_conflict_isolated_and_expiry_does_not_erase_releases(monkeypatch):
    def fetch(url):
        if url == bls.ICS_URL:
            raise OSError('offline')
        row = '<tr><td>December 2026</td><td>Jan. 08, 2027</td><td>08:30 AM</td></tr>'
        rows = row + row.replace('08,', '11,') if url == bls.URLS['nfp'] else row.replace('08,', '13,')
        return SimpleNamespace(text=f'<table>{rows}</table>')
    monkeypatch.setattr(bls, 'get', fetch)
    nfp, cpi = bls.fetch(NOW.date(), END)
    assert nfp.status == 'partial' and 'Conflicting BLS' in str(nfp.notes)
    assert cpi.status == 'ok' and cpi.events[0].key == 'cpi:2026-12'
    stored = snapshot(nfp)
    assert len(stored['events']) == 12
    by_key = {r['key']: r['uid'] for r in stored['events']}
    events = entries(stored)
    november = events[by_key['nfp:2027-10']]
    assert november.decoded('DTSTART').strftime('%F %R %Z') == '2027-11-05 12:30 GMT'
    assert events[by_key['nfp:2027-11']].decoded('DTSTART').strftime('%F %R %Z') == '2027-12-03 13:30 GMT'
    expired, _ = bls.fetch(date(2027, 3, 30), END)
    assert expired.status == 'unavailable'
    outage = snapshot(expired, stored, 90 * 24)
    assert len(outage['events']) == 9 and not outage['changes']
    assert all(r['verified_at'] == nfp.verified_at and r['retained'] for r in outage['events'])


def test_bls_alternate_encoding_and_reschedule_use_reporting_month():
    html = '<table><tr><td>October 2027</td><td>Nov. 05, 2027</td><td>08:30 AM</td></tr></table>'
    def step(events, previous=None, hour=0):
        return snapshot(SourceResult('nfp', events), previous, hour)
    before = step(bls.parse_html(html, 'nfp'))
    feed = bls._event('nfp', '2027-10', datetime(2027, 11, 5, 12, 30, tzinfo=timezone.utc), bls.ICS_URL)
    fresh = step([feed], before, 1)
    assert not fresh['changes']
    moved = bls.parse_html(html.replace('05,', '08,'), 'nfp')
    after = step(moved, fresh, 2)
    repeat = step(moved, after, 3)
    assert len(repeat['changes']) == 1 and repeat['events'][0]['sequence'] == 1
    assert entries(before).keys() == entries(repeat).keys()
    assert repeat['events'][0]['start'] == '2027-11-08T08:30:00-05:00'


@pytest.mark.parametrize('category', ['nfp', 'cpi'])
def test_bls_reviewed_tables_match_all_periods_and_times(category):
    table = (FIX / f'bls-{category}.html').read_text()
    live = bls.parse_html(table, category)
    seed = bls._seed(category, NOW.date(), END, [])
    assert len(seed.events) == 12
    assert [(e.key, e.start) for e in live if e.first_day.year == 2027] == [
        (e.key, e.start) for e in seed.events]
    for bad in (table.replace('Release Time', 'Previous Time'), table.replace('October 2026', 'TBD'),
                table.replace('<td>08:30 AM</td>', '', 1), table.replace(bls.NAMES[category], 'Other')):
        with pytest.raises(ValueError):
            bls.parse_html(bad, category)


def test_stale_feed_does_not_hide_one_current_html_schedule(monkeypatch):
    feed = b'''BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
SUMMARY:Employment Situation for October 2026
DTSTART:20261106T133000Z
END:VEVENT
BEGIN:VEVENT
SUMMARY:Consumer Price Index for December 2026
DTSTART:20270113T133000Z
END:VEVENT
END:VCALENDAR'''
    def get(url):
        if url == bls.ICS_URL:
            return SimpleNamespace(content=feed)
        assert url == bls.URLS['nfp']
        return SimpleNamespace(text=(FIX / 'bls-nfp.html').read_text())
    monkeypatch.setattr(bls, 'get', get)
    nfp, cpi = bls.fetch(NOW.date(), date(2027, 1, 31))
    assert nfp.status == cpi.status == 'ok'
    assert nfp.events[0].source_url == bls.URLS['nfp']
    assert cpi.events[0].source_url == bls.ICS_URL


@pytest.mark.parametrize('broken', ['offline', 'mislabeled', 'malformed'])
def test_bea_year_rollover_keeps_available_page_independent(monkeypatch, broken):
    today = date(2027, 1, 1)
    horizon = date(2028, 6, 30)
    def get(url):
        if url == bea.ICS_URL or (url == bea.NEXT_URL and broken == 'offline'):
            raise OSError('offline')
        if url == bea.NEXT_URL and broken == 'malformed':
            return SimpleNamespace(text='<p>Page under maintenance</p>')
        return SimpleNamespace(text=(FIX / 'bea-next.html').read_text())
    monkeypatch.setattr(bea, 'get', get)
    result, = bea.fetch(today, horizon)
    assert result.status == 'partial' and result.verified_at
    assert len(result.events) == 12 and all(e.source_url == bea.URL for e in result.events)
    assert '2028 schedule unavailable' in str(result.notes)
    short, = bea.fetch(today, END)
    assert short.status == 'ok' and bea.NEXT_URL not in short.source_urls


def test_bea_next_year_updates_without_erasing_current_year(monkeypatch):
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    current = (FIX / 'bea.html').read_text()
    future = (FIX / 'bea-next.html').read_text()
    def get(url):
        if url == bea.ICS_URL:
            raise OSError('feed offline')
        return SimpleNamespace(text=current if url == bea.URL else future)
    monkeypatch.setattr(bea, 'get', get)
    def step(old=None, hours=0):
        result, = bea.fetch(now.date(), END)
        return reconcile([result if c == 'pce' else SourceResult(c, status='unavailable')
                          for c in CATEGORIES], old, now + timedelta(hours=hours), END)
    before = step()
    current = '<p>Offline</p>'
    future = future.replace('January 28', 'January 29')
    after = step(before, 1)
    assert after['health']['pce']['retained'] == 2 and len(after['events']) == 14
    change, = after['changes']
    assert change['after'].startswith('2027-01-29')
    assert entries(after).keys() == entries(before).keys()
