"""Official Microsoft, Alphabet and Tesla quarterly earnings schedules."""

from datetime import date, datetime, timezone
import json
import re
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from dateutil.parser import parse as parse_date
from requests import RequestException

from src.models import Event, SourceResult
from src.sources.http import get

MICROSOFT = 'earnings_msft'
ALPHABET = 'earnings_googl'
TESLA = 'earnings_tsla'
COMPANIES = {MICROSOFT: 'Microsoft', ALPHABET: 'Alphabet', TESLA: 'Tesla'}
MICROSOFT_FEED = 'https://news.microsoft.com/source/feed/?s=earnings+release+date'
ALPHABET_NEWS = 'https://abc.xyz/investor/news/'
# Public Q4 feed used by the Alphabet Investor Relations News widget.
ALPHABET_FEED = 'https://abc.xyz/feed/PressRelease.svc/GetPressReleaseList?' + urlencode({
    'LanguageId': 1, 'bodyType': 2, 'pressReleaseDateFilter': 1,
    'categoryId': '1cb807d2-208f-4bc3-9133-6a9ad45ac3b0',
    'pageSize': 30, 'pageNumber': 0, 'tagList': '', 'includeTags': 'true',
    'year': -1, 'excludeSelection': 1,
})
TESLA_IR = 'https://ir.tesla.com/'

_QUARTERS = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4}
_ORDINAL = r'(first|second|third|fourth)[\s-]+quarter'
_MONTH = (
    r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|'
    r'Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?'
)
_MONTH_DAY = rf'{_MONTH}\s+\d{{1,2}}'
_FULL_DATE = rf'{_MONTH_DAY},?\s+\d{{4}}'
_WEEKDAY = r'(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+)?'
_AFTER_CLOSE = re.compile(r'after (?:the )?(?:close of (?:the )?(?:stock )?market|(?:stock )?market closes?)', re.I)
_TIME = re.compile(
    r'\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?\s*'
    r'(Pacific Time|Central Time|Eastern Time|PT|CT|ET|PDT|PST|CDT|CST|EDT|EST)\b',
    re.I,
)
_CALL_TIMING = re.compile(
    r'\b(?:earnings conference call|live (?:question and answer|Q&A) webcast)\b'
    rf'(?P<lead>(?:[^.!?]|\.(?=\s+\d)){{0,100}}?)\bat\s+(?P<time>{_TIME.pattern})',
    re.I,
)
_CALL_DATE = re.compile(
    rf'\bon {_WEEKDAY}(?P<day>{_MONTH_DAY})(?:,?\s+(?P<year>\d{{4}}))?',
    re.I,
)
_TIME_ZONES = {
    'pacific time': 'America/Los_Angeles', 'pt': 'America/Los_Angeles',
    'pdt': 'America/Los_Angeles', 'pst': 'America/Los_Angeles',
    'central time': 'America/Chicago', 'ct': 'America/Chicago',
    'cdt': 'America/Chicago', 'cst': 'America/Chicago',
    'eastern time': 'America/New_York', 'et': 'America/New_York',
    'edt': 'America/New_York', 'est': 'America/New_York',
}
_MICROSOFT_RELEASE = re.compile(
    rf'\bwill (?:publish|release) fiscal year (\d{{4}}) {_ORDINAL} '
    rf'financial results(?P<policy>[^.]*?)\s+on {_WEEKDAY}(?P<day>{_FULL_DATE})',
    re.I,
)
_ALPHABET_QUARTER = re.compile(rf'{_ORDINAL}(?: and fiscal year)?\s+(\d{{4}})', re.I)
_ALPHABET_CALL = re.compile(
    rf'conference call to discuss [^.]+?\bon {_WEEKDAY}(?P<day>{_MONTH_DAY})'
    r'(?:,?\s+(?P<year>\d{4}))?,?\s+at (?P<time>[^()]+)',
    re.I,
)
_ALPHABET_RELEASE = re.compile(
    rf'\bon {_WEEKDAY}(?P<day>{_FULL_DATE})\s+to view the earnings release(?P<policy>[^.]*)',
    re.I,
)
_TESLA_RELEASE = re.compile(
    rf'Tesla will (?:post|release) its financial results for the {_ORDINAL} of (\d{{4}})'
    rf'(?P<policy>[^.]*?)\s+on {_WEEKDAY}(?P<day>{_FULL_DATE})',
    re.I,
)


def _html_text(html: str) -> str:
    return ' '.join(BeautifulSoup(html, 'html.parser').get_text(' ', strip=True).split())


def _day(start: date | datetime) -> date:
    return start.date() if isinstance(start, datetime) else start


def _official_url(base: str, href: str, prefix: str) -> str:
    url = urljoin(base, href)
    host = urlsplit(base).netloc
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc != host or not parts.path.startswith(prefix):
        raise ValueError(f'Unexpected earnings notice URL for {host}')
    return url


