"""Federal Reserve published FOMC decisions, never a generated meeting rule."""
import calendar
import re
from datetime import date, datetime, time, timezone
from io import BytesIO
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from src.models import Event, SourceResult
from src.sources.http import get
from src.sources.fomc_minutes import append_releases
from src.state import IntegrityError

URL = 'https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm'
TIME_URL = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20130313a.htm'
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})


def parse(html: str) -> list[Event]:
    soup = BeautifulSoup(html, 'html.parser')
    events = []
    for panel in soup.select('div.panel'):
        heading = panel.find(re.compile('^h[1-6]$'))
        match = re.search(r'(\d{4}) FOMC Meetings', heading.get_text(' ', strip=True) if heading else '')
        if not match:
            continue
        year = int(match[1])
        ordinal = 0
        for row in panel.select('.fomc-meeting'):
            month_node, day_node = row.select_one('.fomc-meeting__month'), row.select_one('.fomc-meeting__date')
            if not month_node or not day_node:
                raise ValueError('FOMC meeting row lost month/date fields')
            days = day_node.get_text(' ', strip=True)
            # Notation votes are not scheduled rate-setting meetings.
            if 'notation vote' in days.lower():
                continue
            ordinal += 1
            month = month_node.get_text(' ', strip=True).split('/')[-1].lower()
            match_day = re.fullmatch(r'(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s*\*?', days)
            if not match_day or month not in MONTHS:
                raise ValueError(f'Unrecognized FOMC date: {month} {days}')
            start = datetime.combine(date(year, MONTHS[month], int(match_day[2] or match_day[1])), time(14), ZoneInfo('America/New_York'))
            # Calendar explicitly says dates are tentative until the preceding meeting.
            events.append(Event(f'fomc:{year}:meeting-{ordinal}', 'fomc', 'FOMC policy decision', start, URL,
                'Policy statement on the final meeting day at 14:00 America/New_York. '
                'Published meeting date; tentative until confirmed at the preceding meeting. '
                f'Time policy: {TIME_URL}', 'provisional'))
    # Fed publishes the first meeting of the following year in a prose note.
    for match in re.finditer(r'(?:two-day meeting is scheduled for)\s+([A-Za-z]+)\s+(\d{1,2})[-–](\d{1,2}),?\s+(\d{4})', soup.get_text(' ', strip=True)):
        year, month, day = int(match[4]), MONTHS[match[1].lower()], int(match[3])
        key = f'fomc:{year}:meeting-1'
        if not any(e.key == key for e in events):
            events.append(Event(key, 'fomc', 'FOMC policy decision', datetime(year, month, day, 14, tzinfo=ZoneInfo('America/New_York')), URL,
                f'Published tentative meeting date. Policy statement at 14:00 America/New_York. Time policy: {TIME_URL}', 'provisional'))
    if not events:
        raise ValueError('No FOMC meeting rows found')
    return events


def confirmed_next_date(text: str) -> date:
    """Read the explicit agreement in minutes, not a generic tentative schedule."""
    text = ' '.join(text.split())
    months = '|'.join(calendar.month_name[1:])
    match = re.search(
        rf'It was agreed that the next meeting of the Committee would be held on '
        rf'[^.]+?\b({months})\s+(\d{{1,2}})\s*[-–—]\s*'
        rf'(?:({months})\s+)?(\d{{1,2}}),\s*(\d{{4}})\.', text, re.I,
    )
    if not match:
        raise ValueError('Minutes contain no recognized explicit next-meeting agreement')
    year = int(match[5])
    first_month = MONTHS[match[1].lower()]
    last_month = MONTHS[(match[3] or match[1]).lower()]
    first = date(year - int(first_month > last_month), first_month, int(match[2]))
    last = date(year, last_month, int(match[4]))
    if not 1 <= (last - first).days <= 2:
        raise ValueError('Unexpected next-meeting date range in minutes')
    return last


def confirmation_links(html: str, preceding: date) -> list[str]:
    """Only links actually published by the Fed for the preceding meeting."""
    links = set()
    stamp = preceding.strftime('%Y%m%d')
    paths = {f'/monetarypolicy/fomcminutes{stamp}.htm',
             f'/monetarypolicy/files/fomcminutes{stamp}.pdf'}
    for node in BeautifulSoup(html, 'html.parser').select('a[href]'):
        url = urljoin(URL, node['href'])
        parts = urlsplit(url)
        if parts.scheme == 'https' and parts.netloc == 'www.federalreserve.gov' and parts.path in paths:
            links.add(url)
    return sorted(links, key=lambda url: url.endswith('.pdf'))


def fetch(today: date, horizon: date) -> list[SourceResult]:
    html = get(URL).text
    all_events = parse(html)
    result = decision_schedule(html, all_events, today, horizon)
    incomplete = append_releases(result, all_events, today, horizon, get)
    if result.events and (incomplete or result.status == 'unavailable'):
        result.status = 'partial'
        result.verified_at = datetime.now(timezone.utc).isoformat()
    return [result]


def decision_schedule(html, all_events, today, horizon):
    events = [e for e in all_events if today <= e.start.date() <= horizon]
    if not events:
        return SourceResult('fomc', source_urls=[URL, TIME_URL], status='unavailable', notes=['No published FOMC meetings in requested window.'])
    sources = [URL, TIME_URL]
    notes = ['Only published dates included. Decision dates remain provisional unless explicitly confirmed in the preceding meeting minutes.',
             f'Published coverage ends {max(e.start.date() for e in events)}; later dates are not inferred.']
    upcoming = min(events, key=lambda e: e.start)
    preceding = max((e.start.date() for e in all_events if e.start.date() < upcoming.start.date()), default=None)
    links = confirmation_links(html, preceding) if preceding and preceding < today else []
    errors = []
    for url in links:
        sources.append(url)
        try:
            response = get(url)
            if url.endswith('.pdf'):
                from pypdf import PdfReader
                text = ' '.join(page.extract_text() or '' for page in PdfReader(BytesIO(response.content)).pages)
            else:
                text = BeautifulSoup(response.content.decode('utf-8-sig'), 'html.parser').get_text(' ', strip=True)
            confirmed = confirmed_next_date(text)
        except Exception as error:
            errors.append(f'{url}: {type(error).__name__}: {error}')
            continue
        if confirmed != upcoming.start.date():
            raise IntegrityError('FOMC preceding minutes disagree with the published next meeting date; review required')
        upcoming.certainty = 'confirmed'
        upcoming.description = (
            'Policy statement on the final meeting day at 14:00 America/New_York. '
            f'Meeting date explicitly confirmed at the preceding meeting. Confirmation: {url}. '
            f'Time policy: {TIME_URL}'
        )
        notes.append(f'{confirmed}: confirmed by {url}.')
        break
    failed = bool(links) and upcoming.certainty != 'confirmed'
    if failed:
        notes.append('Could not verify preceding-meeting confirmation: ' + '; '.join(errors))
    elif not links:
        notes.append('Preceding-meeting minutes are not yet linked; no confirmation is inferred merely from elapsed time.')
    return SourceResult('fomc', events, sources, notes, 'partial' if failed else 'ok',
                         verified_at=datetime.now(timezone.utc).isoformat() if failed else None)
