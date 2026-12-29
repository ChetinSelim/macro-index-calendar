# Index and expiry sources

Adapters return semantic review keys, source URLs, certainty and distinct phases. Dates are all-day unless the source supplies an exact aware publication timestamp. “After close” is described rather than assigning an invented common clock time.

## MSCI

[Official review CSV](https://www.msci.com/eqb/pressreleases/archive/ir_dates.csv), linked by the [official review page](https://www.msci.com/eqb/fm/index_review.html), is the primary structured source. Its August 12, 2026 edition lists eight upcoming reviews through August 2028. The unusual CSV wraps pipe-delimited records in the first CSV cell and uses US month-day-year numeric dates. Announcement and effective dates are confirmed; the publisher reserves the right to change them.

A separate calculated implementation-window marker uses the previous weekday before the effective date. This is explicitly indicative: a global index has multiple local market closes and local holiday treatments. The effective date is not the announcement date, and the implementation window is not an official exact implementation date. For the November 2026 review, MSCI’s [October 15 official notice](https://app2.msci.com/webapp/index_ann/DocGet?amp=&format=html&lang=en&pub_key=aq0wbkjxPgo%3D) confirms implementation at the November 30 close, consistent with the CSV’s December 1 effective date. Future windows must be checked against the eventual review announcement.

A missing, blocked or unrecognisable CSV returns unavailable and no invented replacement dates. Core persistence retains the last good events.

## S&P 500

[US index methodology](https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-us-indices.pdf), July 2026, distinguishes discretionary, as-needed composition changes from recurring maintenance. [Equity Indices Policies & Practices](https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-equity-indices-policies-practices.pdf), August 2026, pages 15–16, gives quarterly share/IWF maintenance rules.

The adapter calculates quarterly maintenance after-close markers for the third Friday in March, June, September and December, with the preceding XNYS session when closed, plus the next trading-session effective marker. These are labelled calculated and require notice confirmation, especially around holidays. It does not manufacture a fixed membership announcement schedule or apply equal-weight index rules to the headline S&P 500.

[Official RSS discovery](https://www.spglobal.com/spdji/en/rss/) links an [index-announcement RSS feed](https://www.spglobal.com/spdji/en/rss/rss-details/?rssFeedName=index-news-announcements). The adapter tries that feed, accepts only membership stories naming S&P 500 in their title, and requires one unambiguous explicit effective date. Stable identities derive from the notice GUID/URL, not its scheduled effective date. Multiple-date notices and other titles require manual review. A supplied RSS publication time remains timezone-aware.

On the recorded live run the methodology and RSS returned HTTP 403 to ordinary requests. The official PDFs were inspectable through web browsing, so maintenance uses a reviewed rule dated November 2, 2026 and reports degraded fallback. No block bypass was attempted. Ad hoc membership announcements are currently unverified. Future calculations repeat the reviewed rule until a subsequent refresh or code review changes it; they are not new provider confirmations.

## Russell US

[Official reconstitution hub](https://www.lseg.com/en/ftse-russell/russell-reconstitution) supplies the current cycle calendar and a structured JSON-LD FAQ. [Ground Rules](https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/russell-us-indexes-construction-and-methodology.pdf), v7.4 November 2026, Appendix E (p. 38), supplies the same calculation rules previously in Appendix F. The [December recap](https://www.lseg.com/en/about-us/new-at-lseg/apple-reclaims-top-spot-in-the-russell-100-following-the-semi-annual-russell-reconstitution) confirms completion of the December 2026 cycle and identifies June 2027 as the next cycle. Its exact dates remain projections.

The 2026 transition is June **and December**, superseding the [January 2025 release](https://www.lseg.com/en/media-centre/press-releases/ftse-russell/2025/russell-us-indexes-move-to-semi-annual-reconstitution) that initially proposed November. Rank day is the last business day of April/October; first preliminary information is five/four weeks before implementation; implementation is after the fourth Friday close in June/second Friday close in December. Calculated effective-session markers use the next XNYS trading session. Projected phases stay calculated until explicitly announced.

For December 2026 the live hub explicitly confirms rank October 30, preliminary lists November 13, updates November 20/27 and December 4/11, and implementation after the December 11 US close. Weekly update markers are created only from explicit current-cycle statements, not projected indefinitely. IPO quarterly additions and other daily corporate actions are outside this calendar’s reconstitution coverage.

## US monthly options / quarterly concentration

[OIC options basics](https://www.optionseducation.org/optionsoverview/options-basics) states the standard third-Friday equity-option convention and holiday adjustment. [Cboe holidays](https://www.cboe.com/about/hours/us-options) supplies full-day options closures; early closes remain trading sessions. The [OIC expiration calendar](https://www.optionseducation.org/referencelibrary/expiration-calendar) explains product-specific series and settlement differences.

Every marker is calculated: standard monthly convention adjusted to the prior XNYS session and live Cboe closures when available. March/June/September/December are labelled quarterly expiry concentration / triple witching (sometimes historically “quad witching”). These markers do not assert all contracts settle together. AM/PM index settlement, last trading times, exercise deadlines, VIX, daily/weekly options and end-of-quarter option series differ and are outside scope.

Good Friday is handled by the exchange calendar. Important checked cases: April 18, 2025 moves to April 17; June 19, 2026 moves to June 18; June 18, 2027 (Juneteenth observed) moves to June 17. March 19, 2027 does not move because Good Friday is March 26. Cboe currently supplies 2026/2027 full-year tables; 2028 uses XNYS calculations with an explicit coverage limitation. Unscheduled closures or provider changes can still change future dates.

## Verification

`tests/test_index_sources.py` covers real CSV shape, rescheduling identities, phase separation, blocked and changed sources, Russell’s semiannual transition, explicit list updates, holiday handling and conservative RSS parsing. Four adapters were also fetched live for November 2, 2026–May 2, 2028; exact observed counts, timestamps, URLs and limitations are recorded in `data/index-live-verification.json`.

The installed exchange-calendars/pandas combination raises `DateOutOfBounds` for valid inputs to `is_session`; helpers use membership in Python dates from the exchange’s session index, which preserves calendar holidays while avoiding timestamp-resolution mismatch.

## Membership revisions

The companion calendar preserves each existing UID using the original index,
date and first URL when migrating old records. Subsequent revisions retain that
UID. A date move within the same S&P or Nasdaq notice requires the same explicit
ticker sets on the same sides. Both legs of multi-date notices must be
accounted for. A truncated table, conflicting dates, older announcement or
previously superseded version is held for review. For a corrected link or an
ambiguous reschedule, update the reviewed seed and supply the old UID in
`supersedes`. Do not leave the superseded record in the seed file.

A provider refresh records an observation of a specific listing. It does not
verify an index change took place. Repeated observations, provider outages and
row ordering alone leave the membership feed unchanged. A material revision
increments the sequence once, updates the modification time and retains prior
fields in `history`. The archive stores extracted facts and links rather than
copies of full licensed reports. Reviewed seeds take precedence over discovery.
Only recent links still visible in the bounded discovery window are inspected
automatically. Past, unlisted or inaccessible notices may require manual review.

## Reviewed notice evidence, 29 December 2026

The dated facts and primary links in `data/membership.json` are the offline
record of these notices. The dates below are announced index changes. A passed
date does not independently establish that a provider implemented a change.

| Index | Notice date | Effective date | Scope of evidence |
|---|---|---|---|
| S&P 500 | 6 Mar 2026 | 23 Mar 2026 | Four additions, four deletions from the S&P 500 rows only |
| S&P 500 | 5 Jun 2026 | 22 Jun 2026 | Two additions, two deletions |
| S&P 500 | 4 Sep 2026 | 21 Sep 2026 | Three additions, three deletions |
| Nasdaq-100 | 12 Dec 2025 | 22 Dec 2025 | Annual notice, six in and six out |
| Nasdaq-100 | 11 Jun 2026 | 22 Jun 2026 | Quarterly notice, five in and five out |
| Nasdaq-100 | 26 Jun 2026 | 7 Jul 2026 | Space Exploration Technologies addition only |
| MSCI Global Standard | 10 Feb and 12 May 2026 | 27 Feb and 29 May 2026 | Selected examples from the USA sections, with complete lists linked |
| S&P 500 | 30 Oct and 23 Nov 2026 | 4 Nov and 2 Dec 2026 | Recovered announcement dates for Okta and SharkNinja |

The [S&P DJI correction](https://press.spglobal.com/2026-12-28-C-O-R-R-E-C-T-I-O-N-S-P-Dow-Jones-Indices)
and its [provider PDF](https://www.spglobal.com/spdji/en/documents/index-news-and-announcements/20261228-spdji-flex5eqh4csr6.pdf)
agree on adding Axiom on 4 January 2027. The prose describes replacing Aptiv
on 4 January, but the S&P 500 deletion table says 5 January. The candidate
keeps the prior table marker as tentative, shows both dates and excludes the
disputed entry from automatic main-calendar annotations. Resolve it only on
new evidence. Aptiv's separate SmallCap 600 entry does not settle that question.

In the website archive, "Provider listing seen this run" means a specific
matching release was read. Reviewed or previously archived facts do not acquire
that label just because the daily job ran. A dated notice is not an index
constituent snapshot. The displayed lists do not reconstruct historical weights.

### Offline review of dated reports

The evidence manifest in `data/membership-evidence.json` records the official
URL, SHA-256 digest, index, effective date, document scope and one-based page
for each reviewed MSCI and Russell report. The date on the manifest is when the
original files were reviewed. It is independent of the daily discovery attempt.
Reports are not bundled. From the repository root, using a local directory of
the original files saved under their URL basenames, run

```sh
python -m scripts.verify_membership_evidence /path/to/reports
```

The offline check covers the exact bytes, MSCI announcement and effective
dates, the cited USA section, and Russell list direction and example tickers.
It does not infer additions from comparisons of unrelated snapshots. A hash
mismatch needs a manual comparison. A PDF re-export alone can alter the hash.

The 2025 MSCI Global Standard reviews took effect at local close on 28 February,
30 May, 26 August and 24 November. The May USA section records no additions,
which does not imply no additions worldwide. The Russell 3000 entry distinguishes
the [May 23 preliminary notice](https://www.lseg.com/en/media-centre/press-releases/ftse-russell/2025/ftse-russell-begins-37th-annual-russell-reconstitution),
final June 27 lists, June 27 after-close implementation and June 30 first trading
session. The selected examples use final lists only.

### MSCI schedule editions

The live adapter accepts the [next eight reviews file](https://www.msci.com/eqb/pressreleases/archive/ir_dates.csv)
when the dated MSCI announcement, delimited data section, event type, cycle
order, and all eight review rows can be verified. The provider issue date is
reported separately in `health.json` as `source_issue_date`. A missing or
older edition cannot refresh last success or supersede a newer correction.
A schedule whose first effective date has already passed is considered stale
until a rolled schedule appears. This conservative check may show partial
coverage during an edition rollover. An unavailable response retains future
events from the last accepted state. Legacy snapshots without an issue date
gain edition tracking on the next successful read.

The public CSV inspected on 29 December 2026 identified its edition as
11 November 2026. Six of the eight cycles intersected the current 18-month
window, yielding 18 phases. The earlier implementation window remains a
calculation. Confirmation requires separate official timing evidence.

### Implementation evidence

Only a reviewed, dated retrospective can upgrade a past cycle. On 29 December
2026 the [FTSE Russell August 2025 recap](https://www.lseg.com/en/insights/ftse-russell/us-mega-caps-jostled-for-top-spot-at-2025-russell-recon)
explicitly confirmed the June 2025 implementation. The [official reconstitution
FAQ](https://www.lseg.com/en/ftse-russell/russell-reconstitution) also described
the June 26, 2026 change in the past tense. The FAQ is a rolling page without a
stable issue date. The archive records the observation date separately.
The [11 December 2026 LSEG recap](https://www.lseg.com/en/about-us/new-at-lseg/apple-reclaims-top-spot-in-the-russell-100-following-the-semi-annual-russell-reconstitution)
explicitly reports that the December reconstitution was completed at the US
close. That specific same-day recap is accepted for this cycle only. Final
files establish the list of names. They cannot independently prove completion.
All three confirmations apply to the cycle, without a claim about execution
of changes to any individual holding.
These annotations appear in the archive and JSON without rewriting the ICS.
