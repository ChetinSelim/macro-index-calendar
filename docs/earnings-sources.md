# Magnificent Seven earnings sources

Implementation and live source review: 27 November 2026. The daily build reports current evidence in `health.json`; this document records the original investigation, not a permanently current schedule.

## Scope and timing

Seven independent sources cover Apple, Microsoft, Alphabet, Amazon, Nvidia, Meta and Tesla. This is the conventional Magnificent Seven group; membership is not recalculated from daily S&P 500 weights. Alphabet's two listed share classes do not produce duplicate earnings events.

Only issuer-announced dates are published. No quarterly date is extrapolated from last year's calendar, and no analyst estimate is passed off as an official schedule. `pending` means a successfully checked schedule contains no future earnings date; `unavailable` means the schedule could not be verified. These are distinct from a source supplying actual upcoming events. Each company is checked independently on every daily run.

A results announcement and the subsequent management call have different event identities and may have different times. Date-only or after-close publication windows use all-day results entries. A webcast time is used for a call, never silently substituted for a release time. Exact times use an IANA source timezone and are converted to Europe/London, including the US/UK daylight-saving mismatch weeks. Approximate official times must be identified as provisional.

For example, [Microsoft's October 2026 notice](https://news.microsoft.com/source/2026/10/07/microsoft-announces-quarterly-earnings-release-date-69/) announced results after market close and a separate 2:30 p.m. Pacific call. Earnings are not universally after close: [JPMorganChase's October 2026 notice](https://www.jpmorganchase.com/ir/news/2026/jpmc-to-host-third-quarter-2026-earnings-call) scheduled results around 7 a.m. Eastern and its call at 8:30 a.m. Eastern. JPMorganChase is an explanatory example, not an additional calendar constituent.

## Official schedules and formats

| Company | Official investor source | Automated format |
|---|---|---|
| Apple | https://investor.apple.com/investor-relations/default.aspx | Public Q4 event JSON on the issuer's domain |
| Amazon | https://ir.aboutamazon.com/events/default.aspx | Public Q4 event JSON, plus issuer press releases where applicable |
| Nvidia | https://investor.nvidia.com/events-and-presentations/events-and-presentations/default.aspx | Public Q4 event and press-release JSON |
| Meta | https://investor.atmeta.com/investor-events/default.aspx | Public Q4 event and press-release JSON |
| Microsoft | https://news.microsoft.com/source/feed/?s=earnings+release+date | Official RSS containing full scheduling notices |
| Alphabet | https://abc.xyz/investor/news/ | Public Q4 press-release JSON used by the investor-news widget |
| Tesla | https://ir.tesla.com/ | Official quarterly earnings table, with linked production/earnings notices for timing |

The Q4 endpoints are the public feeds used by the companies' own investor-relations widgets, not a paid third-party API. Event feeds use `/feed/Event.svc/GetEventList`; press-release feeds use `/feed/PressRelease.svc/GetPressReleaseList`. Event queries request the newest 48 records in descending date order, including upcoming events; they fail closed if the entire bounded page is filled with upcoming events. On the initial review, Nvidia's bounded result matched the first 48 of its 185-record complete archive, including its future non-earnings conference. Amazon, Nvidia and Meta also check the latest 50 press-release headlines and retrieve matching earnings scheduling notices from the past 120 days. The adapter source records exact query parameters. These feeds were preferred to scraping empty JavaScript-rendered HTML shells. No keys or authentication are required.

Microsoft and Alphabet date notices explicitly identify reporting periods; Q4 event titles identify the fiscal year and quarter. Tesla's quarterly table identifies the year and quarter separately from its earnings date. UIDs are based on company, reporting period and phase, so rescheduling preserves identity.

## Verification and limitations

The implementation is exercised against real official historical schedule records as well as future-dated fixture scenarios. Live historical replay verified Apple's 2 November call, Amazon's 29 October call, Nvidia's 17 November approximate release and later call, Meta's 21 October release and call, and Microsoft/Alphabet's 28 October releases and calls. Tesla's table and notice parser were verified using minimal excerpts of the official page; automated live access was blocked. A historical parse proves the source format works; it is not counted as upcoming coverage. The live publication reports actual future counts, last verified check and failures separately for every company.

At the initial local review, Apple, Microsoft, Alphabet, Amazon, Nvidia and Meta supplied readable official data but no upcoming earnings dates. Tesla's official site and independently tested SEC routes returned HTTP 403 to the automated client. The Tesla adapter reports that failure, retries the official source daily, and preserves any previously verified future Tesla events. It does not bypass restrictions or pretend a fixture is live evidence. GitHub-hosted access can differ; the deployed health report is authoritative for the production result.

A company may publish a new date notice before its event widget is updated. Where only an official call is available, coverage does not imply that the exact results-release time is known. Unsupported notice formats, conflicting identities, blocked sources and partial parsing are visible rather than guessed. Feed layout changes can require parser maintenance.

Existing subscribers keep the same `calendar.ics` URL. GitHub Actions updates it daily; Google Calendar controls when its subscription copy refreshes.
