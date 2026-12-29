"""Disposable notices exercising legacy migration and scheduler revisions."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest

from src import membership as m
from src.calendar import validate_ics
from src.membership_history import reconcile_reviews

NOW = datetime(2026, 12, 29, 19, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=2)
SOURCE = 'https://example.org/news/quarterly'


def notice(**fields):
    row = dict(index=m.SP, announced='2026-12-28', date='2027-01-04',
               links=[SOURCE], added=['Example (EX)', 'Sample (SAM)'],
               removed=['Retiring (OLD)'], note='Scheduled before the open.')
    return dict(row, **fields)


def update(prior=(), live=(), seeds=(), now=NOW):
    checks = {k: 'checked' for k in m.SITES}
    rows = reconcile_reviews(prior, seeds, live, now, checks)
    return rows, checks


def events(rows):
    return validate_ics(m.calendar({'reviews': rows}), len(rows)).walk('VEVENT')


def test_no_calendar_churn_for_legacy_migration_refresh_or_outage():
    old = notice()
    expected = sha256((m.SP + old['date'] + SOURCE).encode()).hexdigest() + '@membership.macro-index-calendar'
    legacy = m.calendar({'reviews': [old]})
    initial, _ = update([old])
    refreshed, _ = update(initial, [notice(added=list(reversed(old['added'])))])
    offline, _ = update(refreshed, now=LATER)
    assert initial[0]['origin'] == 'archive' and 'observed' not in initial[0]
    assert refreshed[0]['observed'] == offline[0]['observed'] == NOW.isoformat()
    for rows in (initial, refreshed, offline):
        assert rows[0]['sequence'] == 0 and rows[0]['uid'] == expected
        assert m.calendar({'reviews': rows}) == legacy


def test_same_article_date_moves_once_and_cannot_roll_back():
    old = notice()
    moved = notice(date='2027-01-06')
    rows, _ = update([old], [moved])
    event, = events(rows)
    assert event['UID'] == events([old])[0]['UID']
    assert int(event['SEQUENCE']) == 1
    assert event.decoded('DTSTART').isoformat() == moved['date']
    assert event.decoded('LAST-MODIFIED') == NOW
    assert rows[0]['history'][0]['date'] == old['date']
    again, _ = update(rows, [moved], now=LATER)
    assert again[0]['observed'] == LATER.isoformat()
    assert events(again)[0].to_ical() == event.to_ical()
    stale, checks = update(again, [old], now=LATER)
    assert stale == again and 'superseded' in checks[m.SP]


def test_corrected_name_and_symbol_retain_evidence():
    before = notice()
    after = notice(removed=['Replacement (REP)'])
    rows, _ = update([before], [after])
    assert rows[0]['history'][0]['removed'] == before['removed']
    assert rows[0]['removed'] == after['removed']
    assert events([before])[0]['uid'] == events(rows)[0]['uid']
    assert rows[0]['sequence'] == 1


def test_multi_date_announcement_keeps_both_legs():
    a = notice(removed=[])
    b = notice(added=[], date='2027-01-05')
    rows, _ = update([], [a, b])
    new, _ = update(rows, [a, dict(b, date='2027-01-07')], now=LATER)
    assert len(new) == 2
    assert {r['uid'] for r in new} == {r['uid'] for r in rows}
    assert [r['sequence'] for r in new] == [1, 0]


@pytest.mark.parametrize('change', [dict(announced=None), dict(announced='2026-12-19'), dict(removed=[])])
def test_partial_or_older_notice_does_not_replace_archive(change):
    rows, _ = update([], [notice()])
    after, checks = update(rows, [notice(**change)], now=LATER)
    assert after == rows
    assert 'Review required' in checks[m.SP]


def test_explicit_link_correction_is_idempotent_and_scoped_to_index():
    initial, _ = update([], [notice()])
    correction = notice(links=['https://example.org/revised'], date='2027-01-09',
                        supersedes=initial[0]['uid'])
    corrected, _ = update(initial, seeds=[correction])
    repeated, _ = update(corrected, seeds=[correction], now=LATER)
    assert repeated == corrected and corrected[0]['sequence'] == 1
    assert events(initial)[0]['uid'] == events(corrected)[0]['uid']
    with pytest.raises(ValueError, match='Cross-index'):
        update(initial, seeds=[dict(correction, index=m.NDX)])


def test_live_recheck_for_future_notices_only(monkeypatch):
    existing = [notice(), notice(date='2026-12-28', links=['https://example.org/past'])]
    calls = []

    def discover(index, known, today):
        calls.append(known)
        return ([notice(date='2027-01-06')] if index == m.SP else []), 'checked'

    monkeypatch.setattr(m, 'discover', discover)
    result = m.archive({'membership': {'reviews': existing}}, NOW)
    assert all(SOURCE not in links and 'https://example.org/past' in links for links in calls)
    assert [r['date'] for r in result['reviews'] if SOURCE in r['links']] == ['2027-01-06']


def test_no_inferred_reschedule_when_distinct_reports_are_ambiguous():
    original, _ = update([], [notice()])
    for received in ([notice(), notice(date='2027-01-05')],
                     [notice(date='2027-01-08', added=['Another (ABC)'])],
                     [notice(), notice(added=['Different (XYZ)'])]):
        after, checks = update(original, received, now=LATER)
        assert after == original and 'Review required' in checks[m.SP]


def test_no_duplicate_after_superseded_url_is_seen_again():
    original, _ = update([], [notice()])
    correction = notice(links=['https://example.org/corrected'], supersedes=original[0]['uid'])
    after, _ = update(original, seeds=[correction])
    repeat, checks = update(after, [notice()], [correction], now=LATER)
    assert repeat == after and 'superseded' in checks[m.SP]


def test_stale_release_cannot_roll_back_by_changing_whitespace():
    rows, _ = update([notice()], [notice(date='2027-01-07')])
    stale, checks = update(rows, [notice(note='Old release returned')], now=LATER)
    assert stale == rows and 'superseded' in checks[m.SP]


def test_reviewed_correction_preserves_both_legacy_ids_and_marks_dispute(monkeypatch):
    from bs4 import BeautifulSoup

    url = ('https://www.prnewswire.com/news-releases/flex-set-to-join-sp-500-ionq-to-join-'
           'sp-midcap-400-others-to-join-sp-smallcap-600-302975560.html')
    old = [notice(announced=None, links=[url], added=["Axiom Solutions Int'l (AXM)"], removed=[]),
           notice(announced=None, links=[url], added=[], removed=['Aptiv (APTV)'], date='2027-01-05')]
    monkeypatch.setattr(m, 'get', lambda url: pytest.fail('unexpected network call'))
    monkeypatch.setattr(m, 'discover', lambda *args: ([], 'Check incomplete · offline'))
    result = m.archive({'membership': {'reviews': old}}, NOW)
    affected = [r for r in result['reviews'] if r['date'] in ('2027-01-04', '2027-01-05') and r['index'] == m.SP]
    assert len(affected) == 2
    assert {e['uid'] for e in events(affected)} == {e['uid'] for e in events(old)}
    assert all(r['sequence'] == 1 and r['announced'] == '2026-12-28' for r in affected)
    disputed, = [e for e in events(affected) if e.get('status') == 'TENTATIVE']
    assert 'Aptiv' in disputed['description']
    assert 'January 4' in disputed['description'] and 'January 5' in disputed['description']
    soup = BeautifulSoup(m.render(result), 'html.parser')
    card, = [a for a in soup.select('article') if 'Date disputed' in a.text]
    assert 'Correction' in card.text and 'Previous versions' in card.text
    assert 'Provider listing seen this run' not in card.text
    assert m.calendar(result) == m.calendar(m.archive({'membership': result}, LATER))


def test_archived_observation_keeps_its_timestamp_and_displays_no_live_claim():
    data, checks = update(live=[notice()])
    fresh = dict(checked=NOW.isoformat(), reviews=data, checks=checks)
    assert 'Provider listing seen this run' in m.render(fresh)
    stale = dict(fresh, checked=LATER.isoformat())
    assert 'Archived · last observed 2026-12-29' in m.render(stale)
    assert 'Provider listing seen this run' not in m.render(stale)
    assert m.calendar(fresh) == m.calendar(stale)


def test_quarterly_history_and_one_sided_addition_are_not_conflated():
    from pathlib import Path
    import json
    rows = json.loads(Path('data/membership.json').read_text())
    june = {r['index']: r for r in rows if r['date'] == '2026-06-22'}
    assert len(june[m.SP]['added']) == 2 and len(june[m.NDX]['added']) == 5
    assert june[m.SP]['announced'] != june[m.NDX]['announced']
    july, = [r for r in rows if r['date'] == '2026-07-07' and r['index'] == m.NDX]
    assert july['added'] and not july['removed']


def test_only_reviewed_retrospective_can_confirm_a_completed_cycle(monkeypatch):
    from bs4 import BeautifulSoup
    monkeypatch.setattr(m, 'discover', lambda *args: ([], 'Check incomplete · offline'))
    before = m.archive(None, NOW - timedelta(days=1))
    after = m.archive({'membership': before}, NOW)
    assert m.calendar(before) == m.calendar(after)
    assert not any(r.get('implementation_evidence') for r in before['reviews'])
    confirmed = {r['date'] for r in after['reviews'] if r.get('implementation_evidence')}
    assert confirmed == {'2025-06-27', '2026-06-26', '2026-12-11'}
    cards = BeautifulSoup(m.render(after), 'html.parser').select('article')
    june = next(c for c in cards if '2026-06-26' in c.text and c['data-index'] == m.RUS)
    december = next(c for c in cards if '2026-12-11' in c.text and 'Russell 3000' in c.text)
    assert 'confirmed by provider' in june.text
    assert 'Cycle only' in june.text and 'Cycle only' in december.text
    assert 'confirmed by provider' in december.text
    assert 'Individual holdings are not independently verified' in december.text
    assert december.select_one('a[href*="apple-reclaims-top-spot"]')
    assert 'Implementation evidence' in december.text


@pytest.mark.parametrize('bad', [
    dict(scope='holdings'), dict(date='2025-06-28'), dict(reviewed_on='2025-06-25'),
    dict(url='https://unrelated.invalid/'), dict(published_on='2025-05-23'),
])
def test_reject_retroactive_claim_for_other_cycle_or_unverified_source(bad):
    seed = notice(index=m.RUS, date='2025-06-27', announced='2025-05-23')
    proof = dict(scope='cycle', date=seed['date'], url='https://www.lseg.com/review',
                 reviewed_on='2026-12-29', published_on='2025-08-12')
    seed['implementation_evidence'] = dict(proof, **bad)
    with pytest.raises(ValueError, match='retrospective'):
        update(seeds=[seed])


def test_archive_before_backfill_does_not_duplicate_equivalent_reviewed_mirror():
    published, _ = update([], [notice()])
    reviewed = notice(links=['https://example.org/another-channel'])
    migrated, _ = update(published, seeds=[reviewed], now=LATER)
    assert len(migrated) == 1
    assert migrated[0]['origin'] == 'reviewed'
    assert m.calendar({'reviews': published}) == m.calendar({'reviews': migrated})
    assert update(migrated, seeds=[reviewed], now=LATER)[0] == migrated


@pytest.mark.parametrize('source', ['live', 'seeds'])
def test_mirrors_cannot_swap_the_direction_of_moves(source):
    existing = notice(added=['New (NEW)'], removed=['Prior (PR)'])
    reverse = notice(added=existing['removed'], removed=existing['added'],
                     links=['https://example.org/second-report'])
    rows, checks = update([existing], **{source: [reverse]})
    assert len(rows) == 1 and rows[0]['added'] == existing['added']
    assert 'overlapping constituents' in checks[m.SP]
    assert rows[0]['sequence'] == 0


def test_same_day_completion_requires_the_reviewed_cycle_and_recap():
    from src.membership_history import DECEMBER_COMPLETION

    seed = notice(index=m.RUS, date='2026-12-11', announced='2026-12-11')
    proof = dict(scope='cycle', date=seed['date'], published_on=seed['date'],
                 reviewed_on='2026-12-29', url=DECEMBER_COMPLETION)
    official = dict(seed, implementation_evidence=proof)
    initial, _ = update([seed], seeds=[official], now=NOW - timedelta(days=1))
    assert 'implementation_evidence' not in initial[0]
    completed, _ = update(initial, seeds=[official])
    assert completed[0]['implementation_evidence'] == proof
    assert events(initial)[0].to_ical() == events(completed)[0].to_ical()
    assert completed[0]['sequence'] == 0 and 'history' not in completed[0]
    assert update(completed, seeds=[official], now=LATER)[0] == completed
    for change in (dict(url=m.SITES[m.RUS]), dict(url=DECEMBER_COMPLETION + '?other=1'),
                   dict(published_on=None), dict(reviewed_on='2026-12-11'), dict(scope='holdings')):
        with pytest.raises(ValueError, match='retrospective'):
            update(seeds=[dict(seed, implementation_evidence=dict(proof, **change))])
    other = dict(seed, date='2026-06-26', announced='2026-06-26',
                 implementation_evidence=dict(proof, date='2026-06-26'))
    with pytest.raises(ValueError, match='retrospective'):
        update(seeds=[other])
