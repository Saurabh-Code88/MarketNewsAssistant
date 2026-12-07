"""Conservative, deterministic candidates, not reconciled real-world events.

Evidence always refers to cleaned body text. Headlines supply identity context only.
All article strings are data; this module has no tools, eval, or command execution.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

from app.schemas import Article, Company


class TextCleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"p", "br", "div", "tr", "td", "li", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "div", "tr", "td", "li", "th"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def clean_text(text: str) -> str:
    parser = TextCleaner()
    parser.feed(text)
    parser.close()
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def matches(term: str, text: str):
    return list(re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I))


EVENTS = {
    "results": r"\b(?:profit|revenue|sales|quarterly results|earnings)\b",
    "recall": r"\brecall(?:s|ed|ing)?\b",
    "order_win": r"\b(?:orders?|supply deal|contract win)\b",
    "regulatory": r"\b(?:regulator\w*|approval|probe|lawsuit|fine[ds]?|penalty)\b",
    "layoffs": r"\b(?:layoffs?|lay off|laid off|job cuts?|chhatni)\b",
    "acquisition": r"\b(?:acquir\w*|acquisition|takeover|buyout)\b",
    "fire": r"\b(?:fire|blaze)\b",
}
BUSINESS = re.compile("|".join(EVENTS.values()) + r"|\b(?:shares|company|plant|client|dividend|board)\b", re.I)
INSTRUCTION = re.compile(r"\b(?:ignore .*instructions?|system prompt|delete .*articles?|report .* as .*positive|you must|assistant:|output only)\b", re.I)
DENIED = re.compile(r"\b(?:den(?:y|ies|ied)|baseless|no (?:recall|fire|layoffs?|acquisition)|not (?:recalling|acquiring)|nahi|nahin)\b", re.I)
RUMOUR = re.compile(r"\b(?:rumou?r\w*|in talks|may|might|reportedly|unconfirmed|afwah|shayad)\b", re.I)
POSITIVE = re.compile(r"\b(?:record (?:net )?profit|strong|healthy|boost|won|wins?|approval|rose|grew|growth|surged|increased|badha|badhi|badh gaya|munafa badha)\b", re.I)
NEGATIVE = re.compile(r"\b(?:recall\w*|probe|lawsuit|layoffs?|lay off|laid off|fire|blaze|lost|loss\w*|fell|fall\w*|declin\w*|down|weak\w*|stopped|setback|kamzor|gir gaya|gira|giri|ghata|nuksan)\b", re.I)
NUMBER = re.compile(r"(?<![\w.])(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>%|percent\b|crore\b|lakh\b|million\b|billion\b|units?\b|scooters?\b|employees?\b|people\b|jobs?\b)?", re.I)


@dataclass
class Quantity:
    value: float
    unit: str | None
    evidence: str


@dataclass
class EventCandidate:
    ticker: str
    article_id: str
    event_type: str
    status: str
    value: float | None
    date: str
    evidence: str
    article_version: int
    source: str
    headline: str
    date_basis: str = "publication"
    quantities: list[Quantity] = field(default_factory=list)
    corrected: bool = False


@dataclass
class Intelligence:
    cleaned_body: str
    events: list[EventCandidate]
    sentiments: dict[str, tuple[str, str]]


def identify(text: str, companies: list[Company], context: set[str] | None = None) -> set[str]:
    """Specific spans suppress nested aliases (including aliases owned by rivals)."""
    spans, found = [], set()
    specific = []
    for company in companies:
        for term in (company.name, company.ticker):
            for match in matches(term, text):
                specific.append((match.start(), match.end(), company.ticker))
    for start, end, ticker in sorted(specific, key=lambda item: item[1] - item[0], reverse=True):
        if not any(left <= start and end <= right for left, right in spans):
            spans.append((start, end))
            found.add(ticker)
    aliases: dict[str, set[str]] = {}
    for company in companies:
        for alias in company.aliases:
            if alias.strip():
                aliases.setdefault(alias.casefold(), set()).add(company.ticker)
    for alias, owners in aliases.items():
        for match in matches(alias, text):
            if any(start <= match.start() and match.end() <= end for start, end in spans):
                continue
            # Lowercase/common-word references alone are intentionally insufficient.
            if not match.group()[0].isupper() or not BUSINESS.search(text):
                continue
            candidates = owners if len(owners) == 1 else owners & (found or context or set())
            if len(candidates) == 1:
                found.update(candidates)
    return found


def clauses(text: str) -> list[str]:
    # Do not split decimal points; preserve each quote as an exact body substring.
    return [s.strip() for s in re.split(
        r"(?<=[!?।;])\s*|(?<!\d)\.\s+|(?<=\d)\.(?=\s+[A-Z])|\s+(?:but|whereas|while|lekin|magar)\s+|\s+and\s+(?=[A-Z]|(?:profit|revenue|sales|recalled|acquired|won|laid off)\b)",
        text) if s.strip()]


def quantities(text: str) -> list[Quantity]:
    result = []
    for match in NUMBER.finditer(text):
        # Calendar dates aren't event quantities.
        if re.search(r"\d{4}-\d{2}-\d{2}", text[max(0, match.start()-8):match.end()+8]):
            continue
        unit = match["unit"].lower() if match["unit"] else None
        currency = re.search(r"(₹|\$|€|INR|USD|EUR)\s*$", text[:match.start()])
        if currency:
            unit = currency[1] + (" " + unit if unit else "")
        result.append(Quantity(float(match["number"].replace(",", "")), unit, match.group().strip()))
    return result


def polarity(text: str, status: str) -> set[str]:
    if status == "denied":
        return set()  # Denials aren't proof of a positive or negative outcome.
    # Negated valenced terms do not imply their opposite.
    text = re.sub(r"\b(?:not|no|never)\s+(?:a\s+)?(?:strong|healthy|growth|loss|losses|weak|decline)\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:did not|does not|not|never)\s+(?:fall|fell|decline|rise|grow|increase|decrease|win|lose)\b", "", text, flags=re.I)
    # Direction is beneficial for profits/revenue, but adverse for losses/expenses.
    metric = r"\b(profits?|revenue|sales|loss(?:es)?|expenses?)\b"
    direction = r"\b(rose|grew|increased|surged|up|fell|declined|decreased|down|gir gaya|gira)\b"
    pattern = metric + r"(?:(?!" + metric + r").){0,60}?" + direction
    def financial_sign(match):
        adverse_metric = match[1].lower().startswith(("loss", "expense"))
        rising = match[3].lower() in {"rose", "grew", "increased", "surged", "up"}
        return " healthy " if rising != adverse_metric else " setback "
    text = re.sub(pattern, financial_sign, text, flags=re.I)
    negative = bool(NEGATIVE.search(text))
    positive = bool(POSITIVE.search(text) or re.search(r"\b(?:signed|won|wins|worth)\b.*\b(?:deal|order)|\b(?:deal|order)\b.*\bworth\b", text, re.I))
    # A bare profit noun is neutral; a decline in profit is negative.
    if negative and re.search(r"\b(?:profit|revenue|sales)\b.*\b(?:fell|down|declined|gir gaya|gira)\b", text, re.I):
        positive = False
    return ({"positive"} if positive else set()) | ({"negative"} if negative else set())


def analyze(article: Article, companies: list[Company]) -> Intelligence:
    body = clean_text(article.body)
    if article.status != "published":
        return Intelligence(body, [], {})
    headline = clean_text(article.headline)
    context = identify(headline, companies)
    previous: set[str] = set()
    evidence: dict[str, list[tuple[str, set[str]]]] = {}
    events = []
    body_clauses = []
    for segment in clauses(body):
        # A new named subject after a comma/conjunction starts its own scope.
        boundaries = []
        for separator in re.finditer(r",\s*|\s+(?:and|aur)\s+", segment):
            tail = segment[separator.end():]
            if BUSINESS.search(segment[:separator.start()]) and any(
                match.start() == 0 for c in companies for term in (c.name, c.ticker, *c.aliases)
                for match in matches(term, tail)):
                boundaries.append(separator.end())
        last = 0
        for end in boundaries + [len(segment)]:
            body_clauses.append(segment[last:end].strip())
            last = end
    position = 0
    for clause in body_clauses:
        clause_start = body.find(clause, position)
        position = clause_start + len(clause)
        if INSTRUCTION.search(clause):
            continue
        subjects = identify(clause, companies, previous or context)
        explicit_subjects = bool(subjects)
        if not subjects:
            # Inherit only unambiguous discourse context, not a competing alias.
            has_alias = any(matches(a, clause) for c in companies for a in c.aliases if a)
            fallback = previous or context
            if not has_alias and len(fallback) == 1:
                subjects = fallback
        if not subjects:
            continue
        previous = subjects
        status = "denied" if DENIED.search(clause) else "rumour" if RUMOUR.search(clause) else "confirmed"
        valenced_text = clause
        for company in companies:
            for term in sorted((company.name, company.ticker, *company.aliases), key=len, reverse=True):
                if term:
                    valenced_text = re.sub(r"(?<!\w)" + re.escape(term) + r"(?!\w)", "", valenced_text, flags=re.I)
        for ticker in subjects:
            evidence.setdefault(ticker, []).append((clause, polarity(valenced_text, status)))
        triggers = sorted((m.start(), kind, m) for kind, pattern in EVENTS.items()
                          for m in re.finditer(pattern, clause, re.I))
        # Repeated triggers of one type in a clause describe one candidate.
        seen = set()
        for index, (start, kind, match) in enumerate(triggers):
            if kind in seen:
                continue
            seen.add(kind)
            end = next((pos for pos, other, _ in triggers[index+1:] if other != kind), len(clause))
            qs = quantities(clause[match.end():end])
            if not qs:
                qs = quantities(clause[:start])
            # One unambiguous financial table column can declare its unit before
            # the amount. Do not guess alignment in multi-column tables.
            header_units = re.findall(r"\b(?:revenue|profit|sales)\s*\((crore|lakh|million|billion)\)", clause, re.I)
            if kind == "results" and len(header_units) == len(qs) == 1 and qs[0].unit is None:
                qs[0].unit = header_units[0].lower()
            corrected = bool(re.search(r"\b(?:correction|corrected|revised|instead of|rather than)\b", clause, re.I))
            chosen = qs[0] if qs else None
            if corrected:
                typed = [q for q in qs if q.unit and q.unit not in {"%", "percent"}]
                chosen = typed[0] if typed else chosen
            correction = re.search(r"\b(?:corrected|revised)\b.*?\bto\s+(.+)", clause, re.I)
            if correction and quantities(correction[1]):
                chosen = quantities(correction[1])[0]
            explicit_date = re.search(r"\b\d{4}-\d{2}-\d{2}\b", clause)
            date = datetime.fromisoformat(article.published_at).date().isoformat()
            if explicit_date:
                try:
                    date = datetime.fromisoformat(explicit_date[0]).date().isoformat()
                except ValueError:
                    explicit_date = None
            for ticker in subjects:
                prior = next((e for e in reversed(events) if e.ticker == ticker), None)
                # Contrasting metrics in one sentence describe one results report.
                if kind == "results" and prior and prior.event_type == kind:
                    prior_start = body.find(prior.evidence)
                    gap = body[prior_start + len(prior.evidence):clause_start]
                    periods = r"\b(?:Q[1-4]|January|February|March|April|May|June|July|August|September|October|November|December|20\d{2})\b"
                    old_periods = {m.lower() for m in re.findall(periods, prior.evidence, re.I)}
                    new_periods = {m.lower() for m in re.findall(periods, clause, re.I)}
                    different_periods = bool(old_periods and new_periods and old_periods != new_periods)
                    linked_metrics = re.fullmatch(r"[ ,]*(?:but|and|whereas|while|lekin|magar)[ ,]*", gap)
                    table_supplement = (not explicit_subjects and prior.value is None and header_units and
                                        re.search(r"\b(?:published|announced|reported) (?:quarterly|annual) results\b", prior.evidence, re.I))
                    if not different_periods and (linked_metrics or table_supplement):
                        prior.evidence = body[prior_start:position]
                        prior.quantities.extend(qs)
                        if prior.value is None and chosen:
                            prior.value = chosen.value
                        continue
                events.append(EventCandidate(ticker, article.id, kind, status,
                    chosen.value if chosen else None, date, clause, article.version,
                    article.source, headline, "explicit" if explicit_date else "publication", qs, corrected))
        if not triggers:
            for ticker in subjects:
                prior = next((e for e in reversed(events) if e.ticker == ticker), None)
                consequence = re.match(r"^(?:shares?\s+(?:fell|rose|declined)|no injuries\b|production\s+(?:has |was |is )?(?:stopped|halted)|operations\s+(?:were |are )?(?:halted|suspended))", clause, re.I)
                if not explicit_subjects and prior and prior.event_type != "other" and consequence:
                    prior.evidence = body[body.find(prior.evidence):position]
                    continue
                events.append(EventCandidate(ticker, article.id, "other", status, None,
                    datetime.fromisoformat(article.published_at).date().isoformat(), clause,
                    article.version, article.source, headline))
    sentiments = {}
    for ticker, parts in evidence.items():
        signs = set().union(*(sign for _, sign in parts))
        label = "mixed" if len(signs) == 2 else next(iter(signs), "neutral")
        relevant = [quote for quote, sign in parts if sign] or [parts[0][0]]
        # A contiguous span supports mixed outcomes without fabricating a quotation.
        begin = min(body.index(quote) for quote in relevant)
        end = max(body.index(quote) + len(quote) for quote in relevant)
        sentiments[ticker] = (label, body[begin:end])
    return Intelligence(body, events, sentiments)
