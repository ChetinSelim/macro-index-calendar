"""Synthetic shapes based on dated Nasdaq investor notices."""
from datetime import datetime, timezone

from bs4 import BeautifulSoup
import pytest

from src import membership as m
from src.membership_history import reconcile_reviews


SOURCE = 'https://ir.nasdaq.com/example'
INTRO = ('NEW YORK, June 11, 2026 (GLOBE NEWSWIRE) -- Nasdaq announced '
         'the results of the June quarterly rebalance of the Nasdaq-100 Index® '
         'effective prior to market open on Monday, June 22, 2026.')
IN = '<p>The following two companies will be added to the Index: Example (Nasdaq: ONE), Another (Nasdaq: TWO).</p>'
OUT = '<p>The following two companies will be removed from the Index: First (Nasdaq: A), Last (Nasdaq: B).</p>'
SINGLE = ('NEW YORK, June 26, 2026 (GLOBE NEWSWIRE) -- Nasdaq announced that '
          'Sample Inc. (Nasdaq: EX) will become a component of the Nasdaq-100 Index® '
          'prior to market open on Tuesday, July 7, 2026.')


def parse(text):
    return m.nasdaq_rows(BeautifulSoup(text, 'html.parser'), SOURCE)


def test_official_quarterly_capitalization_and_announcement_date():
    row, = parse(INTRO + IN + OUT)
    assert row['announced'] == '2026-06-11'
    assert row['date'] == '2026-06-22'
    assert row['added'] == ['Example (ONE)', 'Another (TWO)']
    assert row['removed'] == ['First (A)', 'Last (B)']


@pytest.mark.parametrize('text', [
    IN.replace('two', 'three') + OUT,
    IN + OUT.replace('Nasdaq: B', 'Nasdaq: TWO'),
    IN + OUT.replace('Nasdaq: B', 'Nasdaq: A'),
    IN + OUT + OUT,
    IN + OUT.replace('Last (Nasdaq: B)', 'Unparsed issuer'),
])
def test_partial_or_ambiguous_lists_fail_closed(text):
    with pytest.raises(ValueError):
        parse(INTRO + text)


def test_explicit_standalone_addition_does_not_create_a_removal():
    row, = parse(SINGLE)
    assert row['date'] == '2026-07-07' and row['announced'] == '2026-06-26'
    assert row['added'] == ['Sample Inc. (EX)'] and row['removed'] == []
    assert not parse(SINGLE + ' It will replace an unnamed company.')
    assert not parse(SINGLE.replace('NEW YORK, June 26, 2026', 'Undated'))
    assert not parse(INTRO + IN)


def test_reviewed_notice_never_silently_overwritten_by_different_constituents():
    reviewed, = parse(INTRO + IN + OUT)
    other, = parse(INTRO + IN.replace('TWO', 'XYZ') + OUT)
    messages = {m.NDX: 'checked'}
    now = datetime(2026, 6, 12, tzinfo=timezone.utc)
    rows = reconcile_reviews([], [reviewed], [other], now, messages)
    assert rows[0]['added'] == reviewed['added']
    assert 'observed' not in rows[0] and 'Review required' in messages[m.NDX]
    refresh = reconcile_reviews(rows, [reviewed], [reviewed], now, {m.NDX: 'checked'})
    assert refresh[0]['observed'] == now.isoformat()
    assert m.calendar({'reviews': rows}) == m.calendar({'reviews': refresh})


def test_single_pair_requires_distinct_tickers():
    text = ('Example (Nasdaq: EX) will replace Old (Nasdaq: OLD) in the Nasdaq-100 Index '
            'prior to market open on Tuesday, July 7, 2026.')
    row, = parse(text)
    assert row['added'] == ['Example (EX)'] and row['removed'] == ['Old (OLD)']
    assert not parse(text.replace('Nasdaq: OLD', 'Nasdaq: EX'))


def sp_line(ticker, name='Example', action='Addition', effective='Jan 4, 2027'):
    return f'''<tr><td>{effective}</td><td>S&amp;P 500</td><td>{action}</td>
               <td>{name}</td><td>{ticker}</td><td>Industrials</td></tr>'''


def parse_sp(rows):
    header = '<p>NEW YORK <span>, Dec.</span> 28 <span>,</span> 2026</p>'
    return m.sp_rows(BeautifulSoup(header + '<table>' + rows + '</table>', 'html.parser'),
                     'https://www.prnewswire.com/news-releases/example-sp-500.html')


def test_sp_dateline_markup_and_repeated_table_are_unambiguous():
    first, second = parse_sp(sp_line('EX') * 2 + sp_line('OLD', 'Old', 'Deletion', 'Jan 5, 2027'))
    assert first['announced'] == second['announced'] == '2026-12-28'
    assert first['date'] == '2027-01-04' and first['added'] == ['Example (EX)']
    assert second['date'] == '2027-01-05' and second['removed'] == ['Old (OLD)']


@pytest.mark.parametrize('broken', [
    sp_line('EX', action='Deletion'), sp_line('EX', effective='Jan 5, 2027'),
    sp_line('???'), sp_line('XYZ', name=''), sp_line('XYZ', action='Unknown'),
])
def test_sp_incomplete_release_never_becomes_a_partial_correction(broken):
    with pytest.raises(ValueError):
        parse_sp(sp_line('EX') + broken)


def test_source_mirror_keeps_previously_published_identity():
    row, = parse_sp(sp_line('EX'))
    other = dict(row, links=['https://press.spglobal.com/example'])
    initial = reconcile_reviews([], [], [row], datetime.now(timezone.utc), {m.SP: 'ok'})
    repeat = reconcile_reviews(initial, [], [other], datetime.now(timezone.utc), {m.SP: 'ok'})
    assert initial == repeat


def test_russell_final_files_must_agree_with_one_cycle_and_direction():
    heading = 'December 2026 Final index additions and deletions'
    close = 'take effect after US market close on December 11'
    links = ''.join(f'<a href="/content/dam/ftse-russell/d/ru3000-{side}-20261211.pdf">'
                    f'Final index {side}</a>' for side in ('additions', 'deletions'))

    def parse_pair(text):
        return m.russell_rows(BeautifulSoup(text, 'html.parser'))

    html = f'{heading} {close}, 2026 {links}'
    original, = parse_pair(html + links)
    for unsafe in (html.replace(', 2026', ', 2025'), html + ' ' + close.replace('11', '18'),
                   html + ' June 2027 Final index additions and deletions',
                   html.replace('Final index additions</a>', 'Final index deletions</a>'),
                   html + links.replace('20261211', '20261210')):
        assert not parse_pair(unsafe)

    replacement, = parse_pair(html.replace('20261211', '20261210'))
    checks = {m.RUS: 'checked'}
    rows = reconcile_reviews([original], [], [replacement], datetime(2026, 12, 12, tzinfo=timezone.utc), checks)
    assert len(rows) == 1 and rows[0]['links'] == original['links']
    assert 'Review required' in checks[m.RUS]
