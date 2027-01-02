"""Resolve a contact against scoped employer evidence and attributed public leads.

A publisher count describes provenance, not the probability that a match is true.
Only the employer or recorded profile can anchor a cross-site identity.
"""
import re
from urllib.parse import urlsplit

from contacts.services.profile_discovery import profile_url, words
from .banker_research import clean
from .directory_discovery import AGGREGATORS, mentions
from .directory_employers import canonical, known_domain
from .directory_sources import attach_profiles, profile_body
from .directory_web import candidate, public_url, rank


def publisher(url):
    labels = (urlsplit(url).hostname or "").split(".")
    # Collapse subdomains. Treat common country-code namespaces conservatively.
    size = 3 if len(labels[-1]) == 2 and labels[-2:-1] in (
        ["co"], ["com"], ["org"], ["ac"], ["edu"], ["net"], ["gov"]) else 2
    return ".".join(labels[-size:])


def relationship(text, name, firm, profile=False):
    """Require an explicit relationship, never document-wide co-occurrence."""
    person = re.escape(name)
    company = r"\s+".join(map(re.escape, canonical(firm).split()))
    if not company or not mentions(text, name):
        return None
    employer = rf"{company}(?!\w)"
    if re.search(rf"(?<!\w){person}\s+(?:formerly|previously|left|was|worked at)\b[^.!?]{{0,65}}{employer}", text, re.I):
        return "historical"
    # Restrict the gap between the subject and employer. A second person's
    # name, clause or unrelated position must not supply the relationship.
    role = (r"(?:(?:senior|executive|investment|banking|managing|vice|assistant|chief|"
            r"financial|associate|corporate|equity|capital|markets|and|&|finance|co-?)\s+){0,5}"
            r"(?:partner|director|president|analyst|associate|principal|manager|"
            r"officer|founder|CEO|banker|advisor|adviser|consultant)")
    direct = (rf"(?<!\w){person}(?!\w)(?:,? (?:CFA|CA|MBA))?[,\s–—:-]+"
              rf"(?:(?:is|serves as) (?:an? )?)?(?:{role}\s*(?:,|at|with|of|@)\s*|"
              rf"works (?:at|for) ){employer}")
    if re.search(direct, text, re.I):
        return "affiliation"
    if profile and re.match(rf"{person}(?:\s*[-–—|,]|$)", text, re.I):
        if re.search(rf"\bexperience\s*:\s*{employer}", text, re.I):
            return "experience"
    return None


LEVELS = {
    "avp": ("assistant vice president", "associate vice president", "avp"),
    "vp": ("vice president", "vp"),
    "svp": ("senior vice president", "svp"),
    "md": ("managing director", "md"),
    "director": ("director",),
    "associate": ("associate",),
    "analyst": ("analyst",),
    "partner": ("partner",),
}


def title_level(title):
    text = " ".join(words(title))
    for level, aliases in LEVELS.items():
        if any(text == a or text.startswith(a+" ") for a in aliases):
            return level
    return None


def role_statement(text, name, firm, biography):
    """Read only explicit present-tense titles at the recorded employer."""
    subject = re.escape(name)
    if biography:
        subject = rf"(?:{subject}|he|she|they)"
    match = re.search(rf"(?<!\w){subject}(?: (?:is|are)(?: also)?(?: an?)?|[,–:-]) "
                      rf"([a-z ]{{2,35}}?) (?:at|with) {re.escape(canonical(firm))}(?!\w)", text, re.I)
    if match and title_level(match[1]):
        return match[1], match[0]
    return None


