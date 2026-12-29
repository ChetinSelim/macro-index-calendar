"""No provider network or licensed documents required."""
import json
from pathlib import Path

import pytest

from scripts.verify_membership_evidence import match_reports, verify_pdf
from src.membership import RUS, MSCI


def inputs():
    return [json.loads(Path(f'data/{stem}.json').read_text())
            for stem in ('membership', 'membership-evidence')]


def test_evidence_matches_archive_and_may_2025_has_no_us_additions():
    rows, evidence = inputs()
    pairs = list(match_reports(rows, evidence))
    assert len([item for row, item in pairs if row['index'] == RUS]) >= 6
    assert len([item for row, item in pairs if row['index'] == MSCI]) >= 8
    may, = [r for r in rows if r['date'] == '2025-05-30' and r['index'] == MSCI]
    assert may['announced'] == '2025-05-13'
    assert not may['added'] and may['removed']


@pytest.mark.parametrize('field,value', [
    ('page', 0), ('effective', '2024-12-01'), ('scope', 'wrong'),
    ('source', 'https://example.org/unrelated.pdf'), ('sha256', 'no digest'),
])
def test_mismatched_evidence_is_rejected(field, value):
    rows, evidence = inputs()
    evidence['reports'][0][field] = value
    with pytest.raises(ValueError):
        list(match_reports(rows, evidence))


def test_wrong_file_fails_before_parsing():
    row, item = next(match_reports(*inputs()))
    with pytest.raises(ValueError, match='differs'):
        verify_pdf(row, item, b'error page in place of a report')


def test_russell_additions_and_deletions_must_not_be_swapped():
    rows, evidence = inputs()
    row = next(r for r in rows if r['index'] == RUS)
    row['links'][:2] = reversed(row['links'][:2])
    with pytest.raises(ValueError):
        list(match_reports(rows, evidence))


def test_russell_examples_require_each_symbol_to_follow_the_right_name():
    from scripts.verify_membership_evidence import verify_russell_examples
    text = 'FIRST INDUSTRIES NV\nONE\nIndustrials\nSECOND LTD\nTWO\nTechnology'
    verify_russell_examples(['First Industries (ONE)', 'Second Ltd (TWO)'], text)
    for bad in ('First Industries (TWO)', 'Unrelated (ONE)', 'First Industries (ON)', 'Second Ltd'):
        with pytest.raises(ValueError):
            verify_russell_examples([bad], text)
