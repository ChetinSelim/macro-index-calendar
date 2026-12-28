"""Archive dated provider notices independently of the rolling schedule."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from icalendar import Calendar, Event, Alarm
from pypdf import PdfReader
from src.sources.http import get
from src.sources.russell import URL as RUSSELL_URL

SP, NDX, MSCI, RUS = 'S&P 500', 'Nasdaq-100', 'MSCI Global Standard', 'Russell 3000'
SITES = {
    SP: 'https://www.prnewswire.com/news/s%26p-dow-jones-indices/?page=1&pagesize=25',
    NDX: 'https://ir.nasdaq.com/news-and-events/press-releases',
    MSCI: 'https://www.msci.com/eqb/gimi/stdindex/index_review.html',
    RUS: RUSSELL_URL,
}
MONTH = r'[A-Za-z]+ \d{1,2}, 20\d{2}'


def day(value):
    for fmt in ('%B %d, %Y', '%b %d, %Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value.strip().replace('Sept ', 'Sep '), fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError('Unrecognized date')


def clean(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def sp_rows(page, link):
    """Scope every change to its own index row in multi-index releases."""
    stamp = re.search(r'NEW YORK, ([A-Za-z]+)\.? (\d{1,2}, 20\d{2})', clean(page))
    groups = {}
    for tr in page.select('tr'):
        cells = [clean(td) for td in tr.select('td')]
        if len(cells) < 5 or cells[1] != SP or cells[2] not in ('Addition', 'Deletion'):
            continue
        key = day(cells[0].replace('.', ''))
        row = groups.setdefault(key, dict(index=SP, date=key, links=[link],
            announced=day(' '.join(stamp.groups())) if stamp else None,
            added=[], removed=[], note='S&P DJI notice. See the release for the reason and timing.'))
        row['added' if cells[2] == 'Addition' else 'removed'].append(f'{cells[3]} ({cells[4]})')
    return list(groups.values())


def nasdaq_rows(page, link):
    body = re.sub(r'Nasdaq\s*-\s*100', 'Nasdaq-100', clean(page))
    dates = set(re.findall(r'(?:prior to|before) (?:the )?market open on (?:\w+, )?(' + MONTH + ')', body, re.I))
    if len(dates) != 1 or 'Nasdaq-100 Index' not in body:
        return []
    stamp = re.search(r'NEW YORK, ([A-Za-z]+)\.? (\d{1,2}, 20\d{2})', body)
    row = dict(index=NDX, date=day(dates.pop()), links=[link],
               announced=day(' '.join(stamp.groups())) if stamp else None,
               note='Before market open. See Nasdaq’s release for details.')
    for key, phrase in [('added', 'added to'), ('removed', 'removed from')]:
        block = next((clean(p).split('index:', 1)[1] for p in page.select('p')
                      if f'will be {phrase} the index:' in clean(p)), '')
        names = re.findall(r'([^()]+?)\s*\(Nasdaq:\s*([A-Z.]+)\)', block)
        row[key] = [f"{re.sub('^and ', '', name.strip(', '))} ({ticker})" for name, ticker in names]
    if not row['added'] and not row['removed']:
        pair = re.search(r'([^()]+)\(Nasdaq:\s*([A-Z.]+)\) will replace ([^()]+)\(Nasdaq:\s*([A-Z.]+)\) in the Nasdaq-100 Index', body)
        if pair:
            a, t, b, u = pair.groups()
            row['added'] = [f"{a.split('announced that ')[-1].strip()} ({t})"]
            row['removed'] = [f"{b.strip()} ({u})"]
    if not row['added'] and not row['removed']:
        entrant = re.search(r'announced that (.{1,100}?)\s*\(Nasdaq:\s*([A-Z.]+)\),? will become a component of the Nasdaq-100 Index', body)
        exit_ = re.search(r'will replace (.{1,100}?)\s*\(Nasdaq:\s*([A-Z.]+)\) in the Nasdaq-100 Index', body)
        if entrant and exit_:
            row['added'] = [f'{entrant[1]} ({entrant[2]})']
            row['removed'] = [f'{exit_[1]} ({exit_[2]})']
    return [row] if row['added'] and row['removed'] else []


def msci_row(pdf, link):
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    stamps = {day(v) for v in re.findall(r'Geneva, (' + MONTH + ')', text)}
    closes = {day(v) for v in re.findall(r'close of (?:business on )?(' + MONTH + ')', text)}
    if len(stamps) != 1 or len(closes) != 1 or 'MSCI GLOBAL STANDARD INDEXES' not in text:
        raise ValueError('Unrecognized or ambiguous review')
    announced, effective = stamps.pop(), closes.pop()
    expected = date.fromisoformat(effective).strftime('MSCI_%b%y_STPublicList.pdf')
    if announced > effective or not urlsplit(link).path.endswith('/' + expected):
        raise ValueError('Review dates do not match the requested cycle')
    return dict(index=MSCI, announced=announced, date=effective, links=[link],
                added=[], removed=[], note='At local close. Open the report for changes by country.')


def russell_rows(page):
    text = clean(page)
    match = re.search(r'(June|December) (20\d\d) Final index additions and deletions', text, re.I)
    if not match:
        return []
    month, year = match.groups()
    close = re.search(r'take effect after US market close on (' + month + r' \d{1,2})\b', text, re.I)
    if not close:
        return []
    links = {}
    for a in page.select('a[href]'):
        m = re.fullmatch(r'/content/dam/ftse-russell/[\w/-]+/ru3000-(additions|deletions)-(\d{8})\.pdf', a['href'])
        if m and 'final index' in clean(a).lower():
            links[m[1]] = (m[2], urljoin(RUSSELL_URL, a['href']))
    if len(links) != 2 or links['additions'][0] != links['deletions'][0]:
        return []
    stamp = datetime.strptime(links['additions'][0], '%Y%m%d').date()
    effective = day(f'{close[1]}, {year}')
    if stamp.isoformat()[:7] != effective[:7]:
        return []
    return [dict(index=RUS, announced=stamp.isoformat(), date=effective, added=[], removed=[],
                 links=[links[k][1] for k in ('additions', 'deletions')],
                 note='After US close. Open the two final lists for names and tickers.')]


def _error_label(exc):
    return str(getattr(getattr(exc, 'response', None), 'status_code', None)
               or type(exc).__name__)


def _report_links(index, page, today):
    url = SITES[index]
    links = []
    for a in page.select('a[href]'):
        try:
            parts = urlsplit(urljoin(url, a['href']))
        except ValueError:
            continue  # Malformed unrelated anchor in the provider directory.
        link = parts._replace(fragment='').geturl()
        if parts.scheme != 'https' or parts.netloc != urlsplit(url).netloc:
            continue
        if ((index == MSCI and re.fullmatch(r'/eqb/gimi/stdindex/MSCI_\w{3}\d\d_STPublicList.pdf', parts.path))
            or (index == SP and '/news-releases/' in parts.path and 'sp-500' in parts.path)
            or (index == NDX and '/news-releases/news-release-details/' in parts.path and 'nasdaq-100' in parts.path)):
            if link not in links:
                links.append(link)
    fallback = index == MSCI and not links
    if fallback:
        # A missing directory is not evidence of a change. Only accept dates
        # from a retrieved, recognizable provider report for a past cycle.
        for year in (today.year, today.year - 1):
            for month in (11, 8, 5, 2):
                cycle = date(year, month, 1)
                if cycle <= today:
                    links.append(urljoin(url, f'MSCI_{cycle:%b%y}_STPublicList.pdf'))
    return links[:4], fallback


def discover(index, known, today):
    rows = []
    failures = []
    try:
        page = BeautifulSoup(get(SITES[index]).text, 'html.parser')
        if index == RUS:
            rows = russell_rows(page)
            return rows, 'Final lists found' if rows else 'No matching final lists found'
    except Exception as exc:
        # A transient directory outage need not hide independently available
        # public reports. Respect explicit access denials and rate limits.
        label = _error_label(exc)
        if index != MSCI or label not in ('500', '502', '503', '504'):
            return rows, f'Check incomplete · {label}'
        failures.append(f'directory {label}')
        page = BeautifulSoup('', 'html.parser')

    links, fallback = _report_links(index, page, today)
    if not links:
        return rows, 'No matching links found'
    checked = 0
    for link in links:
        if link in known:
            continue
        checked += 1
        try:
            response = get(link)
            if index == MSCI:
                batch = [msci_row(response.content, link)]
            else:
                article = BeautifulSoup(response.text, 'html.parser')
                batch = (sp_rows if index == SP else nasdaq_rows)(article, link)
            if not batch:
                failures.append('unparsed')
            for row in batch:
                if row['announced'] and row['announced'] > min(today.isoformat(), row['date']):
                    failures.append('invalid announcement date')
                    continue
                rows.append(row)
        except Exception as exc:
            label = _error_label(exc)
            failures.append(label)
            if label in ('401', '403', '429'):
                break
    if failures:
        return rows, f"Check incomplete · {checked} new links checked · {', '.join(failures)}"
    if fallback and not checked:
        return rows, 'Directory unavailable · recent cycles already archived'
    return rows, f'{checked} new links checked' if checked else 'No new reports found · archive retained'


def archive(previous, now):
    seeds = json.loads(Path('data/membership.json').read_text())
    existing = (previous or {}).get('membership', {}).get('reviews', [])
    known = {url for row in existing + seeds for url in row['links']}
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = dict(zip(SITES, pool.map(lambda i: discover(i, known, now.date()), SITES)))
    reviews = {}
    for row in existing + [r for rows, _ in checks.values() for r in rows] + seeds:
        if row['index'] not in SITES or not all(u.startswith('https://') for u in row['links']):
            raise ValueError('Invalid review')
        # Annual Nasdaq announcements often appear on both IR and Nasdaq.com.
        key = (row['index'], row['date'], row['links'][0])
        if row['index'] == NDX:
            symbols = tuple(sorted(n.rsplit('(', 1)[-1] for n in row['added'] + row['removed']))
            key = (NDX, row['date'], symbols)
        if row['announced'] and row['announced'] > row['date']:
            continue
        reviews[key] = row
    return dict(checked=now.isoformat(), checks={i: msg for i, (_, msg) in checks.items()},
                reviews=sorted(reviews.values(), key=lambda r: r['date'], reverse=True))


def details(row):
    lines = [row['note']]
    for field, title in [('added', 'Added'), ('removed', 'Removed')]:
        if row[field]:
            lines.append(title + ' — ' + ', '.join(row[field]))
    return '\n'.join(lines + row['links'])


def enrich(results, data, base):
    labels = {'sp500': SP, 'msci': MSCI, 'russell': RUS}
    for result in results:
        if result.category not in labels:
            continue
        for event in result.events:
            event.description += '\nIndex membership history: ' + base.rstrip('/') + '/membership.html'
            for row in data['reviews']:
                if row['index'] == labels[result.category] and event.start.isoformat()[:10] == row['date']:
                    event.description += '\n' + row['index'] + ' — ' + details(row)


def calendar(data):
    cal = Calendar()
    cal.add('version', '2.0')
    cal.add('prodid', '-//Macro Calendar//Index membership//EN')
    cal.add('x-wr-calname', 'Index membership changes')
    for row in data['reviews']:
        event = Event()
        start = date.fromisoformat(row['date'])
        stamp = datetime.fromisoformat(row['announced'] or row['date']).replace(tzinfo=timezone.utc)
        uid = sha256((row['index'] + row['date'] + row['links'][0]).encode()).hexdigest()
        event.add('uid', uid + '@membership.macro-index-calendar')
        event.add('dtstamp', stamp)
        event.add('last-modified', stamp)
        event.add('categories', [row['index']])
        event.add('dtstart', start)
        event.add('dtend', start + timedelta(days=1))
        event.add('summary', row['index'] + ' — membership changes')
        event.add('description', 'Announced ' + (row['announced'] or 'date unavailable') + '\n' + details(row))
        event.add('url', row['links'][0])
        event.add('transp', 'TRANSPARENT')
        alarm = Alarm()
        alarm.add('action', 'DISPLAY')
        alarm.add('trigger', -timedelta(days=1))
        alarm.add('description', row['index'] + ' membership changes')
        event.add_component(alarm)
        cal.add_component(event)
    return cal.to_ical()


def render(data):
    esc = escape
    day_checked = data['checked'][:10]
    buttons = ''.join(f'<option>{esc(i)}</option>' for i in SITES)
    checks = ''.join(f'<li><a href="{esc(url)}">{esc(i)}</a> · {esc(data["checks"][i])}</li>'
                     for i, url in SITES.items())
    cards = []
    for row in data['reviews']:
        names = ['Additions PDF', 'Deletions PDF'] if row['index'] == RUS else ['Full report' if row['index'] == MSCI else 'Source notice']
        links = ' · '.join(f'<a href="{esc(url)}">{name} ↗</a>' for name, url in zip(names, row['links']))
        columns = ''
        for field, title in [('added', '+ Added'), ('removed', '− Removed')]:
            items = ''.join(f'<li>{esc(name)}</li>' for name in row[field])
            if items:
                columns += f'<div><h3 class="{field}">{title}</h3><ul>{items}</ul></div>'
        when = 'Date passed' if row['date'] < day_checked else 'Scheduled'
        cards.append(f'''<article data-index="{esc(row['index'])}">
        <small>{when} · {esc(row['date'])} &nbsp; / &nbsp; Announced {esc(row['announced'] or '—')}</small>
        <h2>{esc(row['index'])}</h2><p>{esc(row['note'])}</p>
        <div class="moves">{columns}</div>{links}</article>''')
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Index membership changes | Macro Calendar</title>
<style>
body{{margin:auto;padding:28px 5%;max-width:880px;background:#f3f6fa;color:#162940;font:16px/1.55 system-ui}}
a{{color:#095a89;font-weight:600}}h1,h2,h3,p{{margin:8px 0}}h1{{line-height:1.12;font-size:clamp(2rem,5vw,3.2rem)}}
article,details{{padding:22px;background:white;border:1px solid #d9e1eb;border-radius:14px;margin:16px 0}}
small,summary{{color:#465974}}summary{{cursor:pointer}}.moves,nav{{display:flex;gap:10px;flex-wrap:wrap}}
.moves div{{flex:1 1 260px}}ul{{padding-left:20px;margin-top:0}}.added{{color:#006654}}.removed{{color:#9c3444}}
input,select{{padding:10px;font:inherit;border:1px solid #94a4bc;border-radius:7px;max-width:100%;box-sizing:border-box}}
</style><main><a href="./">← Macro Calendar</a><h1>Index membership changes</h1>
<p>Selected provider notices, newest effective dates first. A past date alone does not verify implementation.
Quarterly weight adjustments may involve no changes to membership.</p>
<p><a href="membership.ics">Subscribe to membership dates</a> · <a href="membership.json">Download JSON</a></p>
<details><summary>Source checks · {esc(day_checked)} UTC</summary><ul>{checks}</ul>
Limited to recent accessible releases with readable dates. Earlier notices remain available during outages.
MSCI and Russell lists are linked in full. Search covers only names shown here.</details>
<nav><select aria-label="Index"><option value="">All indices</option>{buttons}</select>
<input type="search" aria-label="Search displayed changes" placeholder="Company, ticker or date"></nav>
<p id="total" aria-live="polite"></p>{''.join(cards)}</main>
<script>
const select=document.querySelector('select'), search=document.querySelector('input');
function filter(){{
 let count=0;
 for(const card of document.querySelectorAll('article')){{
 card.hidden=!!(select.value && card.dataset.index!==select.value) ||
 !card.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
 if(!card.hidden) count++;
 }}
 document.getElementById('total').textContent=count===1?'1 notice':count+' notices';
}}
select.onchange=search.oninput=filter;filter();
</script></html>'''
