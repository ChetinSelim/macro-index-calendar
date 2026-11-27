from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from src.sources import earnings_q4 as earnings

EVENT_ROWS = json.loads((Path(__file__).parent / 'fixtures/earnings_q4/event_rows.json').read_text())


@pytest.mark.parametrize(
    ('ticker', 'period', 'start'),
    [
        ('aapl', 'FY2026:Q4', '2026-11-02T14:00:00-08:00'),
        ('amzn', 'FY2026:Q3', '2026-10-29T14:00:00-07:00'),
        ('nvda', 'FY2027:Q3', '2026-11-17T14:00:00-08:00'),
        ('meta', 'FY2026:Q3', '2026-10-21T13:30:00-07:00'),
    ],
)
def test_official_event_rows(ticker, period, start):
    events = earnings.parse_event_feed(ticker, EVENT_ROWS[ticker], date(2026, 10, 1), date(2026, 12, 15))
    assert len(events) == 1
    event = events[0]
    assert event.key == f'{ticker}:{period}:earnings-call'
    assert event.start.isoformat() == start
    assert event.phase == 'earnings-call'
    assert event.certainty == 'confirmed'


def test_same_report_key_after_rescheduling():
    original = EVENT_ROWS['aapl']['GetEventListResult'][0]
    rescheduled = {**original, 'StartDate': '11/05/2026 14:30:00'}
    today, horizon = date(2026, 10, 1), date(2026, 12, 15)
    first, = earnings.parse_event_feed('aapl', EVENT_ROWS['aapl'], today, horizon)
    changed, = earnings.parse_event_feed('aapl', {'GetEventListResult': [rescheduled]}, today, horizon)
    assert changed.key == first.key
    assert changed.start != first.start


def test_schedule_can_publish_date_only_results():
    row = {
        'Title': 'Q4 2026 Earnings Release',
        'StartDate': '01/28/2027 00:00:00',
        'TimeZone': '0',
        'LinkToDetailPage': '/investor-events/event-details/2027/Q4-2026-Earnings-Release/default.aspx',
    }
    release, = earnings.parse_event_feed('meta', {'GetEventListResult': [row]}, date(2026, 11, 27), date(2027, 2, 1))
    assert release.key == 'meta:FY2026:Q4:announcement'
    assert type(release.start) is date
    assert release.start.isoformat() == '2027-01-28'


def test_meta_after_close_results_and_separate_timed_call():
    call, release = sorted(earnings.parse_notice(
        'meta', 'Meta to Announce Fourth Quarter and Full Year 2026 Results',
        '<p>Fourth quarter 2026 financial results will be released after market close on Thursday, January 28th, 2027.</p>'
        '<p>Meta will host a conference call to discuss its results at 1:30 p.m. PT / 4:30 p.m. ET the same day.</p>',
        'https://investor.atmeta.com/investor-news/press-release-details/',
        date(2027, 1, 10),
    ), key=lambda event: event.phase, reverse=True)
    assert release.key == 'meta:FY2026:Q4:announcement'
    assert type(release.start) is date
    assert release.start.isoformat() == '2027-01-28'
    assert 'after market close' in release.description
    assert call.start.isoformat() == '2027-01-28T13:30:00-08:00'


@pytest.mark.parametrize(
    ('call_details', 'expected_start'),
    [
        ('on Friday, January 29th, 2027 at 1:30 p.m. PT', '2027-01-29T13:30:00-08:00'),
        ('at 1:30 p.m. PT / 4:30 p.m. ET on January 29, 2027', '2027-01-29T13:30:00-08:00'),
        ('at 1:30 p.m. PT', None),
    ],
)
def test_meta_call_date_requires_explicit_evidence(call_details, expected_start):
    release, *calls = earnings.parse_notice(
        'meta', 'Meta to Announce Fourth Quarter and Full Year 2026 Results',
        '<p>Fourth quarter 2026 financial results will be released after market close on Thursday, January 28th, 2027.</p>'
        f'<p>Meta will host a conference call {call_details}.</p>',
        'https://investor.atmeta.com/investor-news/press-release-details/',
        date(2027, 1, 10),
    )
    assert release.start == date(2027, 1, 28)
    assert [call.start.isoformat() for call in calls] == ([expected_start] if expected_start else [])


def test_nvidia_fiscal_year_and_explicit_approximate_release():
    call, release = earnings.parse_notice(
        'nvda', 'NVIDIA Sets Conference Call for Third-Quarter Financial Results',
        '<p>NVIDIA will host a conference call on Tuesday, November 17, at 2 p.m. PT to discuss its financial results '
        'for the third quarter of fiscal year 2027.</p><p>CFO commentary will be posted after results are publicly '
        'announced at approximately 1:20 p.m. PT.</p>',
        'https://investor.nvidia.com/news/press-release-details/',
        date(2026, 10, 28),
    )
    assert release.key == 'nvda:FY2027:Q3:announcement'
    assert 'approximate' in release.description
    assert release.certainty == 'provisional'
    assert 'Approximate Time' in release.title
    assert release.start.isoformat() == '2026-11-17T13:20:00-08:00'
    assert call.start.isoformat() == '2026-11-17T14:00:00-08:00'