def resolve(name, firm, recorded, bundle, hits):
    recorded = profile_url(recorded)
    links = {profile_url(u) for u in bundle.get("links", [])} - {None}
    anchors = links | ({recorded} if recorded else set())
    domain = known_domain(firm)
    evidence = {}
    profiles = set()
    mismatches = set()
    copies = set()
    conflicting_roles = []
    attach_profiles(bundle, name, firm, recorded, hits)
    levels = {title_level(t) for t in bundle["fields"]["title"].values()} - {None}
    primary = set()
    for field, candidates in bundle["fields"].items():
        for url in candidates:
            if not candidate(url, firm, domain):
                evidence.setdefault(url, dict(url=url, basis="supplemental evidence", fields=[]))["fields"].append(field)
            else:
                primary.add(url)
                evidence.setdefault(url, dict(url=url, basis="employer page", fields=[]))["fields"].append(field)

    def add(url, text, basis):
        if url in evidence:
            return
        key = tuple(words(text))
        if key in copies and not profile_url(url):
            return
        copies.add(key)
        evidence[url] = dict(url=url, basis=basis)

    for hit in hits:
        url = public_url(hit.get("url") or "")
        if not url or publisher(url) in AGGREGATORS:
            continue
        if urlsplit(url).path == "/watch":
            continue
        profile = profile_url(url)
        if publisher(url) == "linkedin.com" and not profile:
            continue
        if re.search(r"/(?:portfolio|deals|posts|jobs|transactions|investments)(?:/|$)", urlsplit(url).path, re.I):
            continue
        title = clean(hit.get("title") or "")
        body = clean(hit.get("content") or hit.get("description") or "")
        if profile:
            body = profile_body(body)
        text = " ".join((title+" "+body).split())
        if levels and not profile and mentions(title, name) and rank(url, name) == 0:
            claim = role_statement(text, name, firm, True)
            if claim and title_level(claim[0]) not in levels:
                record = dict(url=url, title=claim[0], excerpt=claim[1])
                if record not in conflicting_roles:
                    conflicting_roles.append(record)
                add(url, text, "conflicting title")
        if profile:
            if not re.match(re.escape(name) + r"(?:\s*[-–—|,]|$)", title, re.I):
                if profile in anchors and title and not mentions(title, name):
                    mismatches.add(profile)
                continue
            if profile in anchors:
                add(profile, text, "matching profile URL")
                continue
        basis = relationship(text, name, firm, bool(profile))
        if not basis:
            continue
        if profile and basis != "historical":
            profiles.add(profile)
        add(profile or url, text, basis)
    for doc in bundle.get("documents", {}).get("evidence", []):
        if doc["basis"] in ("affiliation", "historical"):
            add(doc["url"], doc["excerpt"], doc["basis"])
    for lead in bundle.get("related", []):
        if publisher(lead["url"]) in AGGREGATORS:
            continue
        basis = relationship(lead["excerpt"], name, firm)
        if basis:
            add(lead["url"], lead["excerpt"], basis)

    if conflicting_roles:
        bundle["title_conflict"] = True
        bundle["title_review"] = dict(employer=bundle["fields"]["title"], alternatives=conflicting_roles)
        bundle["fields"]["title"] = {}
    if recorded and recorded in links:
        add(recorded, recorded, "matching profile URL")
    if len(anchors) > 1 or bundle.get("conflict"):
        status = "profile conflict"
    elif mismatches or bundle["linkedin"]["owner_conflict"] or (not anchors and len(profiles) > 1):
        status = "ambiguous identity"
    elif any(e["basis"] == "matching profile URL" for e in evidence.values()):
        status = "profile linked"
    elif primary:
        status = "employer supported"
    else:
        status = "unresolved"
    support = {publisher(u) for u,e in evidence.items() if e["basis"] not in ("experience","historical","conflicting title","supplemental evidence")}
    if status == "employer supported" and len(support) >= 2:
        status = "affiliation corroborated"
    if status == "unresolved" and len(support) >= 2:
        status = "multi-source lead"
    blocked = status in ("profile conflict","ambiguous identity")
    if blocked:
        bundle["linkedin"].pop("employment_lead", None)
        bundle["linkedin"].update(candidate=None, ambiguous=True)
        bundle["conflict"] = True
        bundle["fields"] = {"title": {}, "education": {}}
    bundle["identity"] = dict(status=status, publishers=sorted(support), sources=list(evidence.values()),
                              excluded_profiles=sorted(profiles-anchors) if anchors else [],
                              conflicting_profiles=sorted(mismatches | (profiles if blocked else set())),
                              verified=bool(primary and links and status == "profile linked"))
    return bundle
