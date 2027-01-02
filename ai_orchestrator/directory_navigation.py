"""Bounded employer navigation. Search excerpts are discovery hints only."""
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from contacts.services.profile_discovery import profile_url, words
from .directory_discovery import AGGREGATORS
from .directory_employers import ENTRY, canonical, employer_site
from .directory_identity import publisher
from .directory_team import TEAM_PATH, firm_match, firm_pattern
from .directory_web import public_url, read_public


def owner(hit, name):
    """A related-person widget on another profile cannot supply a role."""
    if publisher(hit["url"]) != "linkedin.com":
        return True
    return bool(profile_url(hit["url"]) and
                re.match(rf"^{re.escape(name)}(?:\s+[-–—|]|,|$)", hit["title"], re.I))


def scoped_hits(contact, hits, anchor=None):
    """Preserve company posts, but quarantine mismatched or disputed profile owners."""
    anchors = {profile_url(contact.get("profile")), profile_url(anchor)} - {None}
    disputed = {profile_url(h["url"]) for h in hits if h.get("title") and not owner(h, contact["name"])}
    for hit in hits:
        link = profile_url(hit["url"])
        if link and (link in disputed or (anchors and anchors != {link})):
            continue
        yield hit


def linked_move(contact, hits):
    """Require a unique profile with the bank and an explicit prior role on a second site."""
    name, firm = contact["name"], contact["firm"]
    choices = {}
    for h in hits:
        url = profile_url(h["url"])
        if not url or not owner(h, name) or not firm_match(h.get("description", ""), firm):
            continue
        match = re.fullmatch(rf"{re.escape(name)}\s+[-–—]\s+([\w &.'-]{{3,75}})\s*\|\s*LinkedIn", h["title"], re.I)
        if not match:
            continue
        company = match[1].strip()
        if firm_match(company, firm) or not canonical(company):
            continue
        if any(publisher(other["url"]) != "linkedin.com" and public_url(other["url"])
               and other["title"].casefold().startswith(name.casefold()+" ")
               and firm_match(other["title"], company)
               and re.search(rf"{re.escape(name)}\s+[^.!?]{{0,70}}(?:previous roles? at|previously worked (?:at|with)) {firm_pattern(firm)}(?=[.,;]|$)",
                             other.get("description", ""), re.I) for other in hits):
            choices[url, canonical(company)] = dict(employer=company, url=url, profile=url,
                                                    evidence=h["title"]+" "+h["description"][:300])
    if len(choices) != 1:
        return []
    lead = next(iter(choices.values()))
    recorded = profile_url(contact.get("profile"))
    if recorded and recorded != lead["profile"]:
        return []
    if any(profile_url(h["url"]) == lead["profile"] and h["title"] and not owner(h, name) for h in hits):
        return []
    return [lead]


def navigate(store, contact, hits, moves):
    """Follow up to three public links, confined to a single employer host."""
    firms = list(dict.fromkeys(m["employer"] for m in moves))
    if len(firms) > 1:
        return
    firm = firms[0] if firms else contact["firm"]
    urls = []
    for hit in hits:
        url = employer_site(hit["url"], firm)
        if url and publisher(url) not in AGGREGATORS | {"linkedin.com", "facebook.com", "instagram.com"}:
            if TEAM_PATH.search(urlsplit(url).path) or urlsplit(url).path in ("", "/"):
                urls.append(url)
    cache = getattr(store, "team_cache", {})
    if isinstance(cache, dict):
        urls.extend(url for url in cache if employer_site(url, firm))
    entry = ENTRY.get(canonical(firm))
    if entry:
        urls.append(entry)
    if not urls:
        return
    name = contact["name"]
    slug = "-".join(words(name))

    def priority(url):
        path = urlsplit(url).path.lower()
        return (0 if slug in path else 1 if TEAM_PATH.search(path) else 2, url not in cache if isinstance(cache, dict) else True, len(url))

    url = min(urls, key=priority)
    seen = set()
    for _ in range(3):
        seen.add(url)
        state, body = store.page(url, read_public)
        if state != "ok":
            return
        soup = BeautifulSoup(body, "html.parser")
        if any(words(x.get_text(" ", strip=True)) == words(name) for x in soup.select("h1")):
            return
        links = []
        for a in soup.select("a[href]"):
            try:
                target = public_url(urljoin(url, a["href"]))
            except ValueError:
                continue
            if not target or target in seen or urlsplit(target).hostname != urlsplit(url).hostname:
                continue
            path = urlsplit(target).path.lower()
            text = a.get_text(" ", strip=True)
            if slug in path or words(text) == words(name):
                links.append((0, target))
            elif re.fullmatch(r"(?:our |meet (?:our |the )?)?(?:teams?|people|management|leadership|professionals)", text, re.I):
                links.append((1, target))
        if not links:
            return
        url = min(links)[1]
