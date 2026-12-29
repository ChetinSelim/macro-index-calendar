"""Run the real CLI offline across a legacy import, outage, and correction."""
from datetime import date, datetime, timedelta, timezone
import json
import sys

from scripts.check_schedule import compare
from src import main, membership
from src.calendar import validate_ics
from src.models import CATEGORIES, Event, SourceResult
from src.state import reconcile


def test_archive_upgrade_and_correction_through_public_files(tmp_path, monkeypatch):
    now = datetime(2026, 12, 29, 10, tzinfo=timezone.utc)

    class Clock:
        @staticmethod
        def now(tz):
            return now.astimezone(tz)

    event = Event('msci:2027-02:effective', 'msci', 'February review', date(2027, 3, 1),
                  'https://example.org/msci', 'February review effective date.', phase='effective')
    previous = reconcile([SourceResult(c, [event]) if c == 'msci'
                          else SourceResult(c, status='unavailable') for c in CATEGORIES],
                         None, now, date(2028, 1, 1))
    legacy = dict(index=membership.SP, announced='2026-12-28', date='2027-01-04',
                  links=['https://example.org/notice'], added=['Example (EX)'],
                  removed=['Prior (PR)'], note='Before market open.')
    previous['membership'] = {'reviews': [legacy]}
    prior = tmp_path / 'previous.json'
    prior.write_text(json.dumps(previous))
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'config.yaml').write_text('base_url: https://example.org\nhorizon_months: 12\n')
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/membership.json').write_text('[]')
    monkeypatch.setattr(main, 'datetime', Clock)
    monkeypatch.setattr(main, 'fetch_one', lambda name, cats, *_: [
        SourceResult(c, status='unavailable') for c in cats])

    def discover(index, known, today):
        if corrected and index == membership.SP:
            return [dict(legacy, date='2027-01-05')], 'checked'
        return [], 'incomplete'

    monkeypatch.setattr(membership, 'discover', discover)
    snapshots = []
    for step in range(4):
        corrected = step >= 2
        now += timedelta(hours=1)
        folder = tmp_path / str(step)
        monkeypatch.setattr(sys, 'argv', ['src.main', '--previous', str(prior), '--output', str(folder)])
        main.main()
        report = compare(json.loads(prior.read_text()), folder)
        assert report['unchanged'] == 1 and report['membership']['total'] == 1
        assert not report['membership']['added']
        assert [r['fields'] for r in report['membership']['revisions']] == ([['date']] if step == 2 else [])
        prior = folder / 'state.json'
        current = json.loads(prior.read_text())
        assert current['health'] == json.loads((folder / 'health.json').read_text())['categories']
        assert current['membership'] == json.loads((folder / 'membership.json').read_text())
        assert current['changes'] == []
        row, = current['events']
        assert row['retained'] and row['verified_at'] == previous['events'][0]['verified_at']
        feeds = [(folder / name).read_bytes() for name in ('calendar.ics', 'membership.ics')]
        schedule, move = [validate_ics(raw, 1).walk('VEVENT')[0] for raw in feeds]
        assert schedule['uid'] == previous['events'][0]['uid'] and schedule['sequence'] == 0
        assert move['uid'] == membership.uid(legacy)
        assert move.get('sequence', 0) == int(corrected)
        assert move.decoded('DTSTART') == date(2027, 1, 5 if corrected else 4)
        assert move.walk('VALARM')[0].decoded('TRIGGER') == -timedelta(days=1)
        assert 'Example (EX)' in (folder / 'membership.html').read_text()
        snapshots.append(feeds)
    assert snapshots[0] == snapshots[1]
    assert snapshots[1][0] == snapshots[2][0]
    assert snapshots[2] == snapshots[3]