def test_amazon_notice_only_confirms_call():
    call, = earnings.parse_notice(
        'amzn', 'Amazon.com to Webcast Fourth Quarter 2025 Financial Results Conference Call',
        '<p>Amazon.com will hold a conference call to discuss its fourth quarter 2025 financial results on Thursday, '
        'February 5, 2026, at 2:00 p.m. PT/5:00 p.m. ET.</p>',
        'https://ir.aboutamazon.com/news-release/news-release-details/',
        date(2026, 1, 22),
    )
    assert call.key == 'amzn:FY2025:Q4:earnings-call'
    assert call.start.isoformat() == '2026-02-05T14:00:00-08:00'


def test_pending_and_broken_sources_are_independent(monkeypatch):
    issuer_by_host = {urlsplit(source).hostname: ticker for ticker, (_, source) in earnings.ISSUERS.items()}

    def fake_get(url):
        address = urlsplit(url)
        ticker = issuer_by_host[address.hostname]
        if '/Event.svc/' in address.path:
            payload = EVENT_ROWS[ticker] if ticker != 'amzn' else {'unexpected': []}
        else:
            payload = {'GetPressReleaseListResult': [
                {'Headline': 'Company investor update', 'PressReleaseDate': '11/20/2026 12:00:00'}
            ]}
        return SimpleNamespace(json=lambda: payload)

    monkeypatch.setattr(earnings, 'get', fake_get)
    results = {result.category: result for result in earnings.fetch(date(2026, 11, 27), date(2027, 12, 31))}
    for ticker in ('aapl', 'nvda', 'meta'):
        pending = results[f'earnings_{ticker}']
        assert pending.status == 'pending'
        assert pending.source_urls and pending.verified_at
        assert not pending.events
        assert 'no announced earnings date' in pending.notes[0]
    broken = results['earnings_amzn']
    assert broken.status == 'unavailable'
    assert 'Unexpected Q4 Event feed structure' in broken.notes[0]


def test_press_notice_supplies_events_when_event_feed_fails(monkeypatch):
    headline = 'Amazon.com to Webcast Fourth Quarter 2026 Financial Results Conference Call'
    link = '/news-release/news-release-details/2027/Amazon-com-to-Webcast-Fourth-Quarter-2026-Financial-Results-Conference-Call/'

    def fake_get(url):
        path = urlsplit(url).path
        if '/Event.svc/' in path:
            return SimpleNamespace(json=lambda: {'unexpected': []})
        if '/PressRelease.svc/' in path:
            return SimpleNamespace(json=lambda: {'GetPressReleaseListResult': [
                {'Headline': headline, 'PressReleaseDate': '01/18/2027 16:01:00', 'LinkToDetailPage': link}
            ]})
        assert path == link
        return SimpleNamespace(text='<p>Amazon.com will hold a conference call to discuss its fourth quarter 2026 '
                                    'financial results on Thursday, February 4, 2027, at 2:00 p.m. PT.</p>')

    monkeypatch.setattr(earnings, 'get', fake_get)
    result = earnings.fetch_issuer('amzn', date(2027, 1, 20), date(2027, 12, 31))
    assert result.status == 'partial'
    assert result.verified_at and 'Unexpected Q4 Event feed structure' in result.notes[0]
    call, = result.events
    assert call.key == 'amzn:FY2026:Q4:earnings-call'
    assert call.start.isoformat() == '2027-02-04T14:00:00-08:00'
    assert call.source_url == f'https://ir.aboutamazon.com{link}'


def test_empty_combined_feed_has_no_archive_validation():
    with pytest.raises(ValueError, match='No recognized earnings entries'):
        earnings.parse_event_feed('aapl', {'GetEventListResult': []}, date(2026, 11, 27), date(2027, 12, 31))


def test_fetch_keeps_upcoming_results_in_bounded_archive_query(monkeypatch):
    upcoming = {
        'Title': 'FY 27 First Quarter Results',
        'StartDate': '01/28/2027 14:00:00',
        'TimeZone': 'PT',
        'LinkToDetailPage': '/event-details/2027/FY-27-First-Quarter-Results/default.aspx',
    }
    last_earnings = EVENT_ROWS['aapl']['GetEventListResult'][0]
    archive = [{'Title': 'Annual Investor Update', 'StartDate': f'02/01/{year} 14:00:00'} for year in range(1970, 2026)]

    def fake_get(url):
        query = parse_qs(urlsplit(url).query)
        assert query['eventSelection'] == ['3']
        assert query['sortOperator'] == ['1']
        limit = int(query['pageSize'][0])
        assert len(archive) > limit > 0
        rows = [upcoming, last_earnings, *reversed(archive)][:limit]
        return SimpleNamespace(json=lambda: {'GetEventListResult': rows})

    monkeypatch.setattr(earnings, 'get', fake_get)
    result = earnings.fetch_issuer('aapl', date(2026, 11, 27), date(2027, 12, 31))
    assert result.status == 'ok'
    call, = result.events
    assert call.key == 'aapl:FY2027:Q1:earnings-call'
    assert call.start.isoformat() == '2027-01-28T14:00:00-08:00'
