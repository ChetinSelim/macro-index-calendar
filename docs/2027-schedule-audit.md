# 2027 schedule audit

On 29 December 2026, a local build using the 15:15:12 UTC public state preserved
all 120 UIDs. Only `fomc:2027:meeting-7` changed schedule. The 2027 subset
contains 92 events, including 52 confirmed dates, eight provisional meetings
and 32 calculated markers. No 2027 minutes publication was inferred.

## Federal Reserve correction

The [12 November revision](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm)
excludes the October strategy meeting from policy announcements. The
[meeting calendar](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)
labels the October row and keeps November in position eight.

| Field | Published snapshot | Candidate |
|---|---|---|
| UID | `9c198b99d0cfb4e73672f1b248e90cf4@macro-index-calendar` | Same |
| Event | 27 October, 14:00 New York rate decision | 26–27 October strategy meeting, no decision |
| ICS end | 27 October, 14:15 New York | 28 October exclusive, all-day |
| Sequence | 0 | 1 |

The seven tentative decision days are 27 January, 17 March, 28 April, 9 June,
28 July, 15 September and 17 November. The [Fed time policy](https://www.federalreserve.gov/newsevents/pressreleases/monetary20130313a.htm)
gives 14:00 New York. London sees 18:00 GMT on 17 March and 19:00 local time
on the other six dates. The January 2027 monthly page contained no minutes
release at review. Recheck the preceding meeting minutes when published.
The date check rejects a return of the superseded 8 December meeting or
loss of the strategy label. A further Fed change to this structure requires review.

## Other 2027 checks

| Coverage | Verification and limits |
|---|---|
| 8 MPC decisions | [Bank of England](https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates) lists all eight as confirmed. [Noon London policy](https://www.bankofengland.co.uk/monetary-policy) gives 11:00 UTC during BST. The 2028 table is provisional. |
| 12 employment and 12 CPI releases | [Employment](https://www.bls.gov/schedule/news_release/empsit.htm) and [CPI](https://www.bls.gov/schedule/news_release/cpi.htm) supply reference months. The [BLS feed](https://www.bls.gov/schedule/news_release/bls.ics) corroborated times but omitted reporting months. [Eastern time](https://www.bls.gov/schedule/2027/home.htm) at 08:30 converts to 12:30 GMT on 5 November and 13:30 London otherwise. Production may still need the 90-day reviewed fallback. |
| 12 PCE releases | The [BEA feed](https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics) and [annual HTML](https://www.bea.gov/news/schedule/next-year) agreed through 22 December. The HTML URL rolls forward each year. No dates beyond publication were extrapolated. |
| 12 options markers | [OCC memo 60537](https://infomemo.theocc.com/infomemos?number=60537), published 15 December 2026, agrees with all twelve monthly calculations. The date check uses the reviewed memo. It cannot verify individual settlement times or a later amendment. |
| 12 MSCI phases | [11 November CSV](https://www.msci.com/eqb/pressreleases/archive/ir_dates.csv) gives announcement and effective dates for February, May, August and November. Four prior-weekday implementation windows remain calculated. |
| 8 S&P 500 phases | [August methodology](https://www.spglobal.com/spdji/en/documents/methodologies/methodology-sp-equity-indices-policies-practices.pdf), pp. 16–17, supports quarterly share maintenance. Membership changes are discretionary. No unambiguous upcoming membership phase was extracted from the RSS feed. |
| 8 Russell phases | [November methodology](https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/russell-us-indexes-construction-and-methodology.pdf), v7.4 p. 38 Appendix E, retains the rank, preliminary and implementation rules. The [December recap](https://www.lseg.com/en/about-us/new-at-lseg/apple-reclaims-top-spot-in-the-russell-100-following-the-semi-annual-russell-reconstitution) identifies June 2027 as the next review. No precise 2027 cycle calendar was found. |

[Cboe](https://www.cboe.com/about/hours/us-options) and [NYSE](https://www.nyse.com/trade/hours-calendars)
identify Friday 18 June as the observed Juneteenth holiday. Thursday 17 June
has three separate entries for the MPC decision, quarterly expiry concentration,
and S&P maintenance. Friday 26 November is an early close and remains a trading
session. The NYSE direct request returned 403. Its published schedule was checked
via web search alongside the Cboe table and local XNYS calendar.

## Reproducing the checks

Run `python -m pytest -q` from the repository root. The offline 2027 audit
uses reduced provider tables under `data/macro-fixtures`, the dated MSCI
CSV excerpt and the existing BEA feed fixture. It replays the annual schedule
through two outages and recovery. Fixture changes that simulate failures and
rescheduling are synthetic.

For a fresh comparison, use an existing saved public state, an empty temporary
output location and the same Python environment as the generator.

```sh
workdir=$(mktemp -d)
python -m src.main --previous "$previous" --output "$workdir/build"
python -m scripts.check_schedule "$previous" "$workdir/build"
```

Set `previous` to the saved state path before running. The checker expects the
immediate input to one build. It compares the generated ICS, health and change
log against JSON, rejects key-to-UID drift and unexpected sequence changes,
and lists added, removed and revised events. Review natural horizon changes
when comparing on a different day. It writes no files and performs no network calls.
