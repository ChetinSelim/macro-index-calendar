"""Offline provider-edition checks. Dates in the sample are synthetic."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.models import CATEGORIES, SourceResult
from src.sources import msci
from src.state import reconcile

NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
HORIZON = date(2028, 6, 29)
SCHEDULE = '''MSCI Announces the Next Eight Index Review Dates,,,,
"London - November 11, 2026 - MSCI announced today the next reviews.",,,,
#BOD,,,,
Quarter|Event|Announcement Date|Effective Date,,,,
"Feb, 2027|""Index Review""|02-10-2027|03-01-2027",,,,
"May, 2027|""Index Review""|05-10-2027|05-28-2027",,,,
"Aug, 2027|""Index Review""|08-11-2027|09-01-2027",,,,
"Nov, 2027|""Index Review""|11-11-2027|12-01-2027",,,,
"Feb, 2028|""Index Review""|02-11-2028|03-01-2028",,,,
"May, 2028|""Index Review""|05-11-2028|06-01-2028",,,,
"Aug, 2028|""Index Review""|08-11-2028|09-01-2028",,,,
"Nov, 2028|""Index Review""|11-10-2028|12-01-2028",,,,
#EOD,,,,
'''


def fetch(monkeypatch, text, when=NOW.date()):
    monkeypatch.setattr(msci, 'get', lambda _: SimpleNamespace(text=text))
    result, = msci.fetch(when, HORIZON)
    return result


def snapshot(result, prior=None, hours=0):
    batch = [result if c == 'msci' else SourceResult(c, status='unavailable') for c in CATEGORIES]
    return reconcile(batch, prior, NOW + timedelta(hours=hours), HORIZON)


@pytest.mark.parametrize('text', [
    SCHEDULE.replace('#EOD', '#OTHER'),
    SCHEDULE.replace('#BOD', '#BOD\n#BOD'),
    SCHEDULE.replace('Quarter|Event', 'Event|Quarter'),
    SCHEDULE.replace('May, 2027', 'Jun, 2027'),
    SCHEDULE.replace('|""Index Review', '|""Unrelated Review', 1),
    SCHEDULE.replace('02-10-2027', '01-10-2027'),
    SCHEDULE.replace('November 11, 2026', 'January 1, 2027'),
    SCHEDULE.replace('London - ', ''),
    '\n'.join(line for line in SCHEDULE.splitlines() if 'Nov, 2028' not in line),
])
def test_malformed_or_undated_schedule_never_refreshes_records(monkeypatch, text):
    result = fetch(monkeypatch, text)
    assert result.status == 'unavailable' and not result.events


def test_expired_edition_not_relabelled_as_live(monkeypatch):
    assert fetch(monkeypatch, SCHEDULE, date(2027, 3, 2)).status == 'unavailable'


def test_stale_schedule_after_correction_preserves_newer_issue_and_all_dates(monkeypatch):
    prior = snapshot(fetch(monkeypatch, SCHEDULE))
    revised = SCHEDULE.replace('November 11', 'December 10').replace('02-10-2027', '02-11-2027')
    corrected = snapshot(fetch(monkeypatch, revised), prior, 1)
    assert len(corrected['events']) == 18
    assert len(corrected['changes']) == 1
    assert prior['events'][0]['uid'] == corrected['events'][0]['uid']
    assert corrected['events'][0]['sequence'] == 1
    outage = snapshot(fetch(monkeypatch, 'unavailable'), corrected, 2)
    stale = snapshot(fetch(monkeypatch, SCHEDULE), outage, 3)
    health = stale['health']['msci']
    assert health['source_issue_date'] == '2026-12-10'
    assert health['status'] == 'partial' and health['retained'] == 18
    assert health['last_success'] == (NOW + timedelta(hours=1)).isoformat()
    assert all(row['retained'] for row in stale['events'])
    assert 'Ignored stale' in health['notes'][0]
    restored = snapshot(fetch(monkeypatch, revised), stale, 4)
    assert restored['health']['msci']['status'] == 'ok'
    assert restored['changes'] == corrected['changes']
    for state in (outage, stale, restored):
        assert {(r['uid'], r['start'], r['sequence']) for r in state['events']} == {
            (r['uid'], r['start'], r['sequence']) for r in corrected['events']}
