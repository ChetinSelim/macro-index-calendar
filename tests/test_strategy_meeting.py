"""Fed's 12 November revision distinguishes a meeting from a decision."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.check_schedule import compare
from src import main
from src.calendar import validate_ics
from src.models import CATEGORIES, SourceResult
from src.sources import fomc
from src.state import reconcile

PAGE = Path('data/macro-fixtures/fomc.html').read_text()
LABEL = 'Monetary Policy Strategy Meeting'
NOW = datetime(2026, 12, 29, 22, tzinfo=timezone.utc)
END = date(2027, 12, 31)
OCT = 'fomc:2027:meeting-7'


def snapshot(result, previous=None, now=NOW):
    return reconcile([result if c == 'fomc' else SourceResult(c, status='unavailable')
                      for c in CATEGORIES], previous, now, END)


def schedule(html=PAGE, now=NOW):
    return fomc.decision_schedule(html, fomc.parse(html), now.date(), END)


def test_correct_false_rate_alert_once_and_keep_november(tmp_path):
    old = snapshot(schedule(PAGE.replace(LABEL, '')))
    fixed = snapshot(schedule(), old, NOW + timedelta(hours=1))
    repeated = snapshot(schedule(), fixed, NOW + timedelta(hours=2))
    before = {r['key']: r for r in old['events']}
    assert len(before) == len(fixed['events']) == 8
    for row in repeated['events']:
        assert row['uid'] == before[row['key']]['uid']
        assert row['sequence'] == int(row['key'] == OCT)
    change, = repeated['changes']
    assert change['before'] == '2027-10-27T14:00:00-04:00'
    assert change['after'] == '2027-10-26'
    out = tmp_path / 'site'
    main.publish(repeated, out, 'https://example.org', NOW)
    diff = compare(old, out)
    assert diff['unchanged'] == 7 and not diff['added'] and not diff['removed']
    assert [r['key'] for r in diff['revisions']] == [OCT]
    assert '2027-10-26 to 2027-10-27' in (out / 'index.html').read_text()
    events = validate_ics((out / 'calendar.ics').read_bytes(), 8).walk('VEVENT')
    strategy, = [e for e in events if e['X-EVENT-PHASE'] == 'strategy']
    assert strategy['uid'] == '9c198b99d0cfb4e73672f1b248e90cf4@macro-index-calendar'
    assert strategy['status'] == 'TENTATIVE' and str(strategy['url']) == fomc.STRATEGY_URL
    assert strategy.decoded('DTSTART') == date(2027, 10, 26)
    assert strategy.decoded('DTEND') == date(2027, 10, 28)
    assert strategy.walk('VALARM')[0].decoded('trigger') == -timedelta(days=1)
    decisions = [e for e in events if e['X-EVENT-PHASE'] == 'announcement']
    assert len(decisions) == 7
    assert decisions[-1].decoded('DTSTART') == datetime(2027, 11, 17, 19, tzinfo=timezone.utc)
    assert decisions[1].decoded('DTSTART').strftime('%F %R %Z') == '2027-03-17 18:00 GMT'


@pytest.mark.parametrize('bad', [None, PAGE.replace(LABEL, ''), PAGE.replace('16-17*', '7-8*').replace(
    '<strong>November</strong>', '<strong>December</strong>'), PAGE.replace('26-27</div>', '26-29</div>')])
def test_invalid_or_stale_calendar_retains_strategy_until_last_day(monkeypatch, bad):
    def get(url):
        if bad is None:
            raise OSError('offline')
        return SimpleNamespace(text=bad)
    monkeypatch.setattr(fomc, 'get', get)
    result, = main.fetch_one('fomc', ['fomc'], NOW.date(), END)
    assert result.status == 'unavailable'
    before = snapshot(schedule())
    retained = snapshot(result, before, datetime(2027, 10, 27, tzinfo=timezone.utc))
    assert {r['phase'] for r in retained['events']} == {'strategy', 'announcement'}
    assert all(r['retained'] and r['sequence'] == 0 for r in retained['events'])
    after = snapshot(result, retained, datetime(2027, 10, 28, tzinfo=timezone.utc))
    assert [r['phase'] for r in after['events']] == ['announcement']
    recovered = snapshot(schedule(), retained, datetime(2027, 10, 27, 10, tzinfo=timezone.utc))
    assert not recovered['changes'] and not any(r.get('retained') for r in recovered['events'])


def test_explicit_strategy_confirmation_never_implies_a_rate_release(monkeypatch):
    html = PAGE + '<a href="/monetarypolicy/fomcminutes20270915.htm">HTML</a>'
    body = (b'It was agreed that the next meeting of the Committee would be held on '
            b'Tuesday-Wednesday, October 26-27, 2027.')
    monkeypatch.setattr(fomc, 'get', lambda url: SimpleNamespace(content=body))
    now = datetime(2027, 10, 14, tzinfo=timezone.utc)
    old = snapshot(schedule(now=now), now=now)
    confirmed = snapshot(schedule(html, now), old, now)
    strategy, decision = confirmed['events']
    assert strategy['certainty'] == 'confirmed' and strategy['sequence'] == 1
    assert strategy['all_day'] and '14:00' not in strategy['description']
    assert decision['certainty'] == 'provisional' and decision['sequence'] == 0
    again = snapshot(schedule(now=now), confirmed, now)
    assert again['events'][0]['retained'] and again['events'][0]['sequence'] == 1


@pytest.mark.parametrize('fault', ['sequence', 'uid', 'end', 'alarm', 'log'])
def test_diff_rejects_mixed_or_damaged_outputs(tmp_path, fault):
    before = snapshot(schedule())
    after = snapshot(schedule(), before, NOW + timedelta(hours=1))
    out = tmp_path / 'site'
    if fault == 'sequence':
        after['events'][0]['sequence'] += 1
    if fault == 'uid':
        after['events'][0]['uid'] = 'unexpected@example.org'
    main.publish(after, out, 'https://example.org', NOW)
    if fault == 'log':
        (out / 'changes.json').write_text('[{}]')
    if fault in ('end', 'alarm'):
        path = out / 'calendar.ics'
        cal = validate_ics(path.read_bytes())
        strategy, = [e for e in cal.walk('VEVENT') if e['X-EVENT-PHASE'] == 'strategy']
        if fault == 'end':
            strategy.pop('DTEND')
            strategy.add('DTEND', date(2027, 10, 27))
        else:
            alarm, = strategy.walk('VALARM')
            alarm.pop('TRIGGER')
            alarm.add('TRIGGER', -timedelta(hours=1))
        path.write_bytes(cal.to_ical())
    with pytest.raises(ValueError):
        compare(before, out)
