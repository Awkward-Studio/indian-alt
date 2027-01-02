"""Retain search evidence separately from the verified field passages."""
import json
import re
from urllib.parse import urlsplit

from .banker_research import clean as strip_html
from .directory_employers import canonical, known_domain
from .directory_web import candidate, public_url

ROLE = re.compile(r"\b(?:partner|founder|director|associate|vice president|analyst|principal|CEO|head of|MBA|graduated|university)\b", re.I)
AGGREGATORS = {"rocketreach.co", "zoominfo.com", "apollo.io", "signalhire.com",
               "contactout.com", "lusha.com", "theorg.com", "me.sh"}


def mentions(text, phrase):
    return bool(phrase and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text, re.I))


def classify(name, firm, hits):
    """Deduplicate by page. Repeated engines and queries never count as corroboration."""
    domain = known_domain(firm)
    named = set()
    leads = {}
    for hit in hits:
        raw = hit.get("url")
        if not isinstance(raw, str):
            continue
        employer = candidate(raw, firm, domain)
        url = employer or public_url(raw)
        if not url:
            continue
        host = urlsplit(url).hostname
        if any(host == d or host.endswith("."+d) for d in AGGREGATORS):
            continue
        path = urlsplit(url).path
        if (host == "linkedin.com" or host.endswith(".linkedin.com")) and not path.startswith("/in/"):
            continue
        if path == "/watch" or re.search(r"/(?:portfolio|investments|deals|transactions)(?:/|$)",path,re.I):
            continue
        title = strip_html(hit.get("title") or "")
        snippet = strip_html(hit.get("content") or hit.get("description") or "")
        text = re.sub(r"\S*@\S*|https?://\S+|\+?\d[\d ()-]{7,}\d", "", title+" "+snippet)
        if not mentions(text, name):
            continue
        if employer:
            named.add(url)
        if not ROLE.search(text) or not mentions(text, canonical(firm)):
            continue
        # Keep only the local claim window, not an unrelated person's bio.
        start = text.casefold().find(name.casefold())
        begin = max(0, start-90)
        if begin:
            begin = text.find(" ",begin,start)+1 or start
        excerpt = text[begin:start+240].strip()
        if not mentions(excerpt, canonical(firm)) or not ROLE.search(excerpt):
            continue
        label = "Employer snippet" if employer else "Third-party snippet"
        leads.setdefault(url, dict(url=url, excerpt=excerpt, kind=label,
                                  confidence="employer mention" if employer else "unverified"))
    return named, list(leads.values())


def cached_hits(store, queries):
    hits = []
    missing = []
    for q in queries:
        entry = store.get("search", " ".join(q.split()), float("inf"))
        if entry:
            hits.extend(json.loads(entry[2]).get("results", []))
        else:
            missing.append(q)
    return hits, missing
