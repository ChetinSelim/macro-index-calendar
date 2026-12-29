"""Replay the 2027 coverage observed on 29 December 2026, without a network."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scripts.check_schedule import compare
from src.calendar import validate_ics
from src.main import publish
from src.models import CATEGORIES, SourceResult
from src.sources import bea, bls, boe, fomc, msci, options, russell, sp500
from src.state import reconcile

FIX = Path('data/macro-fixtures')
NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
END = date(2027, 12, 31)


def test_offline_2027_coverage_and_recovery(tmp_path):
    def read(name):
        return (FIX / name).read_text()

    closures, _ = options.parse_closures(read('cboe-2027.html'))
    events = (fomc.parse(read('fomc.html')) + boe.parse(read('boe-2027.html'))
              + bls.parse_html(read('bls-nfp.html'), 'nfp')
              + bls.parse_html(read('bls-cpi.html'), 'cpi')
              + bea.parse_ics(read('bea.ics')) + msci.parse_csv(read('msci-20261111.csv'))
              + options.calculate(NOW.date(), END, closures)
              + russell.calculate(NOW.date(), END) + sp500.calculate(NOW.date(), END))
    sources = [SourceResult(c, [e for e in events if e.category == c]) for c in CATEGORIES]
    failed = [SourceResult(c, status='unavailable') for c in CATEGORIES]
    state = reconcile(sources, None, NOW, END)
    assert Counter(r['category'] for r in state['events']) == dict(
        nfp=12, cpi=12, pce=12, msci=12, options=12, fomc=8, boe=8, sp500=8, russell=8)
    assert Counter(r['certainty'] for r in state['events']) == dict(
        confirmed=52, provisional=8, calculated=32)
    folder = tmp_path / 'build'
    publish(state, folder, 'https://example.org', NOW)
    entries = validate_ics((folder / 'calendar.ics').read_bytes(), 92).walk('VEVENT')
    london = {str(e['uid']): e.decoded('DTSTART') for e in entries}
    for row in state['events']:
        if row['all_day']:
            continue
        time = london[row['uid']]
        expected = {
            'boe': '12:00', 'fomc': '18:00' if time.month == 3 else '19:00',
            'nfp': '12:30' if time.month == 11 else '13:30',
            'cpi': '13:30', 'pce': '13:30',
        }
        assert time.strftime('%H:%M') == expected[row['category']]
    for hour, result in enumerate((failed, failed, sources), start=1):
        now = NOW + timedelta(hours=hour)
        previous = state
        state = reconcile(result, previous, now, END)
        publish(state, folder, 'https://example.org', now)
        assert compare(previous, folder)['unchanged'] == 92
        assert not state['changes']
        assert all(bool(r.get('retained')) == (hour < 3) for r in state['events'])
