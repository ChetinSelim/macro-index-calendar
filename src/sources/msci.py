"""MSCI's published structured schedule, with distinct review phases."""
import csv
import io
import re
from datetime import date, datetime, timedelta

from dateutil.relativedelta import relativedelta

from src.models import Event, SourceResult
from src.sources.http import get

URL = 'https://www.msci.com/eqb/pressreleases/archive/ir_dates.csv'
PAGE = 'https://www.msci.com/eqb/fm/index_review.html'


def parse_csv(text: str) -> list[Event]:
    events = []
    fields = [row[0].strip() for row in csv.reader(io.StringIO(text.lstrip('\ufeff')), strict=True)
              if row and row[0].strip()]
    if fields.count('#BOD') != 1 or fields.count('#EOD') != 1:
        raise ValueError('Missing or repeated MSCI schedule boundaries')
    table = fields[fields.index('#BOD') + 1:fields.index('#EOD')]
    if not table or table[0] != 'Quarter|Event|Announcement Date|Effective Date':
        raise ValueError('Unexpected MSCI schedule columns')
    previous = None
    for field in table[1:]:
        cells = [part.strip() for part in field.split('|')]
        if len(cells) != 4 or cells[1].strip('"') != 'Index Review':
            raise ValueError('Unrecognized MSCI schedule entry')
        period = datetime.strptime(cells[0], '%b, %Y')
        if period.month not in (2, 5, 8, 11) or (previous and period != previous + relativedelta(months=3)):
            raise ValueError('Missing or out-of-order MSCI review cycle')
        previous = period
        announcement = datetime.strptime(cells[2].strip(), '%m-%d-%Y').date()
        effective = datetime.strptime(cells[3].strip(), '%m-%d-%Y').date()
        if (announcement.replace(day=1) != period.date() or not announcement < effective
                or (effective - announcement).days > 60):
            raise ValueError('Implausible MSCI review dates')
        key = f'msci:{period:%Y-%m}'
        name = f'MSCI {period:%B %Y} Index Review'
        events.extend([
            Event(f'{key}:announcement', 'msci', f'{name} — announcement', announcement,
                  URL, 'Official announcement date from MSCI\'s next-eight-review CSV. '
                  'Date only; exact publication time is not supplied. MSCI may change the schedule.',
                  'confirmed', 'announcement'),
            Event(f'{key}:effective', 'msci', f'{name} — effective', effective, URL,
                  'Official effective date. Review implementation occurs at the relevant market '
                  'close before this effective date; this is a separate phase from announcement. '
                  'No single global close time is assumed.', 'confirmed', 'effective'),
        ])
        implementation = effective - timedelta(days=1)
        while implementation.weekday() >= 5:
            implementation -= timedelta(days=1)
        events.append(Event(f'{key}:implementation', 'msci',
                            f'{name} — implementation window (calculated)', implementation, URL,
                            'Calculated prior-weekday implementation window from the published effective date. '
                            'This is an indicative close window, not an official published implementation date '
                            'or a common timestamp across global markets. Local holidays and index-specific '
                            'notices can alter market treatment; consult the review announcement. '
                            f'Official effective date: {effective}.', 'calculated', 'implementation'))
    if len(events) < 6 or len({e.key for e in events}) != len(events):
        raise ValueError('MSCI CSV empty, duplicated or changed')
    return events


def fetch(today: date, horizon: date) -> list[SourceResult]:
    try:
        text = get(URL).text
        events = parse_csv(text)
        if len(events) != 8 * 3:
            raise ValueError('Expected eight complete MSCI review cycles')
        if min(e.start for e in events if e.phase == 'effective') < today:
            raise ValueError('First review has already taken effect. Awaiting a refreshed schedule.')
        stamps = set(re.findall(r'London - ([A-Za-z]+ \d{1,2}, 20\d{2}) - MSCI announced', text))
        if len(stamps) != 1:
            raise ValueError('MSCI schedule issue date missing or ambiguous')
        issued = datetime.strptime(stamps.pop(), '%B %d, %Y').date()
        if issued > today or issued >= events[0].start:
            raise ValueError('MSCI schedule issue date inconsistent with its first review')
        notes = [f'MSCI schedule issued {issued}. Announcement and effective dates are official. '
                 'Implementation windows are calculated and require local-market confirmation.']
        return [SourceResult('msci', [e for e in events if today <= e.start <= horizon], [URL, PAGE],
                             notes, source_issue_date=issued.isoformat())]
    except Exception as exc:
        return [SourceResult('msci', source_urls=[URL, PAGE], status='unavailable',
                             notes=[f'Official MSCI structured schedule unavailable: {type(exc).__name__}: {exc}. No dates invented.'])]
