"""Official investor schedules for Apple, Amazon, NVIDIA and Meta."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from src.models import Event, SourceResult
from src.sources.http import get

ISSUERS = {
    'aapl': ('Apple', 'https://investor.apple.com/investor-relations/'),
    'amzn': ('Amazon', 'https://ir.aboutamazon.com/events/'),
    'nvda': ('NVIDIA', 'https://investor.nvidia.com/events-and-presentations/events-and-presentations/'),
    'meta': ('Meta', 'https://investor.atmeta.com/investor-events/'),
}
NEWS_PATHS = {'amzn': '/news-release/', 'nvda': '/news/', 'meta': '/investor-news/'}
NOTICE_HEADLINES = {
    'amzn': re.compile(r'^Amazon\.com to Webcast .*Quarter.* Results', re.I),
    'nvda': re.compile(r'^NVIDIA Sets Conference Call for .*Quarter.* Financial Results', re.I),
    'meta': re.compile(r'^Meta to Announce .*Quarter.* Results', re.I),
}
ORDINALS = {'first': 1, '1st': 1, 'second': 2, '2nd': 2, 'third': 3, '3rd': 3, 'fourth': 4, '4th': 4}
QUARTER = r'\b(?:Q([1-4])|(' + '|'.join(ORDINALS) + r')[- ]+quarter)\b'
FISCAL_YEAR = r'\b(?:FY|fiscal(?: year)?)\s*(20\d{2}|\d{2})\b'
MONTH = (
    r'January|February|March|April|May|June|July|August|September|October|November|December'
)
NOTICE_DATE = rf'(?P<month>{MONTH}) (?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,\s*(?P<year>20\d{{2}}))?'
NOTICE_TIME = r'(?P<hour>1[0-2]|[1-9])(?::(?P<minute>[0-5]\d))?\s*(?P<period>[ap])\.?\s*m\.?\s*(?P<zone>[PE](?:[DS])?T)\b'
PACIFIC = ZoneInfo('America/Los_Angeles')
EASTERN = ZoneInfo('America/New_York')
# Q4 displays PST/EST on some records year-round. Treat these labels as local
# wall time, as corroborated by the issuer's PT/ET pairs in its press notices.
ZONES = {'PT': PACIFIC, 'PST': PACIFIC, 'PDT': PACIFIC, 'ET': EASTERN, 'EST': EASTERN, 'EDT': EASTERN}
COMMON_PARAMS = dict(LanguageId=1, pageNumber=0, tagList='', includeTags='false', year=-1, excludeSelection=1)
EVENT_LIST_LIMIT = 48


def feed_url(url: str, name: str, **params) -> str:
    return urljoin(url, f'/feed/{name}.svc/Get{name}List?{urlencode(COMMON_PARAMS | params)}')


def feed_rows(payload: object, name: str, title_field: str, date_field: str) -> list[dict]:
    rows = payload.get(f'Get{name}ListResult') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not row.get(title_field) or not row.get(date_field)
        for row in rows
    ):
        raise ValueError(f'Unexpected Q4 {name} feed structure')
    return rows


def fiscal_period(text: str) -> tuple[int, int] | None:
    quarter = re.search(QUARTER, text, re.I)
    if not quarter:
        return None
    number = int(quarter[1]) if quarter[1] else ORDINALS[quarter[2].lower()]
    year = re.search(FISCAL_YEAR, text, re.I) or re.search(r'\b(20\d{2})\b', text)
    if not year:
        return None
    fiscal_year = int(year[1])
    return fiscal_year + (2000 if fiscal_year < 100 else 0), number


def official_url(ticker: str, path: str) -> str:
    page = ISSUERS[ticker][1]
    result = urljoin(page, path)
    address = urlsplit(result)
    if not path or address.scheme != 'https' or address.netloc != urlsplit(page).netloc:
        raise ValueError('Missing issuer-hosted event or announcement link')
    return result


def earnings_event(
    ticker: str,
    period: tuple[int, int],
    start: date | datetime,
    url: str,
    phase: str,
    description: str,
    certainty: str = 'confirmed',
) -> Event:
    year, quarter = period
    label = 'Earnings Call' if phase == 'earnings-call' else 'Earnings Release'
    if certainty == 'provisional':
        label += ' (Approximate Time)'
    return Event(
        f'{ticker}:FY{year}:Q{quarter}:{phase}', f'earnings_{ticker}',
        f'{ISSUERS[ticker][0]} | FY{year} Q{quarter} {label}',
        start, url, description, certainty, phase,
    )


def call_event(ticker: str, period: tuple[int, int], start: date | datetime, url: str) -> Event:
    timing = 'Call time published by investor relations.' if isinstance(start, datetime) else 'Call time is unspecified.'
    return earnings_event(
        ticker, period, start, url, 'earnings-call',
        f'Official conference call to discuss quarterly financial results. {timing}',
    )


def q4_datetime(text: str) -> datetime:
    return datetime.strptime(text, '%m/%d/%Y %H:%M:%S')


def parse_event_feed(ticker: str, payload: object, today: date, horizon: date) -> list[Event]:
    rows = feed_rows(payload, 'Event', 'Title', 'StartDate')
    # A full page containing only upcoming rows cannot prove schedule coverage.
    if len(rows) >= EVENT_LIST_LIMIT and all(q4_datetime(row['StartDate']).date() >= today for row in rows):
        raise ValueError('Upcoming investor events filled the bounded Q4 feed page')
    events = {}
    found_earnings = False
    for row in rows:
        title = row['Title']
        if not re.search(r'\b(earnings|(?:financial|quarter(?: 20\d{2})?) results)\b', title, re.I):
            continue
        if re.search(r'\b(?:test|follow[- ]?up)\b', title, re.I):
            continue
        raw_start = q4_datetime(row['StartDate'])
        period = fiscal_period(title)
        if not period:
            if raw_start.date() >= today:
                raise ValueError(f'Unrecognized reporting period in event title: {title}')
            continue
        found_earnings = True
        if not today <= raw_start.date() <= horizon:
            continue
        zone = row.get('TimeZone')
        if not zone or zone == '0':
            start = raw_start.date()
        elif zone in ZONES:
            start = raw_start.replace(tzinfo=ZONES[zone])
        else:
            raise ValueError(f'Unrecognized earnings call time zone: {zone}')
        url = official_url(ticker, row.get('LinkToDetailPage') or '')
        if re.search(r'\b(?:earnings|financial results) (?:release|announcement)\b', title, re.I) and not re.search(r'\bcall\b', title, re.I):
            event = earnings_event(ticker, period, start, url, 'announcement',
                                   'Official quarterly financial results release listed on the issuer event schedule.')
        else:
            event = call_event(ticker, period, start, url)
        if event.key in events and events[event.key].start != event.start:
            raise ValueError(f'Conflicting official dates for {event.key}')
        events.setdefault(event.key, event)
    if not found_earnings:
        raise ValueError('No recognized earnings entries in the combined Q4 events schedule and archive')
    return list(events.values())


def notice_date(match: re.Match, published: date) -> date:
    year = int(match['year']) if match['year'] else published.year
    month = datetime.strptime(match['month'], '%B').month
    day = date(year, month, int(match['day']))
    if not match['year'] and day < published:
        day = day.replace(year=year + 1)
    return day


def notice_time(match: re.Match, day: date) -> datetime:
    hour = int(match['hour']) % 12 + (12 if match['period'].lower() == 'p' else 0)
    return datetime(day.year, day.month, day.day, hour, int(match['minute'] or 0), tzinfo=ZONES[match['zone'].upper()])


def parse_notice(ticker: str, title: str, html: str, url: str, published: date) -> list[Event]:
    body = ' '.join(BeautifulSoup(html, 'html.parser').get_text(' ', strip=True).split())
    period = fiscal_period(title) or fiscal_period(body)
    if not period:
        raise ValueError(f'Unrecognized reporting period in announcement: {title}')
    if ticker == 'meta':
        release = re.search(
            rf'financial results will be released (?:(?P<session>after market close|before market open) )?'
            rf'on (?:[A-Za-z]+, )?{NOTICE_DATE}', body, re.I,
        )
        if not release:
            raise ValueError(f'Unrecognized financial results schedule: {title}')
        day = notice_date(release, published)
        session = release['session']
        timing = f' The company specifies {session.lower()}.' if session else ''
        results = [earnings_event(ticker, period, day, url, 'announcement',
                                 'Official quarterly financial results release date.' + timing)]
        call = re.search(rf'will host a conference call(?P<detail>[^.;]{{0,120}}?) at {NOTICE_TIME}', body, re.I)
        if call:
            suffix = body[call.end():]
            alternate = re.match(rf'\s*[/\(]\s*{NOTICE_TIME}\s*\)?', suffix, re.I)
            if alternate:
                suffix = suffix[alternate.end():]
            detail = f"{call['detail']} {re.split(r'[.;]', suffix, maxsplit=1)[0]}"
            explicit_day = re.search(rf'\b{NOTICE_DATE}', detail, re.I)
            if explicit_day:
                day = notice_date(explicit_day, published)
            elif not re.search(r'\b(?:the same day|later that day)\b', detail, re.I):
                return results
            results.append(call_event(ticker, period, notice_time(call, day), url))
        return results

    call = re.search(
        rf'will (?:hold|host) a conference call[^.;]{{0,150}}? on (?:[A-Za-z]+, )?'
        rf'{NOTICE_DATE},? at {NOTICE_TIME}', body, re.I,
    )
    if not call:
        raise ValueError(f'Unrecognized earnings call schedule: {title}')
    day = notice_date(call, published)
    events = [call_event(ticker, period, notice_time(call, day), url)]
    if ticker == 'nvda':
        release = re.search(
            rf'results (?:are|will be) publicly announced at (?P<approx>approximately )?{NOTICE_TIME}',
            body, re.I,
        )
        if release:
            start = notice_time(release, day)
            approximate = bool(release['approx'])
            timing = ' The company describes the time as approximate.' if approximate else ''
            events.append(earnings_event(ticker, period, start, url, 'announcement',
                                         'Official quarterly financial results release time.' + timing,
                                         'provisional' if approximate else 'confirmed'))
    return events


def press_notices(ticker: str, today: date) -> list[Event]:
    name = 'PressRelease'
    url = feed_url(ISSUERS[ticker][1], name, pageSize=50, bodyType=0, pressReleaseDateFilter=1, categoryId='')
    rows = feed_rows(get(url).json(), name, 'Headline', 'PressReleaseDate')
    if not rows:
        raise ValueError('Issuer press release archive is empty')
    events = {}
    # Earlier notices are covered by the full event archive. These headlines
    # supply the latest explicit timing and complement the webcast data.
    for row in sorted(rows, key=lambda row: q4_datetime(row['PressReleaseDate']), reverse=True):
        if not NOTICE_HEADLINES[ticker].search(row['Headline']):
            continue
        published = q4_datetime(row['PressReleaseDate']).date()
        if not today - timedelta(days=120) <= published <= today:
            continue
        url = official_url(ticker, row.get('LinkToDetailPage') or '')
        for event in parse_notice(ticker, row['Headline'], get(url).text, url, published):
            events.setdefault(event.key, event)
    return list(events.values())


def fetch_issuer(ticker: str, today: date, horizon: date) -> SourceResult:
    company, page = ISSUERS[ticker]
    category = f'earnings_{ticker}'
    sources = [page]
    notes = []
    scheduled = {}
    try:
        url = feed_url(
            page, 'Event', eventSelection=3, eventDateFilter=3, pageSize=EVENT_LIST_LIMIT,
            includeFinancialReports='false', includePresentations='false',
            includePressReleases='false', sortOperator=1,
        )
        scheduled = {event.key: event for event in parse_event_feed(ticker, get(url).json(), today, horizon)}
    except Exception as error:
        notes.append(f'{company} investor events could not be verified ({type(error).__name__}: {error}).')

    events = dict(scheduled)
    if ticker in NOTICE_HEADLINES:
        sources.append(urljoin(page, NEWS_PATHS[ticker]))
        try:
            notices = press_notices(ticker, today)
        except Exception as error:
            notes.append(f'{company} press notices could not be verified ({type(error).__name__}: {error}).')
        else:
            mismatches = set()
            for event in notices:
                official_event = scheduled.get(event.key)
                if official_event and official_event.start != event.start:
                    mismatches.add(event.key.rsplit(':', 1)[0])
            if mismatches:
                notes.append(f'{company} investor events and a press notice differ. The current investor event schedule supplies timing.')
            for event in notices:
                day = event.start.date() if isinstance(event.start, datetime) else event.start
                if today <= day <= horizon and event.key.rsplit(':', 1)[0] not in mismatches:
                    events.setdefault(event.key, event)

    if notes:
        status = 'partial' if events else 'unavailable'
    elif events:
        status = 'ok'
    else:
        status = 'pending'
        notes.append(f'{company} investor relations has no announced earnings date in the calendar window.')
    verified = datetime.now(timezone.utc).isoformat() if events or status == 'pending' else None
    return SourceResult(category, list(events.values()), sources, notes, status, verified_at=verified)


def fetch(today: date, horizon: date) -> list[SourceResult]:
    with ThreadPoolExecutor(max_workers=len(ISSUERS)) as pool:
        return list(pool.map(lambda ticker: fetch_issuer(ticker, today, horizon), ISSUERS))
