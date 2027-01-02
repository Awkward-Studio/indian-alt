"""Verbatim appointment leads. A headline alone never authorizes a directory edit."""

import re

from .attribution import ROLE, subject_text
from .evidence import norm, owns, usable


def appointments(contact, sources):
    name = re.escape(contact["name"])
    firm = re.escape(contact["firm"])
    pattern = re.compile(
        rf"(?:^|[.!?|:]\s+){firm} (?:has )?(?:elevates?|elevated|appoints?|appointed|promotes?|promoted) "
        rf"{name} (?:to|as) (?P<title>(?:Managing Director and )?{ROLE.pattern})(?=$|[.,;|]| (?:In|On|The|With|He|She|Effective)\b)",
        re.IGNORECASE,
    )
    for sid, source in enumerate(sources, 1):
        if not usable(source.url) or not owns(source.url, contact["firm"]):
            continue
        match = pattern.search(subject_text(source.text))
        if match:
            yield {
                "source_id": sid,
                "employer": contact["firm"],
                "title": match["title"],
                "quote": match[0].strip(),
                "relationship": "appointment",
            }


def proposed_claim(case, args):
    from .assessment import _official, register

    own, moves, _ = _official(case.c, case.sources, register(case.c, case.sources))
    scoped = [
        {"source_id": i, "employer": case.c["firm"], "title": card[0], "quote": card[1]}
        for i, s in enumerate(case.sources, 1)
        if (card := scoped_card(case.c, s))
    ]
    for claim in [*appointments(case.c, case.sources), *own, *moves, *scoped]:
        if (
            type(args.get("source_id")) is int
            and claim["source_id"] == args["source_id"]
            and claim["quote"] == args.get("quote")
            and all(
                norm(claim[k]) == norm(args.get(k, "")) for k in ("employer", "title")
            )
        ):
            return {
                **claim,
                "relationship": claim.get(
                    "relationship",
                    "potential_move" if claim.get("bridge") else "listed",
                ),
            }
    return None


def scoped_card(contact, source):
    """Capture bounded compound roles including geographic and sector scope."""
    if not owns(source.url, contact["firm"]) or not usable(source.url):
        return None
    subject = re.escape(contact["name"])
    issuer = re.escape(contact["firm"])
    match = re.search(
        rf"(?:^|(?<=[|;.])\s+){subject}(?:[,|:]?\s+|\s*\|\s*)"
        r"(?P<title>(?:Managing Director|Director|Partner|MD|Vice President)"
        r"(?: (?:and|&|&amp;) (?:Co[- ])?Head(?: of)?|, Co[- ]Head)?"
        r"(?:, | [-–] | of | )"
        r"(?:[\w&;/-]+[ ,]+){0,11}?"
        r"(?:Investment Banking|Digital|Corporate Finance|Capital Markets|Private Equity|Healthcare))"
        rf"(?=$|[.|;]|, {issuer}\b| at {issuer}\b)",
        subject_text(source.text),
        re.IGNORECASE,
    )
    if not match or re.search(
        r"\b(former|previously|retired|joined|left|until|was|at|reports|is|said|and then)\b",
        match["title"],
        re.IGNORECASE,
    ):
        return None
    tail = re.sub(
        r"^(Managing Director|Director|Partner|MD|Vice President)\b",
        "",
        match["title"],
        flags=re.IGNORECASE,
    )
    if re.search(
        r"\b(?:director|vice president|partner|analyst|associate|manager|md|vp|president|svp|avp|founder|officer)\b",
        tail,
        re.IGNORECASE,
    ):
        return None
    return match["title"], match[0].strip()
