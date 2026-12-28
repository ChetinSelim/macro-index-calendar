"""Separately scheduled minutes from the Fed's monthly public calendar."""
from datetime import date, datetime
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from dateutil.relativedelta import relativedelta

from src.models import Event

EASTERN = ZoneInfo('America/New_York')
MEETING = re.compile(
    r'FOMC Minutes Meeting of ([A-Za-z]+) (\d{1,2})\s*[-–—]\s*'
    r'(?:([A-Za-z]+) )?(\d{1,2})(?:, (\d{4}))?'
)


def month_url(month):
    return f'https://www.federalreserve.gov/newsevents/{month:%Y-%B}.htm'.lower()


def parse_month(html: str, month: date, decisions: dict[date, Event]) -> list[Event]:
    """Only use a release day and clock time from the same dated Fed listing."""
    soup = BeautifulSoup(html, 'html.parser')
    heading = soup.select_one('.row-title h4')
    if not heading or heading.get_text(' ', strip=True) != month.strftime('%B %Y'):
        raise ValueError('Fed calendar month missing or mismatched')
    releases = {}
    for label in soup.find_all('p', string=re.compile(r'^\s*FOMC Minutes\b', re.I)):
        row = label.find_parent('div', class_='row')
        if not row:
            raise ValueError('Minutes listing missing its calendar row')
        fields = [row.find('div', class_=name, recursive=False)
                  for name in ('col-xs-2', 'col-xs-7', 'col-xs-3')]
        if not all(fields):
            raise ValueError('Minutes calendar fields missing')
        clock, description, day = (' '.join(f.stripped_strings) for f in fields)
        meeting = MEETING.fullmatch(' '.join(description.split()))
        if (not meeting or not re.fullmatch(r'\d{1,2}', day)
                or not re.fullmatch(r'\d{1,2}:\d{2} [ap]\.m\.', clock)
                or re.search(r'tentative|approximate|postponed|cancell?ed', row.get_text(' '), re.I)):
            raise ValueError('Incomplete or qualified minutes listing')
        wall_time = datetime.strptime(clock.replace('.', ''), '%I:%M %p').time()
        release = month.replace(day=int(day))
        first_month, first_day, last_month, last_day, year = meeting.groups()
        end_month = datetime.strptime(last_month or first_month, '%B').month
        end_year = int(year) if year else release.year - int(end_month > release.month)
        end = date(end_year, end_month, int(last_day))
        start_month = datetime.strptime(first_month, '%B').month
        start = date(end_year - int(start_month > end_month), start_month, int(first_day))
        if (end not in decisions or (end - start).days != 1
                or not 0 < (release - end).days <= 60):
            raise ValueError('Minutes listing cannot be matched to a recent two-day FOMC meeting')
        decision = decisions[end]
        event = Event(
            decision.key + ':minutes', 'fomc', 'FOMC minutes release',
            datetime.combine(release, wall_time, EASTERN), month_url(month),
            f'Official scheduled release of minutes for the {start} to {end} FOMC meeting. '
            'Time from the Federal Reserve calendar in America/New_York. '
            'This listing does not confirm the next policy decision.',
            'confirmed', 'minutes',
        )
        if event.key in releases and releases[event.key] != event:
            raise ValueError('Conflicting minutes listings for the same meeting')
        releases[event.key] = event
    if not releases and re.search(r'\bFOMC Minutes\b', soup.get_text(' ', strip=True), re.I):
        raise ValueError('Unrecognized minutes listing')
    return list(releases.values())


def append_releases(result, meetings, today, horizon, get):
    """Limit discovery to this and next month. Never project a publication lag."""
    decisions = {e.start.date(): e for e in meetings}
    current = today.replace(day=1)
    found = {}
    failed = False
    for month in (current, current + relativedelta(months=1)):
        if month > horizon:
            break
        url = month_url(month)
        result.source_urls.append(url)
        try:
            entries = parse_month(get(url).text, month, decisions)
        except Exception as error:
            code = getattr(getattr(error, 'response', None), 'status_code', None)
            if month > current and code == 404:
                result.notes.append(f'{month:%B %Y} calendar not yet available.')
                continue
            failed = True
            result.notes.append(f'Minutes check incomplete for {month:%B %Y}: {type(error).__name__} {error}')
            if code in (401, 403, 429):
                break
            continue
        for event in entries:
            if event.key in found and found[event.key] != event:
                failed = True
                found[event.key] = None
                result.notes.append('Conflicting release months. Prior minutes schedule retained if available.')
            else:
                found[event.key] = event
    releases = [event for event in found.values() if event and today <= event.start.date() <= horizon]
    result.events.extend(releases)
    result.notes.append(f'Upcoming minutes releases found on the monthly '
                        f'Fed calendar: {len(releases)}. Only the current and next months are checked. No dates are inferred.')
    return failed
