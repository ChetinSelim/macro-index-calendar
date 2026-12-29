# Combined review · 29 December 2026

Local branch `candidate/combined-review` starts at fetched main `9dea036`.
It applies the schedule work from `99e4195` and membership history from
`a31a726`. Both original branches remain intact. No workflow or subscription
address changed. No deployment was performed.

## What subscribers would see

Compared with the public snapshot generated at 15:15:12 UTC on 29 December:

| Feed | Before | Candidate | Unchanged | Revised | Added | Removed |
|---|---:|---:|---:|---:|---:|---:|
| Main calendar | 120 | 120 | 119 | 1 | 0 | 0 |
| Membership | 14 | 25 | 8 | 6 | 11 | 0 |

Unchanged counts refer to schedule facts, UID and sequence. Health labels,
source verification stamps and citation updates can change independently.

The [Fed correction](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm)
replaces a false 27 October 2027 policy alert with a provisional all-day
strategy meeting covering 26–27 October. Meeting seven keeps its UID and
advances from sequence 0 to 1. The 17 November decision and 30 December 2026
minutes release keep their dates, times and sequences. See the
[2027 schedule audit](2027-schedule-audit.md) for daylight saving, holidays
and sources.

All 14 previously published membership notices keep their dates and UIDs.
The six revisions each advance from 0 to 1. Their prior contents are available
under **Previous versions**.

| Index and effective date | Revision |
|---|---|
| MSCI Global Standard · 27 February and 29 May 2026 | Added selected US names from the respective reports to two previously link-only notices. |
| S&P 500 · 4 November and 2 December 2026 | Added missing announcement dates of 30 October and 23 November respectively. |
| S&P 500 · 4 January 2027 | Corrected Axiom’s name and linked the 28 December correction. |
| S&P 500 · 5 January 2027 | Flagged Aptiv’s date as disputed. The [correction](https://press.spglobal.com/2026-12-28-C-O-R-R-E-C-T-I-O-N-S-P-Dow-Jones-Indices) gives 4 January in prose and 5 January in the table. The retained 5 January marker is tentative and excluded from main schedule enrichment. |

The 11 new historical notices start at sequence zero. They cover three S&P
500 reviews, three Nasdaq-100 notices, four MSCI reviews and one Russell 3000
cycle. The archive now has 9 S&P, 5 Nasdaq, 8 MSCI and 3 Russell records.
Examples from long reports are selective. Follow the provider links for the
full lists.

## Russell evidence

The [LSEG recap published on 11 December](https://www.lseg.com/en/about-us/new-at-lseg/apple-reclaims-top-spot-in-the-russell-100-following-the-semi-annual-russell-reconstitution)
reports completion at the US close that day. This confirms the cycle only.
The [additions](https://www.lseg.com/content/dam/ftse-russell/en_us/documents/other/ru3000-additions-20261211.pdf)
and [deletions](https://www.lseg.com/content/dam/ftse-russell/en_us/documents/other/ru3000-deletions-20261211.pdf)
supply the previously recorded six examples. A change in weight or rank alone
does not imply entry or exit. No names were added from the recap. This evidence
changes only the December status in membership JSON and HTML. The membership
ICS is identical to the archive candidate.

The recap identifies June 2027 as the next cycle. The
[official hub](https://www.lseg.com/en/ftse-russell/russell-reconstitution)
still displayed December 2026 at review. Exact 2027 releases remain calculated
from Appendix E, pending a dated cycle notice. See [index sources](index-sources.md).

## Verification

- Ran the full suite in the default environment and with
  `TZ=America/New_York`. Both runs passed 252 tests with 16 pandas warnings.
- Compared both public ICS downloads and public state against the local build.
  With the same captured provider responses and generation time, the combined
  primary ICS matched the schedule candidate byte for byte. The membership ICS
  matched the archive candidate byte for byte. Only the December Russell record
  gained implementation evidence relative to the archive candidate.
- Simulated two full outages and two restored builds. Both calendars were
  byte-identical on consecutive outages and consecutive restored builds. All
  120 main events retained verification times during the outage. No additional
  sequence changes occurred. The 25-entry membership feed stayed identical
  throughout.
- Checked 14 report files against the reviewed manifest, including 18 Russell
  company and ticker pairs across six final lists. The provider documents and
  local response captures are outside the repository.
- Nasdaq investor relations and S&P’s PR Newswire directory returned 403 during
  the proxy CONNECT step. Their discovery checks remain incomplete. This
  cannot establish whether either provider rejected the request or whether
  more releases exist. BLS HTML was reachable in this environment, while
  production may still need its dated fallback.

### Reproduce a local comparison

Run from the checkout root with the locked dependencies installed. Set
`previous` to the public state JSON saved before the build. The checker
expects that exact input and a single subsequent output.

```sh
python -m pytest -q
workdir=$(mktemp -d)
python -m src.main --previous "$previous" --output "$workdir/build"
python -m scripts.check_schedule "$previous" "$workdir/build"
```

The diff lists revisions and additions separately for each feed. A changed
horizon or newer official notice can change totals. Run
`python -m scripts.verify_membership_evidence "$report_directory"` with the
reviewed PDFs to validate the archived examples. Any future publication
requires separate approval and a fresh comparison with the then-current state.