def _results(category: str, year: int, quarter: int, day: date, url: str, policy: str = '') -> Event:
    period = f'FY{year} Q{quarter}' if category == MICROSOFT else f'Q{quarter} {year}'
    timing = f' {policy}' if policy else ''
    return Event(
        f'{category}:{year}:q{quarter}:results', category,
        f'{COMPANIES[category]} {period} earnings release', day, url,
        f'{COMPANIES[category]} publishes its quarterly financial results.{timing}',
    )


def _call(results: Event, text: str, call_day: date | None = None) -> Event | None:
    match = _TIME.match(text)
    if not match:
        return None
    hour = int(match[1])
    if not 1 <= hour <= 12:
        raise ValueError('Invalid earnings call hour')
    zone = ZoneInfo(_TIME_ZONES[match[4].lower()])
    start = datetime.combine(call_day or _day(results.start), datetime.min.time()).replace(
        hour=hour % 12 + (12 if match[3].lower() == 'p' else 0),
        minute=int(match[2] or 0),
        tzinfo=zone,
    )
    return Event(
        results.key.removesuffix(':results') + ':call', results.category,
        results.title.removesuffix(' earnings release') + ' earnings call', start,
        results.source_url, f'{COMPANIES[results.category]} discusses its quarterly financial results.',
        phase='earnings-call',
    )


def _notice_call(results: Event, text: str) -> Event | None:
    timing = _CALL_TIMING.search(text)
    if timing is None:
        return None
    after_time = text[timing.end():].lstrip()
    alternate_zone = re.match(r'^\([^()]*\)', after_time)
    if alternate_zone:
        after_time = after_time[alternate_zone.end():].lstrip()
    stated_date = _CALL_DATE.search(timing['lead']) or _CALL_DATE.match(after_time)
    call_day = None
    if stated_date:
        year = stated_date['year'] or _day(results.start).year
        call_day = parse_date(f"{stated_date['day']} {year}").date()
    return _call(results, timing['time'], call_day)


def _microsoft_notice(body: str, url: str) -> tuple[Event, Event | None]:
    text = _html_text(body)
    release = _MICROSOFT_RELEASE.search(text)
    if release is None:
        raise ValueError('Microsoft notice is missing a dated fiscal quarter release')
    release_day = parse_date(release['day']).date()
    after_close = 'Scheduled after the US market closes.' if _AFTER_CLOSE.search(release['policy']) else ''
    results = _results(MICROSOFT, int(release[1]), _QUARTERS[release[2].lower()], release_day, url, after_close)
    return results, _notice_call(results, text[release.end():])


def _alphabet_notice(title: str, body: str, url: str) -> tuple[Event, Event | None]:
    period = _ALPHABET_QUARTER.search(title)
    text = _html_text(body)
    release = _ALPHABET_RELEASE.search(text)
    call = _ALPHABET_CALL.search(text)
    if not period or not release:
        raise ValueError('Alphabet notice is missing a dated quarterly earnings release')
    release_day = parse_date(release['day']).date()
    policy = ''
    if _AFTER_CLOSE.search(release['policy']):
        policy = 'Scheduled after the US market closes.'
    elif re.search(r'\bbefore the (?:earnings |conference )?call\b', release['policy'], re.I):
        policy = 'Scheduled before the earnings call.'
    results = _results(ALPHABET, int(period[2]), _QUARTERS[period[1].lower()], release_day, url, policy)
    if call:
        call_day = parse_date(f"{call['day']} {call['year'] or release_day.year}").date()
        return results, _call(results, call['time'], call_day)
    return results, None


def _tesla_schedule(html: str) -> list[tuple[int, int, date, str]]:
    soup = BeautifulSoup(html, 'html.parser')
    for table in soup.select('table'):
        headers = {h.get_text(' ', strip=True).lower() for h in table.select('th')}
        if 'earnings date' in headers:
            break
    else:
        raise ValueError('Tesla quarterly earnings table is missing')
    rows = []
    year = None
    for row in table.select('tr'):
        cells = row.find_all(['th', 'td'], recursive=False)
        values = [cell.get_text(' ', strip=True) for cell in cells]
        year = next((int(value) for value in values if re.fullmatch(r'20\d{2}', value)), year)
        for index, value in enumerate(values):
            if not re.fullmatch(r'Q[1-4]', value) or year is None:
                continue
            earnings_day = values[index + 1]
            if earnings_day.upper() in ('', 'TBD', 'TBA', 'N/A', '-', '–', '—'):
                break
            url = TESLA_IR
            for cell in cells[index + 1:index + 3]:
                link = cell.find('a', href=True)
                if link:
                    candidate = urlsplit(urljoin(TESLA_IR, link['href']))
                    if candidate.scheme == 'https' and candidate.netloc == 'ir.tesla.com' and candidate.path.startswith('/press-release/'):
                        url = candidate.geturl()
                        break
            if not re.fullmatch(_FULL_DATE, earnings_day, re.I):
                raise ValueError(f'Unrecognized Tesla earnings date {earnings_day!r}')
            rows.append((year, int(value[1]), parse_date(earnings_day).date(), url))
            break
    if not rows:
        raise ValueError('No dated Tesla quarterly earnings rows')
    return rows


