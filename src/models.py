"""Shared adapter contract. Keys identify logical releases, not their scheduled dates."""
from dataclasses import dataclass, field
from datetime import date, datetime

CATEGORIES = ('fomc', 'boe', 'nfp', 'cpi', 'pce', 'msci', 'sp500', 'russell', 'options', 'elections')
LABELS = dict(zip(CATEGORIES, ('FOMC', 'Bank of England', 'US Non-Farm Payrolls', 'US CPI', 'US PCE', 'MSCI', 'S&P 500', 'Russell', 'Options expiry', 'US elections')))
EARNINGS = {
    'earnings_aapl': 'Apple (AAPL) earnings',
    'earnings_msft': 'Microsoft (MSFT) earnings',
    'earnings_googl': 'Alphabet (GOOGL/GOOG) earnings',
    'earnings_amzn': 'Amazon (AMZN) earnings',
    'earnings_nvda': 'Nvidia (NVDA) earnings',
    'earnings_meta': 'Meta (META) earnings',
    'earnings_tsla': 'Tesla (TSLA) earnings',
}
REQUIRED_EVENT_CATEGORIES = CATEGORIES
CATEGORIES += tuple(EARNINGS)
LABELS.update(EARNINGS)

@dataclass
class Event:
    key: str
    category: str
    title: str
    start: date | datetime
    source_url: str
    description: str
    certainty: str = 'confirmed'  # confirmed, provisional, calculated
    phase: str = 'announcement'
    through: date | None = None  # inclusive final day of a multi-day all-day event

    @property
    def first_day(self):
        return self.start.date() if isinstance(self.start, datetime) else self.start

    @property
    def last_day(self):
        return self.through or self.first_day

@dataclass
class SourceResult:
    category: str
    events: list[Event] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    status: str = 'ok'  # ok, partial, unavailable, pending (verified schedule, no announced future date)
    verified_at: str | None = None  # ISO UTC timestamp for reviewed offline fallback
    source_issue_date: str | None = None  # Provider's schedule edition, separate from fetch time.
