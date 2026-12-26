from datetime import datetime, timezone
import json
from pathlib import Path

from bs4 import BeautifulSoup

from src import membership as m
from src.calendar import validate_ics


def page(html):
    return BeautifulSoup(html, 'html.parser')


def test_sp_multi_index():
    html = page("""NEW YORK, Dec. 4, 2026
        <table><tr><td>Dec 21, 2026</td><td>S&amp;P 500</td><td>Addition</td><td>One</td><td>ONE</td></tr>
        <tr><td>Dec 21, 2026</td><td>S&amp;P 400</td><td>Deletion</td><td>One</td><td>ONE</td></tr></table>""")
    row, = m.sp_rows(html, 'https://example.org')
    assert row['announced'] == '2026-12-04' and row['date'] == '2026-12-21'
    assert row['added'] == ['One (ONE)'] and not row['removed']


def test_nasdaq_explicit_lists():
    html = """Nasdaq-100 Index effective prior to market open on Monday, December 21, 2026.
    <p>Companies will be added to the index: One (Nasdaq: ONE) and Two (Nasdaq: TWO).</p>
    <p>Companies will be removed from the index: Three (Nasdaq: ABC).</p>"""
    row, = m.nasdaq_rows(page(html), 'https://example.org')
    assert row['added'] == ['One (ONE)', 'Two (TWO)']
    assert row['removed'] == ['Three (ABC)']
    assert not m.nasdaq_rows(page(html + ' effective before market open on December 22, 2026'), '')


def test_russell_requires_final_pair():
    html = """December 2026 Final index additions and deletions
    take effect after US market close on December 11
    <a href="/content/dam/ftse-russell/d/ru3000-additions-20261211.pdf">Final index additions</a>
    <a href="/content/dam/ftse-russell/d/ru3000-deletions-20261211.pdf">Final index deletions</a>"""
    assert m.russell_rows(page(html))[0]['date'] == '2026-12-11'
    assert not m.russell_rows(page(html.replace('Final index deletions','Preliminary index deletions')))


def test_offline_archive_is_stable_and_escaped(monkeypatch):
    def offline(url):
        raise OSError
    monkeypatch.setattr(m, 'get', offline)
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)
    rows = json.loads(Path('data/membership.json').read_text())
    rows.append(dict(rows[0], date='2027-01-01', added=['<script>alert()</script>']))
    result = m.archive({'membership': {'reviews': rows}}, now)
    assert len(result['reviews']) == len(rows)
    assert {r['index'] for r in rows} == set(m.SITES)
    assert all('incomplete' in msg for msg in result['checks'].values())
    assert '&lt;script&gt;' in m.render(result)
    assert m.archive({'membership': result}, now) == result
    assert len(validate_ics(m.calendar(result), len(rows)).walk('VEVENT')) == len(rows)


def test_nasdaq_replacement_uses_dated_notice():
    article = page("""NEW YORK, Jan. 09, 2026 Nasdaq announced that Example (Nasdaq: ONE),
    will become a component of the Nasdaq-100 Index prior to market open on Tuesday, January 20, 2026.
    Example will replace Other (Nasdaq: TWO) in the Nasdaq-100 Index.""")
    result, = m.nasdaq_rows(article, 'https://example.org')
    assert result['added'] == ['Example (ONE)']
    assert result['removed'] == ['Other (TWO)']
    assert result['date'] == '2026-01-20'
