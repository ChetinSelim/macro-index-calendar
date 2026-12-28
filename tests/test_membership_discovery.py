"""Offline regressions for partial failures during daily membership discovery."""
from datetime import date
from types import SimpleNamespace

import pytest
from requests import HTTPError

from src import membership as m


TODAY = date(2026, 12, 28)
DIRECTORY = 'https://www.msci.com/eqb/gimi/stdindex/'
CYCLES = [DIRECTORY + f'MSCI_{month}26_STPublicList.pdf'
          for month in ('Nov', 'Aug', 'May', 'Feb')]


def mock_report(monkeypatch):
    def reader(stream):
        text = stream.read().decode()
        return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: text)])
    monkeypatch.setattr(m, 'PdfReader', reader)


REPORT = (b'Geneva, August 12, 2026\nMSCI GLOBAL STANDARD INDEXES\n'
          b'Changes take place as of the close of August 31, 2026.')


@pytest.mark.parametrize('link,report', [
    (CYCLES[0], REPORT),
    (CYCLES[1], REPORT.replace(b'August 12', b'August 31').replace(b'August 31, 2026.', b'August 30, 2026.')),
    (CYCLES[1], REPORT + b' Also effective as of the close of August 28, 2026.'),
    (CYCLES[1], REPORT.replace(b'August 31, 2026', b'August 31, 2025')),
])
def test_msci_rejects_wrong_cycle_inverted_or_ambiguous_dates(monkeypatch, link, report):
    mock_report(monkeypatch)
    with pytest.raises(ValueError):
        m.msci_row(report, link)


@pytest.mark.parametrize('directory_error', [True, False])
def test_msci_validates_each_report_independently(monkeypatch, directory_error):
    mock_report(monkeypatch)
    calls = []

    def get(url):
        calls.append(url)
        if url == m.SITES[m.MSCI]:
            if directory_error:
                raise HTTPError(response=SimpleNamespace(status_code=503))
            return SimpleNamespace(text=''.join(f'<a href="{u}">Review</a>' for u in CYCLES))
        if url == CYCLES[0]:
            raise HTTPError(response=SimpleNamespace(status_code=404))
        return SimpleNamespace(content=REPORT)

    monkeypatch.setattr(m, 'get', get)
    rows, status = m.discover(m.MSCI, set(CYCLES[2:]), TODAY)
    assert calls == [m.SITES[m.MSCI], *CYCLES[:2]]
    assert len(rows) == 1 and rows[0]['date'] == '2026-08-31'
    assert rows[0]['links'] == [CYCLES[1]]
    assert '404' in status and 'incomplete' in status
    assert ('503' in status) == directory_error


def test_bad_release_does_not_starve_later_sp_notice(monkeypatch):
    def get(url):
        if url == m.SITES[m.SP]:
            return SimpleNamespace(text=''.join(
                f'<a href="/news-releases/sp-500-{n}">Index</a>' for n in range(2)))
        value = 'bad date' if url.endswith('-0') else 'Dec 21, 2026'
        return SimpleNamespace(text=f'''<table><tr><td>{value}</td><td>S&amp;P 500</td>
            <td>Addition</td><td>Example</td><td>EX</td></tr></table>''')

    monkeypatch.setattr(m, 'get', get)
    rows, status = m.discover(m.SP, set(), TODAY)
    assert [r['added'] for r in rows] == [['Example (EX)']]
    assert 'incomplete' in status and 'ValueError' in status


@pytest.mark.parametrize('code', [401, 403, 429])
@pytest.mark.parametrize('at_directory', [True, False])
def test_access_denials_and_rate_limits_stop_requests(monkeypatch, code, at_directory):
    calls = []

    def get(url):
        calls.append(url)
        if url == m.SITES[m.MSCI] and not at_directory:
            return SimpleNamespace(text='<html></html>')
        raise HTTPError(response=SimpleNamespace(status_code=code))

    monkeypatch.setattr(m, 'get', get)
    rows, status = m.discover(m.MSCI, set(), TODAY)
    assert not rows and str(code) in status
    assert calls == [m.SITES[m.MSCI]] + ([] if at_directory else [CYCLES[0]])


def test_malformed_anchors_and_fragments_do_not_consume_review_slots(monkeypatch):
    calls = []

    def get(url):
        calls.append(url)
        return SimpleNamespace(text=f'''
            <a href="https://[invalid">bad anchor</a>
            <a href="https://example.org/eqb/gimi/stdindex/MSCI_Nov26_STPublicList.pdf">off-site</a>
            <a href="{CYCLES[0]}#page=2">review</a>
            <a href="{CYCLES[0]}">same review</a>''')

    monkeypatch.setattr(m, 'get', get)
    rows, status = m.discover(m.MSCI, {CYCLES[0]}, TODAY)
    assert calls == [m.SITES[m.MSCI]]
    assert not rows and 'archive retained' in status


def test_future_announcement_never_appears_as_verified(monkeypatch):
    mock_report(monkeypatch)

    def get(url):
        if url == m.SITES[m.MSCI]:
            return SimpleNamespace(text=f'<a href="{CYCLES[1]}">August review</a>')
        return SimpleNamespace(content=REPORT)

    monkeypatch.setattr(m, 'get', get)
    rows, status = m.discover(m.MSCI, set(), date(2026, 8, 1))
    assert not rows and 'invalid announcement date' in status
