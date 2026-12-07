"""Conservative on-demand event reconciliation.

Date: earliest explicit event date, otherwise earliest supporting publication date.
Value: counts unchanged; monetary scales converted to crore (no FX conversion).
Percentages alone do not establish an absolute event value and return null.
Ordering: date, type, status, value, then sorted unique article IDs.
Latest publication resolves status/value; explicit corrections outrank ordinary reports.
Ties use version and article ID, never ingestion order. Conflicting equal-version
input records are deterministically selected here; normal SQLite input is unique.
"""
import re
from datetime import date, datetime, timezone

from app.intelligence import EventCandidate, analyze
from app.schemas import Article, Company, TimelineEvent


STOP = set("a an the its it of to in on at for by with and or from into any this that "
           "said says reported report reports earlier announced covers cover correction corrected "
           "revised not rather instead than after before syndicated calling people familiar "
           "matter will is was were has have had be been as worth confirmed denied denies "
           "talk talks acquire acquired acquisition recall recalls recalling order won wins "
           "unit units crore million billion percent may might rumour rumor plans plan".split())


def context(event: EventCandidate, company: Company) -> set[str]:
    text = event.evidence.lower()
    for name in (company.name, company.ticker, *company.aliases):
        if name:
            text = re.sub(r"(?<!\w)" + re.escape(name.lower()) + r"(?!\w)", " ", text)
    words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words if w not in STOP and len(w) > 2}


def number(event: EventCandidate) -> tuple[float | None, str | None]:
    if event.value is None:
        return None, None
    quantity = next((q for q in event.quantities if q.value == event.value), None)
    unit = quantity.unit if quantity else None
    if unit in {"%", "percent"}:
        return None, "percentage"
    for scale, factor in (("billion", 100), ("million", .1), ("lakh", .01), ("crore", 1)):
        if unit and scale in unit:
            currency = unit.replace(scale, "").strip() or "unspecified"
            return event.value * factor, "money:" + currency
    if unit in {"₹", "INR", "$", "USD", "€", "EUR"}:
        return event.value / 10000000, "money:" + unit
    if unit in {"employee", "employees", "people", "job", "jobs"}:
        return event.value, "people"
    return event.value, "count"


def compatible(a: EventCandidate, b: EventCandidate, company: Company) -> bool:
    if (a.ticker, a.event_type) != (b.ticker, b.event_type):
        return False
    # Two candidates in one article may be separate events of the same type.
    if a.article_id == b.article_id:
        return a.evidence == b.evidence
    days = abs((date.fromisoformat(a.date) - date.fromisoformat(b.date)).days)
    if days > 14 or (a.date_basis == b.date_basis == "explicit" and a.date != b.date):
        return False
    left, right = context(a, company), context(b, company)
    shared = left & right
    av, au = number(a)
    bv, bu = number(b)
    if av is not None and bv is not None and au != bu:
        return False
    correction = a.corrected or b.corrected
    if av is not None and bv is not None and av != bv and not correction:
        return False
    # A stated old number anchors corrections even if the wording changed.
    old_number = bool({q.value for q in a.quantities} & {q.value for q in b.quantities})
    if correction and shared and old_number:
        return True
    if left == right and left:
        return True
    return len(shared) >= 2 and len(shared) / max(1, len(left | right)) >= .35


def published_key(article: Article):
    stamp = datetime.fromisoformat(article.published_at)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc), article.version, article.id, article.model_dump_json()


def reconcile(articles: list[Article], companies: list[Company], ticker: str) -> list[TimelineEvent]:
    registry = {c.ticker: c for c in companies}
    if ticker not in registry:
        return []
    latest = {}
    for article in articles:
        current = latest.get(article.id)
        if current is None or (article.version, published_key(article)) > (current.version, published_key(current)):
            latest[article.id] = article
    current_articles = sorted((a for a in latest.values() if a.status == "published"), key=published_key)
    order = {a.id: published_key(a) for a in current_articles}
    candidates = [event for article in current_articles for event in analyze(article, companies).events
                  if event.ticker == ticker]
    candidates.sort(key=lambda e: (order[e.article_id], e.event_type, e.evidence))
    groups: list[list[EventCandidate]] = []
    for candidate in candidates:
        possible = [g for g in groups if all(compatible(candidate, other, registry[ticker]) for other in g)]
        # Multiple possible matches are ambiguous: retain a separate event.
        if len(possible) == 1:
            possible[0].append(candidate)
        else:
            groups.append([candidate])
    events = []
    for group in groups:
        newest = max(group, key=lambda e: (order[e.article_id], e.evidence))
        corrections = [e for e in group if e.corrected and number(e)[0] is not None]
        valued = [e for e in group if number(e)[0] is not None]
        chosen = max(corrections or valued, key=lambda e: (order[e.article_id], e.evidence)) if valued else None
        explicit = [e.date for e in group if e.date_basis == "explicit"]
        events.append(TimelineEvent(event_type=newest.event_type, status=newest.status,
            value=number(chosen)[0] if chosen else None, date=min(explicit or [e.date for e in group]),
            article_ids=sorted({e.article_id for e in group})))
    return sorted(events, key=lambda e: (e.date, e.event_type, e.status,
                  e.value is None, e.value or 0, e.article_ids))
