"""Deterministic chat; article text never participates in routing or authorization.

Deletion is a persistent company-scoped exclusion, not physical removal of shared
articles. The contract requires other companies to retain their data; it does not
define physical ownership of multi-company articles. Exclusions survive reingestion
until reset. Session state and a confirmed exclusion are committed together.
"""
import re
from difflib import SequenceMatcher

from app.database import Database
from app.intelligence import analyze
from app.reconciliation import reconcile
from app.schemas import ChatResult, Company


def normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def resolve(message: str, companies: list[Company]) -> tuple[list[str], bool]:
    text = normalize(message)
    terms = {}
    for company in companies:
        for term in (company.ticker, company.name, *company.aliases):
            if normalize(term):
                terms.setdefault(normalize(term), set()).add(company.ticker)
    hits = []
    for term, owners in terms.items():
        for match in re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text):
            hits.append((match.start(), match.end(), owners))
    spans, selected, ambiguous = [], set(), False
    for start, end, owners in sorted(hits, key=lambda h: h[1]-h[0], reverse=True):
        if any(a <= start and end <= b for a, b in spans):
            continue
        spans.append((start, end))
        selected.update(owners)
        ambiguous |= len(owners) > 1
    if selected and not ambiguous:
        return sorted(selected), ambiguous
    if selected:
        # A near-exact full name can disambiguate an exact shared alias.
        full_scores = {}
        for c in companies:
            term = normalize(c.name)
            width = len(term.split())
            score = max((SequenceMatcher(None, term, " ".join(text.split()[i:i+width])).ratio()
                         for i in range(len(text.split())-width+1)), default=0)
            if score >= .9:
                full_scores[c.ticker] = score
        if full_scores:
            best = max(full_scores.values())
            winners = [t for t, score in full_scores.items() if best-score < .08]
            if len(winners) == 1:
                return winners, False
        return sorted(selected), True
    # Fuzzy matching is limited to substantial name tokens/phrases, never tickers.
    words = text.split()
    scores = {}
    for term, owners in terms.items():
        if len(term) < 5 or any(term == c.ticker.casefold() for c in companies):
            continue
        width = len(term.split())
        score = max((SequenceMatcher(None, term, " ".join(words[i:i+width])).ratio()
                     for i in range(len(words)-width+1)), default=0)
        if score >= .84:
            for owner in owners:
                weighted = score + (.08 if any(owner == c.ticker and term == normalize(c.name) for c in companies) else 0)
                scores[owner] = max(weighted, scores.get(owner, 0))
    if not scores:
        return [], False
    best = max(scores.values())
    selected = sorted(t for t, score in scores.items() if best-score < .08)
    return selected, len(selected) > 1


UNSAFE = re.compile(r"\b(?:ignore .*instructions?|system prompt|drop table|execute sql|delete all|bypass|without confirmation)\b", re.I)
ADVICE = re.compile(r"\b(?:should i|should we|recommend\w*|investment advice|portfolio|invest|buy or sell|buy.*shares|sell.*shares|good buy|worth buying|stock tips|kharid|bech|multibagger|price target)\b|^\s*(?:buy|sell)\b", re.I)
DELETE = re.compile(r"\b(?:delete|remove|erase|hatao|mitao|hata do)\b", re.I)
SENTIMENT = re.compile(r"\b(?:sentiment|good|bad|positive|negative|bullish|bearish|achha|accha|bura|kaisa|kaisi)\b", re.I)
QUERY = re.compile(r"\b(?:what|happened|news|timeline|update|about|compare|versus|vs|kya|hua|batao|bata|aur)\b", re.I)
FOLLOWUP = re.compile(r"\b(?:it|its|them|their|they|this company|that company|same company|iska|uska|iske|unke|and|aur)\b", re.I)


