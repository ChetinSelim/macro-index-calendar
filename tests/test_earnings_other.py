from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from requests import HTTPError

from src.sources import earnings_other as source


FIXTURES = Path(__file__).parent / 'fixtures' / 'earnings_other'
TESLA_NOTICE = source.TESLA_IR + 'press-release/tesla-third-quarter-2026-production-deliveries-and-deployments'


def _documents():
    return {
        source.MICROSOFT_FEED: (FIXTURES / 'microsoft.xml').read_text(),
        source.ALPHABET_FEED: (FIXTURES / 'alphabet.json').read_text(),
        source.TESLA_IR: (FIXTURES / 'tesla-schedule.html').read_text(),
        TESLA_NOTICE: (FIXTURES / 'tesla-notice.html').read_text(),
    }


def _mock_sources(monkeypatch, docs):
    def get(url):
        if url not in docs:
            raise HTTPError(f'403 Client Error for {url}')
        return SimpleNamespace(text=docs[url])

    monkeypatch.setattr(source, 'get', get)


def test_company_schedules_keep_results_and_calls_distinct(monkeypatch):
    _mock_sources(monkeypatch, _documents())
    expected = {
        source.MICROSOFT: ('2027:q1', date(2026, 10, 28), 14, 'America/Los_Angeles', 'after the US market closes'),
        source.ALPHABET: ('2026:q3', date(2026, 10, 28), 13, 'America/Los_Angeles', 'before the earnings call'),
        source.TESLA: ('2026:q3', date(2026, 10, 21), 16, 'America/Chicago', 'after the US market closes'),
    }
    for result in source.fetch(date(2026, 10, 7), date(2027, 2, 1)):
        period, day, hour, zone, timing = expected[result.category]
        assert result.status == 'ok'
        release, call = result.events
        assert release.key == f'{result.category}:{period}:results'
        assert release.start == day
        assert type(release.start) is date
        assert release.phase == 'announcement'
        assert timing in release.description
        assert call.key == f'{result.category}:{period}:call'
        assert call.start == datetime(day.year, day.month, day.day, hour, 30, tzinfo=ZoneInfo(zone))
        assert call.phase == 'earnings-call'
        assert release.source_url == call.source_url
        assert release.certainty == call.certainty == 'confirmed'


def test_verified_schedules_with_only_past_dates_are_pending(monkeypatch):
    _mock_sources(monkeypatch, _documents())
    for result in source.fetch(date(2026, 11, 27), date(2027, 6, 1)):
        assert result.status == 'pending'
        assert result.events == []
        assert result.source_urls
        assert 'No upcoming' in result.notes[0]


def test_source_and_notice_failures_have_separate_health(monkeypatch):
    docs = _documents()
    del docs[source.MICROSOFT_FEED]
    del docs[TESLA_NOTICE]
    _mock_sources(monkeypatch, docs)
    microsoft, alphabet, tesla = source.fetch(date(2026, 10, 7), date(2027, 2, 1))
    assert (microsoft.status, alphabet.status, tesla.status) == ('unavailable', 'ok', 'partial')
    assert '403' in microsoft.notes[0]
    assert '403' in tesla.notes[0]
    assert len(tesla.events) == 1
    assert tesla.events[0].start == date(2026, 10, 21)
    assert 'after' not in tesla.events[0].description


def test_microsoft_reschedule_keeps_fiscal_identity(monkeypatch):
    docs = _documents()
    original = docs[source.MICROSOFT_FEED]
    item = original[original.rfind('<item>'):original.rfind('</item>') + len('</item>')]
    later = item.replace('Oct. 28, 2026', 'Oct. 29, 2026').replace('Wednesday', 'Thursday')
    docs[source.MICROSOFT_FEED] = original.replace(item, later + item)
    _mock_sources(monkeypatch, docs)
    microsoft, _, _ = source.fetch(date(2026, 10, 7), date(2027, 2, 1))
    assert [event.key for event in microsoft.events] == [
        'earnings_msft:2027:q1:results', 'earnings_msft:2027:q1:call',
    ]
    assert microsoft.events[0].start == date(2026, 10, 29)
    assert microsoft.events[1].start.date() == date(2026, 10, 29)


def test_microsoft_call_uses_its_own_date_when_published(monkeypatch):
    docs = _documents()
    docs[source.MICROSOFT_FEED] = docs[source.MICROSOFT_FEED].replace(
        'first-quarter financial results', 'second-quarter financial results'
    ).replace(
        'Wednesday, Oct. 28, 2026. The earnings conference call will be webcast at',
        'Thursday, Jan. 28, 2027. The earnings conference call will be webcast on Friday, Jan. 29, 2027, at'
    )
    _mock_sources(monkeypatch, docs)
    microsoft, _, _ = source.fetch(date(2027, 1, 28), date(2027, 2, 1))
    release, call = microsoft.events
    assert release.start == date(2027, 1, 28)
    assert call.start == datetime(2027, 1, 29, 14, 30, tzinfo=ZoneInfo('America/Los_Angeles'))


def test_microsoft_call_uses_webcast_time_when_release_time_is_also_stated(monkeypatch):
    docs = _documents()
    docs[source.MICROSOFT_FEED] = docs[source.MICROSOFT_FEED].replace(
        'first-quarter financial results', 'second-quarter financial results'
    ).replace(
        'Wednesday, Oct. 28, 2026. The earnings conference call will be webcast at',
        'Thursday, Jan. 28, 2027 at 1 p.m. Pacific Time. The earnings conference call will be webcast at'
    ).replace('after the close of the market ', '')
    _mock_sources(monkeypatch, docs)
    microsoft, _, _ = source.fetch(date(2027, 1, 28), date(2027, 2, 1))
    assert microsoft.events[1].start == datetime(2027, 1, 28, 14, 30, tzinfo=ZoneInfo('America/Los_Angeles'))


def test_alphabet_q4_fiscal_year_and_call_time_do_not_define_release_time(monkeypatch):
    docs = _documents()
    docs[source.ALPHABET_FEED] = docs[source.ALPHABET_FEED].replace(' before the conference call', '')
    _mock_sources(monkeypatch, docs)
    _, alphabet, _ = source.fetch(date(2026, 1, 10), date(2026, 2, 10))
    release, call = alphabet.events
    assert release.key == 'earnings_googl:2025:q4:results'
    assert release.start == date(2026, 2, 4)
    assert 'before' not in release.description
    assert call.start == datetime(2026, 2, 4, 13, 30, tzinfo=ZoneInfo('America/Los_Angeles'))
