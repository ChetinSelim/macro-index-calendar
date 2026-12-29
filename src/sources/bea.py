"""Official BEA PCE release feed, with official schedule HTML as fallback."""
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from icalendar import Calendar
from src.models import Event, SourceResult
from src.sources.http import get

URL = 'https://www.bea.gov/news/schedule'
NEXT_URL = URL + '/next-year'
ICS_URL = URL + '/ics/online-calendar-subscription.ics'
NY = ZoneInfo('America/New_York')


def _event(title: str, start: datetime, source: str) -> Event:
    match = re.fullmatch(r'Personal Income and Outlays,\s*([A-Za-z]+(?:\s+and\s+[A-Za-z]+)?)\s+(\d{4})', title.strip(), re.I)
    if not match:
        raise ValueError(f'PCE release has unknown reporting period: {title}')
    periods = [datetime.strptime(f'{month} {match[2]}', '%B %Y').strftime('%Y-%m') for month in re.split(r'\s+and\s+', match[1], flags=re.I)]
    period = '+'.join(periods)
    if start.tzinfo is None:
        raise ValueError('BEA release time is timezone-naive')
    return Event(f'pce:{period}', 'pce', f'US PCE / Personal Income and Outlays ({period})', start.astimezone(NY), source,
        f'Personal Income and Outlays for {match[1]} {match[2]}, including PCE price indexes. Official release time in America/New_York.')


def parse_ics(content: bytes | str) -> list[Event]:
    events = []
    for item in Calendar.from_ical(content).walk('VEVENT'):
        title = str(item.get('SUMMARY', ''))
        if not title.lower().startswith('personal income and outlays,'):
            continue
        if str(item.get('STATUS', '')).upper() == 'CANCELLED':
            raise ValueError('Cancelled BEA release requires HTML verification')
        start = item.decoded('DTSTART')
        if not isinstance(start, datetime):
            raise ValueError('BEA PCE ICS event lost release time')
        events.append(_event(title, start, ICS_URL))
    if not events:
        raise ValueError('No PCE releases in BEA calendar')
    return events


def parse_html(html: str, source: str = URL) -> list[Event]:
    soup = BeautifulSoup(html, 'html.parser')
    table = soup.select_one('#release-schedule-table')
    if table is None:
        raise ValueError('BEA release table missing')
    year = re.search(r'Year\s+(\d{4})', table.get_text(' ', strip=True))
    if not year:
        raise ValueError('BEA release table lost year')
    events = []
    for row in table.select('tbody tr'):
        title = row.select_one('.release-title')
        if not title or not title.get_text(' ', strip=True).lower().startswith('personal income and outlays,'):
            continue
        date_cell = row.select_one('.scheduled-date')
        day, clock = date_cell.select_one('.release-date'), date_cell.select_one('small')
        if day is None or clock is None:
            raise ValueError('BEA PCE date/time missing')
        start = datetime.strptime(f'{day.get_text(strip=True)} {year[1]} {clock.get_text(strip=True)}', '%B %d %Y %I:%M %p').replace(tzinfo=NY)
        events.append(_event(title.get_text(' ', strip=True), start, source))
    if not events:
        raise ValueError('No PCE releases in BEA HTML table')
    return events


def _unique_periods(events, today, horizon):
    by_key = {}
    for event in events:
        if not today <= event.start.date() <= horizon:
            continue
        if event.key in by_key and by_key[event.key].start != event.start:
            raise ValueError(f'Conflicting BEA times for {event.key}')
        by_key[event.key] = event
    return sorted(by_key.values(), key=lambda e: e.start)


def fetch(today: date, horizon: date) -> list[SourceResult]:
    notes = []
    urls = [ICS_URL]
    incomplete = False
    try:
        events = _unique_periods(parse_ics(get(ICS_URL).content), today, horizon)
        if not events:
            raise ValueError('No in-window PCE releases in BEA feed')
    except Exception as exc:
        notes.append(f'ICS fetch/parse failed ({type(exc).__name__}: {exc}); using fresh official HTML schedules.')
        events = []
        for year, url in ((today.year, URL), (today.year + 1, NEXT_URL)):
            if year > horizon.year:
                continue
            urls.append(url)
            try:
                rows = parse_html(get(url).text, url)
                if any(e.first_day.year != year for e in rows):
                    raise ValueError('BEA schedule year does not match page')
                events.extend(_unique_periods(rows, today, horizon))
            except Exception as error:
                incomplete = True
                notes.append(f'BEA {year} schedule unavailable ({type(error).__name__}: {error}). '
                             'Previously verified releases for that year are retained if available.')
        events = _unique_periods(events, today, horizon)
    notes.append(f'Published PCE coverage ends {max(e.start.date() for e in events)}; later dates are not inferred.' if events else 'No published PCE dates in requested window.')
    status = ('partial' if incomplete else 'ok') if events else 'unavailable'
    verified = datetime.now(timezone.utc).isoformat() if status == 'partial' else None
    return [SourceResult('pce', events, urls, notes, status, verified_at=verified)]