def _tesla_notice(html: str, summary: Event) -> tuple[Event, Event | None]:
    text = _html_text(html)
    release = _TESLA_RELEASE.search(text)
    if release is None:
        raise ValueError('Tesla notice is missing a dated quarterly release')
    year, quarter = int(release[2]), _QUARTERS[release[1].lower()]
    release_day = parse_date(release['day']).date()
    after_close = 'Scheduled after the US market closes.' if _AFTER_CLOSE.search(release['policy']) else ''
    results = _results(TESLA, year, quarter, release_day, summary.source_url, after_close)
    if results.key != summary.key or results.start != summary.start:
        raise ValueError('Tesla earnings notice disagrees with the quarterly schedule')
    return results, _notice_call(results, text[release.end():])


def _notice_pairs(category: str, text: str) -> tuple[list[tuple[Event, Event | None]], list[str]]:
    if category == MICROSOFT:
        rss = ElementTree.fromstring(text)
        articles = [
            (item.findtext('title', ''), item.findtext('link', ''),
             item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded', ''))
            for item in rss.findall('./channel/item')
        ]
        matching = 'microsoft announces quarterly earnings release date'
        base = MICROSOFT_FEED
        prefix = '/source/'
    else:
        articles = [
            (item['Headline'], item['LinkToDetailPage'], item['Body'])
            for item in json.loads(text)['GetPressReleaseListResult']
        ]
        matching = 'alphabet announces date of '
        base = ALPHABET_NEWS
        prefix = '/investor/news/news-details/'
    pairs = []
    notes = []
    for title, href, body in articles:
        heading = title.strip().lower()
        if not heading.startswith(matching):
            continue
        if category == ALPHABET and 'financial results conference call' not in heading:
            continue
        try:
            url = _official_url(base, href, prefix)
            if category == MICROSOFT:
                pairs.append(_microsoft_notice(body, url))
            else:
                pairs.append(_alphabet_notice(title, body, url))
        except ValueError as error:
            notes.append(str(error))
    if not pairs:
        raise ValueError(f'No readable {COMPANIES[category]} earnings date announcements in the official feed')
    return pairs, notes


def _result(category: str, urls: list[str], pairs: list[tuple[Event, Event | None]],
            notes: list[str], today: date, horizon: date) -> SourceResult:
    events = []
    seen = set()
    for results, call in pairs:
        if results.key in seen:
            continue
        seen.add(results.key)
        release_in_window = today <= _day(results.start) <= horizon
        call_in_window = call and today <= _day(call.start) <= horizon
        if release_in_window:
            events.append(results)
            if call is None:
                notes.append(f'No exact call time was verified for {results.title}.')
        if call_in_window:
            events.append(call)
        if release_in_window or call_in_window:
            urls.append(results.source_url)
    if notes:
        status = 'partial'
    elif events:
        status = 'ok'
    else:
        status = 'pending'
        upcoming = [_day(results.start) for results, _ in pairs if _day(results.start) > horizon]
        if upcoming:
            notes.append(f'Next announced {COMPANIES[category]} earnings date is {min(upcoming)}, outside this calendar window.')
        else:
            latest = max(_day(results.start) for results, _ in pairs)
            notes.append(f'No upcoming {COMPANIES[category]} earnings date announced. Latest dated release in the official source was {latest}.')
    verified = datetime.now(timezone.utc).replace(microsecond=0).isoformat() if status == 'partial' and events else None
    return SourceResult(category, events, list(dict.fromkeys(urls)), notes, status, verified_at=verified)


def _tesla_results(today: date, horizon: date) -> SourceResult:
    pairs = []
    notes = []
    for year, quarter, day, url in _tesla_schedule(get(TESLA_IR).text):
        results = _results(TESLA, year, quarter, day, url)
        if url == TESLA_IR or not today <= day <= horizon:
            pairs.append((results, None))
            continue
        try:
            pairs.append(_tesla_notice(get(url).text, results))
        except (RequestException, ValueError) as error:
            pairs.append((results, None))
            notes.append(f'Tesla release timing details unavailable: {error}')
    return _result(TESLA, [TESLA_IR], pairs, notes, today, horizon)


def fetch(today: date, horizon: date) -> list[SourceResult]:
    results = []
    for category, urls in (
        (MICROSOFT, [MICROSOFT_FEED]),
        (ALPHABET, [ALPHABET_FEED, ALPHABET_NEWS]),
        (TESLA, [TESLA_IR]),
    ):
        try:
            if category == TESLA:
                results.append(_tesla_results(today, horizon))
            else:
                pairs, notes = _notice_pairs(category, get(urls[0]).text)
                results.append(_result(category, urls, pairs, notes, today, horizon))
        except (RequestException, ValueError, KeyError, TypeError, IndexError, ElementTree.ParseError) as error:
            results.append(SourceResult(category, source_urls=urls, status='unavailable',
                                        notes=[f'{COMPANIES[category]} official schedule unavailable: {error}']))
    return results
