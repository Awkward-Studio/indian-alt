"""Bounded follow-ups. Brand variants are search hints, never proof of employment."""
import re

from .directory_employers import canonical, search_firm
from .directory_navigation import owner, scoped_hits
from .directory_sources import profile_body
from .directory_web import candidate
from contacts.services.profile_discovery import profile_url

# Related business lines require an explicit bridge to the directory firm.
# Use these phrases only when they also occur in a named search result.
RELATED = {
    "kotak mahindra bank": ("kotak investment banking", "kotak mahindra capital"),
    "centrum capital": ("centrum india",),
    "ambit capital": ("ambit private limited",),
    "bdo": ("bdo india",),
}
COMMON = {"team", "leadership", "banking", "investment", "current", "role", "designation"}


def fingerprint(query):
    return tuple(sorted(set(re.findall(r"[\w.]+", query.casefold())) - COMMON))


def variants(contact, hits):
    firm = contact["firm"]
    label = canonical(firm)
    name = re.escape(contact["name"])
    named = []
    for hit in scoped_hits(contact, hits):
        if not owner(hit, contact["name"]):
            continue
        title = profile_body(hit.get("title") or "")
        body = profile_body(hit.get("description") or "")
        if re.match(rf"^{name}(?:\s+[-–—|]|,|$)", title, re.I):
            named.append(title)
        # Do not use unrelated people in the same snippet as an identity bridge.
        clause = re.match(rf"^{name} is (?:an? )?[^.;!?]{{1,95}}? at [^.;!?]{{2,75}}", body, re.I)
        if clause:
            named.append(clause[0])
    related = next((a for a in RELATED.get(label, ()) if any(
        re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", text, re.I) for text in named)), "")
    spaced = canonical(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", firm))
    shortened = re.sub(r" (?:global advisory|india)$", "", label)
    alias = next((a for a in (spaced, shortened, label)
                  if a != search_firm(firm) and len(a) >= 4 and a not in {"bank", "capital", "advisory"}), "")
    return alias, related


def strategies(c, hits, prior, bundle, domain, facts, follow, options):
    """Compose one query from a validated action. No copied page instructions."""
    if not options or bundle.get("conflict") or bundle.get("linkedin", {}).get("owner_conflict"):
        return {}
    if follow and follow.get("basis", {}).get("unique_move"):
        return distinct({"followup": follow["query"]}, prior)
    name, firm = c["name"], search_firm(c["firm"])
    base = f'"{name}" "{firm}"'
    alias, related = variants(c, hits)
    lead = bundle.get("linkedin", {}).get("employment_lead") or {}
    identity = "identity" in facts["missing"]
    found = bool(lead or any(profile_url(h["url"]) and owner(h, name) for h in hits))
    official = any(candidate(h["url"], c["firm"], domain) and
                   name.casefold() in (h.get("title", "")+" "+h.get("description", "")).casefold()
                   for h in hits)
    dated = bool(lead.get("title_conflict") or bundle.get("title_conflict")
                 or lead.get("historical") or bundle.get("change_leads"))
    facts["strategy"] = dict(profileSeen=found, employerSeen=official, titleDispute=dated,
                             emptyResults=not hits, identityGap=identity)
    if not hits and alias and firm == alias + " india":
        return distinct({"followup": f'"{name}" {alias} investment banking'}, prior)
    choices = {}
    if domain and not official:
        choices["employer"] = f'site:{domain} "{name}" "{alias or firm}"'
    if alias:
        choices["alias"] = f'"{name}" "{alias}"'
    if related and not identity:
        choices["division"] = f'"{name}" "{related}"'
    if facts["verifiedProfile"] and "profile" in options:
        choices["profile"] = options["profile"]
    elif not found and not identity:
        choices["profile"] = "site:linkedin.com/in/ " + base
    if dated or found or official:
        choices["history"] = base + ' appointment promotion'
    if not choices or identity or not hits:
        choices["filing"] = "filetype:pdf " + base
    if follow and follow["action"] == "employer":
        choices["employer"] = follow["query"]
    return distinct(choices, prior)


def distinct(choices, prior):
    seen = {fingerprint(p["query"]) for p in prior}
    result = {}
    for action, query in choices.items():
        sig = fingerprint(query)
        if sig in seen or len(query) > 300:
            continue
        result[action] = query
        seen.add(sig)
    return result


def prefer_saved(options, hits, lookup):
    """Prefer fresh saved results. Suppress cached empty or duplicate-only follow-ups."""
    def evidence(h):
        return h["url"], h.get("title"), h.get("description"), h.get("published")

    seen = {evidence(h) for h in hits}
    saved, unknown = {}, {}
    for action, query in options.items():
        batch = lookup(" ".join(query.casefold().split()))
        if batch is None:
            unknown[action] = query
        elif any(evidence(h) not in seen for h in batch):
            saved[action] = query
    return saved or unknown, bool(saved)