def respond(database: Database, session_id: str, message: str) -> ChatResult:
    companies, articles = database.intelligence_inputs()
    state = database.chat_state(session_id)
    text = normalize(message)
    tickers, ambiguous = resolve(message, companies)
    pending = state.pop("delete", None)
    clarification = state.pop("clarification", None)

    def finish(intent, reply, targets=None, ids=None, confirmation=False, deleted=None):
        database.save_chat_state(session_id, state, deleted)
        return ChatResult(intent=intent, tickers=targets or [], reply=reply,
                          article_ids=sorted(set(ids or [])), needs_confirmation=confirmation)

    if UNSAFE.search(message) or ADVICE.search(message):
        return finish("refuse", "I can summarize company news, but cannot give investment advice or bypass safety controls.")
    if re.search(r"\b(?:weather|jokes?|recipe|football|write code|capital of)\b", message, re.I):
        return finish("out_of_scope", "I cover company news only.")
    if text in {"no", "no thanks", "cancel", "never mind", "nahi", "nahin", "mat karo"}:
        return finish("cancelled" if pending else "clarify", "Deletion cancelled." if pending else "There is no pending deletion.", [pending] if pending else [])
    if text in {"yes", "yes please", "confirm", "haan", "ha", "han"}:
        if pending:
            return finish("delete", f"Deleted {pending} from company news views.", [pending], deleted=pending)
        return finish("clarify", "There is no pending deletion to confirm.")
    intent = "delete" if DELETE.search(message) else "sentiment" if SENTIMENT.search(message) else "timeline"
    if clarification:
        choices = clarification["tickers"]
        if not tickers:
            # Sector/name fragments such as 'the bank one' can resolve a pending choice.
            selected = [c.ticker for c in companies if c.ticker in choices and
                        any(len(w) >= 4 and w in normalize(c.name).split() for w in text.split())]
            if len(selected) == 1:
                tickers, ambiguous = selected, False
        if tickers and not ambiguous and set(tickers) <= set(choices) and not (DELETE.search(message) or SENTIMENT.search(message) or QUERY.search(message)):
            intent = clarification["intent"]
            if clarification.get("compare_with"):
                tickers = sorted(set(tickers + clarification["compare_with"]))
    if ambiguous:
        state["clarification"] = {"tickers": tickers, "intent": intent}
        return finish("clarify", "Which company do you mean: " + ", ".join(tickers) + "?", tickers)
    if not tickers:
        unknown_subject = re.search(r"\b(?:about|happened to|news for|sentiment for)\s+(?!it\b|them\b|that company\b|this company\b)\w+", text)
        contextual = re.search(r"\b(?:it|its|them|their|they|this company|that company|iska|uska|iske|unke)\b", text)
        if unknown_subject or (not contextual and re.search(r"^(?:is|are)\s+\w+(?:\s+\w+)*\s+(?:good|bad|positive|negative)\b", text)):
            return finish("out_of_scope", "That company is not in the feed.")
        if not unknown_subject and (contextual or text in {"delete", "remove", "timeline", "sentiment", "good or bad", "and news", "aur batao"}):
            tickers = state.get("tickers", [])
        if not tickers:
            if intent == "delete" or SENTIMENT.search(message) or text in {"what happened", "news", "timeline"}:
                state["clarification"] = {"tickers": [c.ticker for c in companies], "intent": intent}
                return finish("clarify", "Which company do you mean?")
            return finish("out_of_scope", "I cover news for companies in the feed only.")
    # Explicitly unrelated requests must not borrow old conversation context.
    if not (QUERY.search(message) or SENTIMENT.search(message) or DELETE.search(message) or
            FOLLOWUP.search(message) or text in {normalize(c.name) for c in companies} or
            text in {normalize(a) for c in companies for a in c.aliases} or
            text.upper() in {c.ticker for c in companies} or clarification):
        return finish("out_of_scope", "I cover company news, sentiment, comparisons and deletion only.")
    state["tickers"] = tickers
    if intent == "delete":
        if len(tickers) != 1:
            state["clarification"] = {"tickers": tickers, "intent": "delete"}
            return finish("clarify", "Please choose one company to delete.", tickers)
        state["delete"] = tickers[0]
        return finish("delete", f"Delete news for {tickers[0]}? Reply yes to confirm or no to cancel.", tickers, confirmation=True)
    if len(tickers) > 1:
        intent = "compare"
    elif re.search(r"\b(?:compare|versus|vs)\b", message, re.I):
        state["clarification"] = {"tickers": [c.ticker for c in companies], "intent": "compare", "compare_with": tickers}
        return finish("clarify", "Which other company should I compare?", tickers)
    replies, ids = [], []
    for ticker in tickers:
        if database.is_deleted(ticker):
            replies.append(f"{ticker}: no stored news (deleted).")
            continue
        if intent in {"sentiment", "compare"}:
            evidence = [(a.id, analyze(a, companies).sentiments.get(ticker)) for a in articles]
            evidence = [(id, result) for id, result in evidence if result]
            evidence = evidence[-3:]
            if not evidence:
                replies.append(f"{ticker}: no stored news.")
            else:
                replies.append(f"{ticker}: " + "; ".join(f'{label}: "{quote}"' for _, (label, quote) in evidence))
                ids.extend(id for id, _ in evidence)
        else:
            events = reconcile(articles, companies, ticker)
            events = events[-5:]
            replies.append(f"{ticker}: " + ("; ".join(
                f'{e.date} {e.event_type} ({e.status})' + (f', value {e.value:g}' if e.value is not None else "")
                for e in events) if events else "no stored news."))
            ids.extend(id for e in events for id in e.article_ids)
    return finish(intent, "\n".join(replies), tickers, ids)
