"""Locate profiles before attempting any title extraction."""

import re
from dataclasses import asdict
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from contacts.services.profile_discovery import profile_url

from ..directory_web import rank
from .agent import Approval, routes
from .evidence import directed, firm, norm, owns
from .research import key


class Step(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["read", "search", "finish"]
    page: int
    query: str = Field(max_length=150)
    reason: str = Field(max_length=400)


TASK = """Locate a public professional profile for the banker. The recorded firm may be a previous employer.
Choose search to find their biography using a concise original query containing their quoted full name and a short employer brand or industry. Omit legal suffixes, CRM annotations and long company descriptions. Use read to open a promising numbered page, including a new employer biography. Prefer an individual profile, then team pages. A snippet is a lead. Seek an actual page with the name and firm. Use finish if no useful route remains. Do not research private details or extract titles. For unused fields give 0 or an empty string."""


def offered_pages(case):
    """Keep direct biographies while dropping navigation on third-party sites."""
    named = {
        s.url
        for s in case.sources
        if s.kind == "snippet" and directed(s, case.c["name"])
    }

    def priority(url):
        # A similar host suggests where to look, never proof of ownership.
        brand = firm(case.c["firm"]).split()
        host = urlsplit(url).hostname.removeprefix("www.").split(".")[0]
        possible = bool(brand and len(brand[0]) >= 5 and host.startswith(brand[0]))
        return (
            url not in case.pages,
            url not in named,
            not owns(url, case.c["firm"]),
            not possible,
            rank(url, case.c["name"]),
        )

    return sorted(
        [
            url
            for url in routes(case)
            if url in named
            or owns(url, case.c["firm"])
            or case.routes[url] == "Recorded employer"
            or rank(url, case.c["name"]) == 0
            or (
                rank(url, case.c["name"]) == 1
                and case.routes[url] != "Employer site link"
            )
        ],
        key=priority,
    )[:10]


def employer_hints(label):
    """Alternate search labels, never authority for attributing an employer page."""
    base = firm(re.sub(r"\s*\([^()]*\)\s*$", "", label))
    shortened = base.removesuffix(" global advisory")
    result = {base, shortened}
    # A business line or group need not be the same legal entity.
    if base == "kotak mahindra bank":
        result.add("kotak investment banking")
    first, _, rest = base.partition(" ")
    if (
        len(first) >= 5
        and first
        not in {"india", "state", "capital", "national", "credit", "union", "global"}
        and rest in {"capital", "corporate services", "securities", "advisors"}
    ):
        result.update({first + " group", first + " india"})
    if base == "rothschild":
        result.add("rothschild co")
    if base == "unitus":
        result.add("unitus capital")
    return sorted(result - {"", firm(label)})


def _headline(source, name):
    """Keep the subject's profile headline and labelled experience, not widgets."""
    title = re.split(
        r"\b(?:people also viewed|others named|similar profiles|related profiles|people you may know)\b",
        source.text,
        flags=re.IGNORECASE,
        maxsplit=1,
    )[0]
    parts = re.split(r"\s+[-–—|]\s+|,\s*|\s+·\s+", title, maxsplit=1)
    if norm(parts[0]) != norm(name):
        return ""
    headline = re.split(r"\s*\|\s*LinkedIn\b", title, flags=re.IGNORECASE, maxsplit=1)[
        0
    ]
    experience = re.findall(
        r"(?:^|[·•]|LinkedIn)\s*Experience:\s*([^·•|…]{1,90})", title, re.IGNORECASE
    )
    return " | ".join([headline, *experience])


def _linked(text, labels):
    # Do not conflate e.g. "Elm Capital Partners" with "Elm Capital".
    for segment in re.split(r"\s+[-–—]\s+|\||\bat\b|@", text, flags=re.IGNORECASE):
        segment = re.split(r"\b1 billion members\b", segment, flags=re.IGNORECASE)[0]
        segment = re.sub(r"\s+\([A-Z]{2,6}\)$", "", segment.strip())
        if not segment or "…" in segment or "..." in segment:
            continue
        observed = firm(segment)
        if any(
            observed in {label, label + " india", label + " in india"}
            for label in labels
            if label
        ):
            return True
    return False


def shared_profile_ids(cases):
    """Find IDs assigned to multiple contacts. Country subdomains are equivalent."""
    owners = {}
    for case in cases:
        matched, _ = profile_match(case)
        links = {profile_url(case.c.get("profile"))}
        if matched:
            links.add(profile_url(case.sources[matched - 1].url))
        for link in links - {None}:
            owners.setdefault(link, set()).add(case.c["id"])
    return {link for link, people in owners.items() if len(people) > 1}


def profile_match(case, shared=()):
    """Resolve a unique, employer-linked profile. Never pick by search order."""
    c = case.c
    anchored = profile_url(c.get("profile"))
    candidates, disputed = {}, set()
    alternate = False
    labels = [firm(c["firm"]), *employer_hints(c["firm"])]
    for i, s in enumerate(case.sources, 1):
        link = profile_url(s.url)
        if not link:
            continue
        text = _headline(s, c["name"])
        if not text:
            disputed.add(link)
            continue
        if anchored and anchored != link:
            if _linked(text, labels):
                alternate = True
            continue
        if link in shared:
            disputed.add(link)
        if anchored == link or _linked(text, labels):
            candidates.setdefault(link, i)
    if len(candidates) != 1 or disputed.intersection(candidates):
        return None, bool(candidates or alternate or anchored in disputed)
    return next(iter(candidates.values())), False


def _match(c, s, labels):
    """Return only the evidence actually attributable to this subject."""
    name = c["name"]
    if not directed(s, name):
        return None
    profile = profile_url(s.url)
    text = _headline(s, name) if profile else s.text
    if not text:
        return None
    if re.search(
        r"/(?:tag|tags|scorecard|sports)/", urlsplit(s.url).path, re.IGNORECASE
    ):
        return "name_only"
    if owns(s.url, c["firm"]):
        if s.kind == "page":
            return "employer_page"
        return "snippet_lead" if s.kind == "snippet" else "linked_page"
    person = re.escape(norm(name))
    # A quote attributed to the journalist is not a job at the subject company.
    if re.search(rf"\b(?:tells?|by) {person} (?:of|for|from) ", norm(text)):
        return "name_only"
    if profile:
        return (
            "snippet_lead" if _linked(text, [firm(c["firm"]), *labels]) else "name_only"
        )
    # A related business can share the whole recorded brand as a prefix.
    suffix = r"(?! (?:finvest|partners|ventures|securities|wealth|holdings|capital)\b)"
    recorded = firm(c["firm"])
    if recorded and re.search(rf"\b{re.escape(recorded)}\b{suffix}", norm(text)):
        return "snippet_lead" if s.kind == "snippet" else "linked_page"
    for label in labels:
        employer = re.escape(label)
        for clause in re.split(r"[.!?;|…•]", text):
            if re.search(
                rf"\b(?:ex {employer} {person}|{person} "
                rf"(?:(?:is|was|works|worked) .{{0,90}}?)?(?:at|with|for) {employer}{suffix})\b",
                norm(clause),
            ):
                return "snippet_lead"
    return "name_only"


def assess(case):
    ranked = {
        k: [] for k in ("name_only", "snippet_lead", "linked_page", "employer_page")
    }
    labels = employer_hints(case.c["firm"])
    profile, ambiguous = profile_match(case)
    for i, s in enumerate(case.sources, 1):
        level = _match(case.c, s, labels)
        if level is None:
            continue
        if (
            profile_url(s.url)
            and level == "snippet_lead"
            and (ambiguous or i != profile)
        ):
            level = "name_only"
        ranked[level].append(i)
    if profile in ranked["snippet_lead"]:
        ranked["snippet_lead"].remove(profile)
        ranked["snippet_lead"].insert(0, profile)
    return next(((k, v) for k, v in reversed(ranked.items()) if v), ("unresolved", []))


def discover(case, ask):
    c, ledger = case.c, case.ledger
    initial, start = ask.calls, ledger.spent(c["id"])
    feedback = ""
    failed = 0
    while True:
        level, ids = assess(case)
        if level == "employer_page":
            stop = "recorded employer page found"
            break
        pages = offered_pages(case)
        budget = ledger.remaining_paid(c["id"])
        if not pages and not budget:
            stop = "no remaining pages or budget"
            break
        if failed >= 2:
            stop = "no progress"
            break
        state = {
            "name": c["name"],
            "recorded_firm": c["firm"],
            "search_hints_only": employer_hints(c["firm"]),
            "searches_left": budget,
            "pages": {str(i): [u, case.routes[u]] for i, u in enumerate(pages, 1)},
            "evidence_level": level,
            "passages": [case.sources[i - 1].text[:280] for i in ids[:3]],
            "queries": list(case.queries),
            "feedback": feedback,
            "recent": case.trace[-2:],
        }
        step = ask(c, Step, TASK, state)
        event = step.model_dump()
        event["action"] = "plan_" + step.action
        case.trace.append(event)
        if (
            step.action == "finish"
            and level != "linked_page"
            and 1 <= step.page <= len(pages)
        ):
            event["result"] = "Check selected page before finishing"
            case.open(pages[step.page - 1])
            feedback = "Selected page checked. Assess actual passages before finishing."
            failed = 0
            continue
        if step.action == "finish" and (level == "linked_page" or failed):
            stop = "agent finished"
            break
        if step.action == "read" and 1 <= step.page <= len(pages):
            url = pages[step.page - 1]
            event["url"] = url
            previous = len(case.sources)
            case.open(url)
            feedback = (
                "New named passage"
                if len(case.sources) > previous
                else "No named passage on this page. Try a different route."
            )
            failed = 0
            continue
        if step.action == "search" and budget:
            try:
                q = case.query(step.query)
            except ValueError as exc:
                feedback = str(exc)
            else:
                event["query"] = q
                choice = ask(
                    c,
                    Approval,
                    "Approve only a relevant new professional profile search for this banker. Reject private information, unrelated people or repeats.",
                    {
                        "name": c["name"],
                        "firm": c["firm"],
                        "query": q,
                        "previous": list(case.queries),
                        "gap": step.reason,
                    },
                )
                event["approval"] = choice.model_dump()
                case.used.add(key(q))
                if choice.worthwhile:
                    hits = ledger.search(c["id"], q)
                    stamp = ledger.db.execute(
                        "SELECT started FROM steps WHERE person=? AND kind='search' AND key=?",
                        (c["id"], q),
                    ).fetchone()[0]
                    case.queries[q] = (stamp, hits)
                    case.add_hits(hits, stamp)
                    event["hits"] = len(hits)
                    feedback = (
                        "Select the strongest accessible page to verify the match."
                    )
                    failed = 0
                    continue
                feedback = choice.reason
        else:
            feedback = "Choose a valid page number or search if budget remains. Finish if no relevant option remains."
        event["result"] = feedback
        failed += 1
    profile, ambiguous = profile_match(case)
    return {
        "contact": c,
        "profile_source": profile,
        "profile_ambiguous": ambiguous,
        "status": level,
        "sources": ids,
        "basis": "Discovery only. Check identity, context and dates manually.",
        "employer": "",
        "title": "",
        "stop": stop,
        "trace": case.trace,
        "evidence": [asdict(s) for s in case.sources],
        "model_calls": ask.calls - initial,
        "paid": ledger.spent(c["id"]) - start,
        "automatic_update": False,
    }
