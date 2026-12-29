"""BLS Employment Situation and CPI; official feed, HTML, then reviewed seed.

A blocked source is never worked around. Offline records retain their review
stamp and are partial, with a bounded maximum age.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from icalendar import Calendar
from src.models import Event, SourceResult
from src.sources.http import get

ICS_URL = 'https://www.bls.gov/schedule/news_release/bls.ics'
URLS = {'nfp': 'https://www.bls.gov/schedule/news_release/empsit.htm', 'cpi': 'https://www.bls.gov/schedule/news_release/cpi.htm'}
NAMES = {'nfp': 'Employment Situation', 'cpi': 'Consumer Price Index'}
SEED = Path(__file__).resolve().parents[2] / 'data' / 'macro-bls-reviewed.json'
MAX_SEED_AGE = timedelta(days=90)
NY = ZoneInfo('America/New_York')


def _event(category: str, period: str, start: datetime, source: str) -> Event:
    if start.tzinfo is None:
        raise ValueError('BLS event has no timezone')
    return Event(f'{category}:{period}', category, f'US {NAMES[category]} ({period})', start.astimezone(NY), source,
        f'{NAMES[category]} for reporting month {period}. BLS times are Eastern Time (America/New_York).')


def _unique_periods(events):
    by_key = {}
    for event in events:
        if event.key in by_key and by_key[event.key].start != event.start:
            raise ValueError(f'Conflicting BLS times for {event.key}')
        by_key[event.key] = event
    return list(by_key.values())


def parse_ics(content: bytes | str) -> dict[str, list[Event]]:
    events = {k: [] for k in URLS}
    for item in Calendar.from_ical(content).walk('VEVENT'):
        title = str(item.get('SUMMARY', ''))
        for category, name in NAMES.items():
            if not title.lower().startswith(name.lower()):
                continue
            if str(item.get('STATUS', '')).upper() == 'CANCELLED':
                raise ValueError('Cancelled BLS release requires HTML verification')
            text = title + ' ' + str(item.get('DESCRIPTION', ''))
            period_match = re.search(r'\bfor\s+([A-Za-z]+)\s+(\d{4})\b', text, re.I)
            if not period_match:
                raise ValueError(f'BLS {category} release lost reporting month: {title}')
            period = datetime.strptime(f'{period_match[1]} {period_match[2]}', '%B %Y').strftime('%Y-%m')
            start = item.decoded('DTSTART')
            if not isinstance(start, datetime):
                raise ValueError(f'BLS {category} release lost time')
            # The official feed may encode floating Eastern times. Its HTML
            # calendar explicitly states that all calendar times are Eastern.
            if start.tzinfo is None:
                start = start.replace(tzinfo=NY)
            events[category].append(_event(category, period, start, ICS_URL))
    for category, found in events.items():
        if not found:
            raise ValueError(f'No {category} releases in BLS ICS')
        events[category] = _unique_periods(found)
    return events


def parse_html(html: str, category: str) -> list[Event]:
    soup = BeautifulSoup(html, 'html.parser')
    events = []
    tables = soup.select('table.release-list')
    if soup.title and NAMES[category].lower() not in soup.title.get_text(' ', strip=True).lower():
        raise ValueError(f'Wrong BLS release page for {category}')
    if len(tables) > 1:
        raise ValueError('Ambiguous BLS release tables')
    table = tables[0] if tables else soup.find('table')
    if not table:
        raise ValueError('Missing BLS release table')
    headers = [c.get_text(' ', strip=True) for c in table.select('th')]
    if headers and headers != ['Reference Month', 'Release Date', 'Release Time']:
        raise ValueError('BLS release columns changed')
    for row in table.select('tr'):
        cells = row.find_all('td')
        if not cells:
            continue
        if len(cells) != 3:
            raise ValueError('Incomplete BLS release row')
        period, day, clock = [' '.join(c.get_text(' ', strip=True).split()) for c in cells]
        if not re.fullmatch(r'[A-Za-z]+ \d{4}', period):
            raise ValueError('BLS reporting period missing')
        period_key = datetime.strptime(period, '%B %Y').strftime('%Y-%m')
        day = day.replace('.', '')
        try:
            start = datetime.strptime(day + ' ' + clock, '%b %d, %Y %I:%M %p')
        except ValueError:
            start = datetime.strptime(day + ' ' + clock, '%B %d, %Y %I:%M %p')
        events.append(_event(category, period_key, start.replace(tzinfo=NY), URLS[category]))
    if not events:
        raise ValueError(f'No {category} rows in BLS reference-month table')
    return _unique_periods(events)


def review_note(verified_at: str) -> str:
    return (f' Offline official schedule last reviewed {verified_at}; runtime source access '
            'is unavailable, so this event has not been freshly reconfirmed.')


def _seed(category: str, today: date, horizon: date, errors: list[str]) -> SourceResult:
    data = json.loads(SEED.read_text())
    reviewed = datetime.fromisoformat(data['verified_at'].replace('Z', '+00:00'))
    # Use requested as-of date for deterministic builds; never refresh the stamp.
    if today > (reviewed + MAX_SEED_AGE).date():
        return SourceResult(category, source_urls=[ICS_URL, URLS[category]], notes=errors + ['Reviewed fallback expired after 90 days; manual official-source review required.'], status='unavailable')
    events = [_event(category, row['period'], datetime.fromisoformat(row['start']).astimezone(NY), URLS[category]) for row in data['releases'][category]]
    events = [e for e in events if today <= e.start.date() <= horizon]
    for event in events:
        event.description += review_note(data['verified_at'])
    if not events:
        return SourceResult(category, source_urls=[ICS_URL, URLS[category]], notes=errors + ['No reviewed fallback events in requested window.'], status='unavailable')
    return SourceResult(category, events, [ICS_URL, URLS[category]], errors + [
        f'Offline official schedule reviewed {data["verified_at"]}; NOT freshly network verified. Automatic access unavailable; review needed within 90 days.',
        f'Reviewed published coverage ends {max(e.start.date() for e in events)}; later dates are not inferred.'
    ], 'partial', verified_at=data['verified_at'])


def fetch(today: date, horizon: date) -> list[SourceResult]:
    try:
        parsed = parse_ics(get(ICS_URL).content)
        feed_error = 'No in-window BLS releases in the feed.'
    except Exception as exc:
        parsed = {}
        feed_error = f'BLS ICS unavailable ({type(exc).__name__}: {exc}).'
    results = []
    for category, url in URLS.items():
        events = [e for e in parsed.get(category, []) if today <= e.first_day <= horizon]
        if events:
            coverage = max(e.first_day for e in events)
            results.append(SourceResult(category, events, [ICS_URL], [
                f'Official BLS feed. Published coverage ends {coverage}. Later dates are not inferred.']))
            continue
        try:
            events = [e for e in parse_html(get(url).text, category) if today <= e.first_day <= horizon]
            if not events:
                raise ValueError('No in-window BLS releases in the reference-month table')
            coverage = max(e.first_day for e in events)
            results.append(SourceResult(category, events, [ICS_URL, url], [
                feed_error, 'Using freshly fetched official HTML schedule.',
                f'Published coverage ends {coverage}. Later dates are not inferred.']))
        except Exception as exc:
            errors = [feed_error, f'BLS HTML unavailable ({type(exc).__name__}: {exc}).']
            results.append(_seed(category, today, horizon, errors))
    return results
