"""The model decides what to investigate. The controller enforces evidence and spend rules."""

import time
from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..directory_web import rank
from .evidence import contains, grade, norm, owns
from .research import key


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["read", "more", "search", "finish"]
    page: int
    query: str
    employer: str
    title: str
    sources: list[int] = Field(max_length=5)
    reason: str = Field(max_length=500)


class Check(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    title: str = Field(max_length=150)
    quote: str = Field(max_length=400)
    reason: str = Field(min_length=1, max_length=400)


class PassageChoice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source: int
    reason: str = Field(min_length=1, max_length=300)


class Approval(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    worthwhile: bool
    reason: str = Field(max_length=300)


MISSION = """Research this banker's current employer and exact title. The recorded firm may be old.
Choose your own next action. read opens one available URL by page ID. more reveals another evidence batch.
search drafts an original, short professional query. Investigate new employers, appointments, prior experience,
alternative names or employer domains when helpful. No private details. Never repeat an attempt.
finish gives your best grounded finding. Preserve leads even if unverified. Cite evidence IDs, never URL IDs.
Prefer an employer team card over directories. Distinguish current titles from past jobs and neighboring people.
Always include the best supported employer, title and sources so far, even when requesting more evidence.
Use zero for unused page, empty string for missing facts, [] for no sources. State the unresolved gap in reason."""


def cards(case):
    _name, firm = case.c["name"], case.c["firm"]

    def priority(pair):
        i, s = pair
        return (
            s.kind == "snippet",
            not owns(s.url, firm),
            not contains(s.text, firm),
            -i,
        )

    return sorted(enumerate(case.sources, 1), key=priority)


def routes(case):
    available = [
        u
        for u in case.routes
        if u in case.pages or (case.ledger.live and case.limit > 0)
    ]
    return sorted(
        available,
        key=lambda u: (
            u not in case.pages,
            not owns(u, case.c["firm"]),
            rank(u, case.c["name"]),
            u,
        ),
    )


def verify(ask, c, sources, action, level, why, event, seen):
    """Independently read primary pages even if the planner cited only a directory."""
    if level in ("unresolved", "conflict"):
        return level, why, action
    primary = []
    for i in sorted(seen):
        source = sources[i - 1]
        if source.kind != "page" or not owns(source.url, action.employer):
            continue
        single = action.model_copy(update={"sources": [i]})
        verdict, _ = grade(c, sources, single)
        if verdict == "conflict":
            return "conflict", "Contradictory employer evidence", action
        if verdict in ("review", "employer_only"):
            primary.append(i)
    if not primary:
        return level, why, action
    direct = [asdict(sources[i - 1]) for i in primary]
    check = ask(
        c,
        Check,
        "Read a team card for one banker. Identify the job title next to the subject's name, on either side. For example 'Director Ria Das Ria has 9 years of experience' yields title 'Director' and quote 'Director Ria Das'. Return the exact title and short verbatim quote including the name. Explain the choice in reason. Never infer a job from a prior position.",
        {"subject": c["name"], "employer_pages": [p["text"] for p in direct]},
    )
    event["audit"] = check.model_dump()
    event["primary_sources"] = primary
    claim = action.model_copy(update={"sources": primary[:5]})
    if not (contains(check.quote, c["name"]) and contains(check.quote, check.title)):
        return "employer_only", "Second extraction did not reproduce the title", claim
    if not any(contains(p["text"], check.quote) for p in direct):
        options = {
            str(i): sources[i - 1].text
            for i in primary
            if check.title in sources[i - 1].text
            and grade(
                c,
                sources,
                claim.model_copy(update={"sources": [i], "title": check.title}),
            )[0]
            == "review"
        }
        if options:
            choice = ask(
                c,
                PassageChoice,
                "Choose a passage ID only if it lists the exact complete current title for this person. Reject partial titles, prior jobs and adjacent people's roles. Use 0 if uncertain.",
                {"name": c["name"], "title": check.title, "passages": options},
            )
            event["selection"] = choice.model_dump()
            if str(choice.source) in options:
                event["copied_quote"] = check.quote
                event["audit"]["quote"] = options[str(choice.source)]
                claim = claim.model_copy(update={"sources": [choice.source]})
            else:
                return "employer_only", "No supporting passage selected", claim
        else:
            return "employer_only", "No exact employer passage", claim
    independent = claim.model_copy(update={"title": check.title})
    verified, reason = grade(c, sources, independent)
    if norm(check.title) != norm(action.title) and action.title:
        return "conflict", "Two extractions disagree on title", claim
    return verified, reason, independent


def reconsider(ask, case, action, seen, checked):
    """A new employer's team page may have no mention of the old employer."""
    for i in sorted(seen - checked):
        source = case.sources[i - 1]
        checked.add(i)
        if source.kind != "page" or rank(source.url, case.c["name"]) > 1:
            continue
        if owns(source.url, action.employer) or owns(source.url, case.c["firm"]):
            continue
        possible = ask(
            case.c,
            Decision,
            "Assess this other team page independently. Is it a plausible current job for the named banker? "
            "Use finish. For a plausible match cite only the provided evidence ID, identify the current "
            "publisher from the URL and copy the exact role. If unrelated leave all facts empty.",
            {"name": case.c["name"], "id": i, "url": source.url, "text": source.text},
        )
        if (
            possible.sources == [i]
            and owns(source.url, possible.employer)
            and contains(source.text, possible.title)
        ):
            return possible
    return None


def run(case, ask):
    c = case.c
    ledger = case.ledger
    start = ledger.spent(c["id"])
    initial = ask.calls
    # Warm evidence is free to read. Never require the model to buy it again.
    for url in routes(case):
        if url in case.pages:
            case.open(url)
    seen = set()
    checked = set()
    blocked = set()
    feedback = ""
    best = None
    tier = [
        "unresolved",
        "lead",
        "corroboration_lead",
        "employer_only",
        "conflict",
        "review",
    ]
    offset = 0
    while True:
        evidence = cards(case)
        urls = routes(case)
        shown = evidence[offset : offset + 8]
        available = urls[offset : offset + 8]
        state = {
            "name": c["name"],
            "recorded_firm": c["firm"],
            "remaining_paid": ledger.remaining_paid(c["id"]),
            "pages": {str(i): [u, case.routes[u]] for i, u in enumerate(available, 1)},
            "evidence": {str(i): [s.kind, s.url, s.text[:900]] for i, s in shown},
            "more": max(len(evidence), len(urls)) > offset + 8,
            "tried": list(case.queries)[-8:],
            "recent": case.trace[-3:],
            "feedback": feedback,
        }
        action = ask(c, Decision, MISSION, state)
        cited = set(action.sources)
        valid = cited.issubset(seen | {i for i, _ in shown})
        seen.update(i for i, _ in shown)
        level, why = (
            grade(c, case.sources, action)
            if valid
            else ("unresolved", "unseen citation")
        )
        event = action.model_dump()
        if level in ("unresolved", "lead") and action.action in ("finish", "search"):
            alternative = reconsider(ask, case, action, seen, checked)
            if alternative:
                alt_level, alt_reason = grade(c, case.sources, alternative)
                event["alternative"] = alternative.model_dump()
                if tier.index(alt_level) > tier.index(level):
                    level, why = alt_level, alt_reason
                    action = alternative.model_copy(
                        update={
                            "action": action.action,
                            "query": action.query,
                            "reason": action.reason,
                        }
                    )
                    cited = set(action.sources)
        event.update(level=level, validation=why)
        case.trace.append(event)
        level, why, action = verify(
            ask, c, case.sources, action, level, why, event, seen
        )
        if (
            best
            and best["status"] == "review"
            and level == "review"
            and (best["employer"], best["title"]) != (action.employer, action.title)
        ):
            level, why = "conflict", "Direct listings disagree"
        event["result"] = level
        if (
            best is None
            or level == "conflict"
            or (
                best["status"] != "conflict"
                and tier.index(level) > tier.index(best["status"])
            )
        ):
            best = {
                "status": level,
                "employer": action.employer if level != "unresolved" else "",
                "title": action.title
                if level not in ("unresolved", "conflict", "employer_only")
                else "",
                "sources": action.sources if level != "unresolved" else [],
                "basis": why,
            }
        if best["title"] and not any(
            contains(case.sources[i - 1].text, best["title"]) for i in best["sources"]
        ):
            best["title"] = ""
        if level == "review" and action.action == "search":
            stop = "supported without more spending"
            break
        if action.action == "finish":
            if level not in ("review", "conflict") and state["more"]:
                offset += 8
                feedback = "Review the remaining evidence before stopping."
                continue
            stop = "agent finished"
            break
        if action.action == "more" and state["more"]:
            offset += 8
            continue
        if action.action == "read" and 1 <= action.page <= len(available):
            case.open(available[action.page - 1])
            offset = 0
            feedback = ""
            continue
        if action.action == "search":
            if state["more"] and not urls and ledger.remaining_paid(c["id"]):
                offset += 8
                feedback = "Use the remaining saved evidence before spending. Preserve any stronger finding."
                continue
            try:
                query = case.query(action.query)
            except ValueError as exc:
                feedback = str(exc)
            else:
                event["query"] = query
                if not ledger.remaining_paid(c["id"]):
                    if urls:
                        feedback = (
                            "No paid allowance. Choose a remaining page or finish."
                        )
                        if feedback not in blocked:
                            blocked.add(feedback)
                            offset = 0
                            continue
                    stop = "offline" if not ledger.live else "paid cap"
                    break
                if urls and "unread" not in blocked:
                    blocked.add("unread")
                    feedback = "Consider available pages before buying a search. Explain any decision to skip them."
                    offset = 0
                    continue
                case.used.add(key(query))
                approval = ask(
                    c,
                    Approval,
                    "Approve only a materially new professional query with a specific evidence gap. Reject cosmetic repeats and queries already answered by available pages.",
                    {
                        "name": c["name"],
                        "query": query,
                        "gap": action.reason,
                        "previous": list(case.queries),
                        "unread": urls[:8],
                    },
                )
                event["approval"] = approval.model_dump()
                if approval.worthwhile:
                    hits = ledger.search(c["id"], query)
                    stamp = time.time()
                    case.queries[query] = (stamp, hits)
                    case.add_hits(hits, stamp)
                    event["hits"] = len(hits)
                    blocked.discard("unread")
                    offset = 0
                    feedback = ""
                    continue
                feedback = approval.reason
        else:
            feedback = (
                "Unavailable action. Select a remaining page, a new query, or finish."
            )
        # A new page, evidence window or funded search is progress. Repeated refusals are not.
        marker = (len(case.opened), len(case.sources), offset, ledger.spent(c["id"]))
        if marker in blocked:
            stop = "no progress"
            break
        blocked.add(marker)
    return {
        "contact": c,
        **best,
        "stop": stop,
        "trace": case.trace,
        "evidence": [asdict(s) for s in case.sources],
        "model_calls": ask.calls - initial,
        "paid": ledger.spent(c["id"]) - start,
        "automatic_update": False,
    }
