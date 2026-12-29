"""Verify locally obtained official reports against the reviewed archive.

Run from the checkout root with python -m scripts.verify_membership_evidence DIR.
This utility never fetches or republishes provider files.
"""
import argparse
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from pypdf import PdfReader
from src.membership import MSCI, RUS, msci_row


def match_reports(rows, evidence):
    """Require exact coverage, direction, source and effective date."""
    date.fromisoformat(evidence['reviewed_on'])
    reports = {item['source']: item for item in evidence['reports']}
    if len(reports) != len(evidence['reports']):
        raise ValueError('Duplicate report URL')
    seen = set()
    for row in rows:
        if row['index'] not in (MSCI, RUS):
            continue
        urls = [u for u in row['links'] if u.endswith('.pdf')]
        if len(urls) != (1 if row['index'] == MSCI else 2):
            raise ValueError('Expected a review PDF or a paired set of Russell lists')
        for position, link in enumerate(urls):
            item = reports.get(link)
            scope = 'MSCI USA INDEX' if row['index'] == MSCI else ('additions', 'deletions')[position]
            if (item is None or link in seen or item['index'] != row['index']
                    or item['effective'] != row['date'] or item['scope'] != scope
                    or not re.fullmatch('[0-9a-f]{64}', item['sha256'])
                    or not isinstance(item['page'], int) or item['page'] < 1):
                raise ValueError(f'Inconsistent review evidence for {link}')
            seen.add(link)
            yield row, item
    if seen != set(reports):
        raise ValueError('Unreferenced review evidence')


def verify_russell_examples(examples, text):
    """The reviewed PDF rows put each ticker immediately after its name."""
    tokens = ' '.join(re.findall(r'[A-Z0-9]+', text.upper()))
    for example in examples:
        match = re.fullmatch(r'(.+) \(([A-Z0-9.]+)\)', example)
        if not match:
            raise ValueError(f'Missing Russell symbol: {example}')
        company, symbol = (' '.join(re.findall(r'[A-Z0-9]+', part.upper()))
                           for part in match.groups())
        # Selected labels omit some legal suffixes used in the source.
        pair = rf'\b{re.escape(company)} (?:INC |NV |PBC |HOLDING )?{re.escape(symbol)}\b'
        if not company or not symbol or not re.search(pair, tokens):
            raise ValueError(f'Name and symbol pair missing from cited Russell page: {example}')


def verify_pdf(row, item, payload):
    if sha256(payload).hexdigest() != item['sha256']:
        raise ValueError('PDF differs from the reviewed copy. Inspect revisions before accepting it.')
    pdf = PdfReader(BytesIO(payload))
    text = pdf.pages[item['page'] - 1].extract_text()
    if row['index'] == MSCI:
        parsed = msci_row(payload, item['source'])
        if (parsed['announced'], parsed['date']) != (row['announced'], row['date']):
            raise ValueError('MSCI notice and archive dates differ')
        if item['scope'] not in text:
            raise ValueError('Missing USA section on the cited page')
    else:
        if 'Russell 3000' not in text or item['scope'] not in text.lower():
            raise ValueError('Incorrect Russell list or direction')
        side = 'added' if item['scope'] == 'additions' else 'removed'
        verify_russell_examples(row[side], text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    rows = json.loads(Path('data/membership.json').read_text())
    evidence = json.loads(Path('data/membership-evidence.json').read_text())
    pairs = list(match_reports(rows, evidence))
    for row, item in pairs:
        path = args.directory / Path(urlsplit(item['source']).path).name
        try:
            verify_pdf(row, item, path.read_bytes())
        except (OSError, ValueError, IndexError) as error:
            raise SystemExit(f'{path.name}: {error}') from error
    print(f'Verified {len(pairs)} report files against the {evidence["reviewed_on"]} evidence manifest.')


if __name__ == '__main__':
    main()
