"""29 December schedule snapshots. Mutated variants simulate publication failures."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import main
from src.calendar import build_calendar, validate_ics
from src.models import CATEGORIES, SourceResult
from src.sources import boe, options, sp500
from src.state import reconcile

FIX = Path('data/macro-fixtures')
BOE = (FIX / 'boe-2027.html').read_text()
CBOE = (FIX / 'cboe-2027.html').read_text()
NOW = datetime(2026, 12, 29, 22, tzinfo=timezone.utc)
END = date(2027, 12, 31)


def snapshot(*sources, old=None, hours=0):
    results = {s.category: s for s in sources}
    return reconcile([results.get(c, SourceResult(c, status='unavailable')) for c in CATEGORIES],
                     old, NOW + timedelta(hours=hours), END)


def test_mpc_confirmations_survive_stale_year_and_real_date_changes():
    provisional = SourceResult('boe', boe.parse(BOE.replace('confirmed', 'provisional')))
    official = SourceResult('boe', boe.parse(BOE))
    initial = snapshot(provisional)
    first = snapshot(official, old=initial, hours=1)
    stale = snapshot(provisional, old=first, hours=2)
    assert stale['health']['boe']['last_success'] == first['health']['boe']['last_success']
    assert stale['health']['boe']['retained'] == 8
    assert all(r['certainty'] == 'confirmed' and r['sequence'] == 1 for r in stale['events'])
    fresh = snapshot(official, old=stale, hours=3)
    assert len(fresh['changes']) == 8
    changed = SourceResult('boe', boe.parse(BOE.replace('Thursday 4 November', 'Friday 5 November')))
    revised = snapshot(changed, old=fresh, hours=4)
    assert [r['uid'] for r in revised['events']] == [r['uid'] for r in initial['events']]
    assert [r['sequence'] for r in revised['events']] == [1, 1, 1, 1, 1, 1, 2, 1]


@pytest.mark.parametrize('broken', [None, BOE.replace('18 March', '17 March'), BOE + BOE,
    BOE.replace('18 March', '4 February'), '<h2>2026 confirmed dates</h2>' + BOE])
def test_mpc_outage_or_malformed_year_preserves_all_dates(monkeypatch, broken):
    def get(url):
        if broken is None:
            raise OSError('offline')
        return SimpleNamespace(text=broken)
    monkeypatch.setattr(boe, 'get', get)
    failed, = main.fetch_one('boe', ['boe'], NOW.date(), END)
    assert failed.status == 'unavailable'
    source = SourceResult('boe', boe.parse(BOE))
    old = snapshot(source)
    retained = snapshot(failed, old=old, hours=1)
    again = snapshot(source, old=retained, hours=2)
    assert retained['health']['boe']['retained'] == 8
    assert not again['changes'] and again['health']['boe']['retained'] == 0


def test_juneteenth_and_london_overlap_keep_distinct_events():
    closures, years = options.parse_closures(CBOE)
    assert years == {2027} and len(closures) == 10
    assert date(2027, 6, 18) in closures and date(2027, 11, 26) not in closures
    assert all(day not in options.market_calendar(2027) for day in closures)
    assert date(2027, 11, 26) in options.market_calendar(2027)
    state = snapshot(SourceResult('boe', boe.parse(BOE)),
                     SourceResult('options', options.calculate(NOW.date(), END, closures)),
                     SourceResult('sp500', sp500.calculate(NOW.date(), END)))
    items = validate_ics(build_calendar(state['events'], NOW), 28).walk('VEVENT')
    overlap = [e for e in items if e.decoded('DTSTART').isoformat().startswith('2027-06-17')]
    assert {str(e['X-SOURCE-CATEGORY']) for e in overlap} == {'boe', 'options', 'sp500'}
    assert len({str(e['uid']) for e in overlap}) == 3
    mpc = [e.decoded('DTSTART') for e in items if e['X-SOURCE-CATEGORY'] == 'boe']
    assert [d.hour for d in mpc] == [12] * 8
    assert [d.astimezone(timezone.utc).hour for d in mpc] == [12, 12, 11, 11, 11, 11, 12, 12]


def test_partial_cboe_year_cannot_move_an_expiry():
    incomplete = ('<h3>2028 Options Holiday Schedule</h3><table>'
                  '<tr><td>Unverified</td><td>January 21</td><td>None</td></tr></table>')
    closures, years = options.parse_closures(CBOE + incomplete)
    assert years == {2027} and date(2028, 1, 21) not in closures


@pytest.mark.parametrize('page', [None, CBOE.replace('November 26', 'November 25'),
    CBOE.replace('09:30:00 - 13:00:00', 'TBC'), CBOE + CBOE])
def test_cboe_fallback_is_calculated_and_never_fresh(monkeypatch, page):
    def get(url):
        if page is None:
            raise OSError('offline')
        return SimpleNamespace(text=page)
    monkeypatch.setattr(options, 'get', get)
    result, = options.fetch(NOW.date(), END)
    assert result.status == 'partial' and result.verified_at == options.REVIEWED_AT
    assert all(e.certainty == 'calculated' for e in result.events)
    assert result.events[5].first_day == date(2027, 6, 17)


def test_occ_review_distinguishes_verified_dates_from_calculated_markers(monkeypatch):
    page = CBOE
    def get(url):
        return SimpleNamespace(text=page if url == options.HOLIDAY_URL else 'Third Friday and Thursday')
    monkeypatch.setattr(options, 'get', get)
    live, = options.fetch(NOW.date(), END)
    assert [e.start for e in live.events] == list(options.OCC_2027)
    assert options.OCC_URL in live.source_urls
    assert '12 monthly dates match' in str(live.notes)
    before = snapshot(live)
    page = CBOE.replace('</table>', '<tr><td>Extra</td><td>June 17</td><td>None</td></tr></table>')
    conflict, = options.fetch(NOW.date(), END)
    assert '2027-06-16 conflicts' in str(conflict.notes)
    held = snapshot(conflict, old=before, hours=1)
    retained, = [r for r in held['events'] if r.get('retained')]
    assert retained['key'] == 'options:2027-06:monthly' and retained['start'] == '2027-06-17'
    page = CBOE
    refreshed, = options.fetch(NOW.date(), END)
    recovered = snapshot(refreshed, old=held, hours=2)
    assert not recovered['changes'] and recovered['health']['options']['retained'] == 0
    assert len(recovered['events']) == 12 and all(r['sequence'] == 0 for r in recovered['events'])
