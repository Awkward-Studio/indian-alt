"""Public professional search results. Never request a LinkedIn page or use a session."""
import re
from html import unescape

from contacts.services.profile_discovery import profile_url, words
from .banker_research import clean
from .directory_discovery import mentions
from .directory_employers import canonical, search_firm


def source_queries(name, firm):
    brand = search_firm(firm) or firm
    target = f'"{name}" "{brand}"'
    return {
        "linkedin": f'site:linkedin.com/in/ {target}',
        "profile variant": f'site:linkedin.com/in/ {target} investment banking',
        "conference": f'{target} speaker biography conference education',
        "document": f'filetype:pdf {target} investment banking',
        "transaction": f'{target} transaction advised acquisition appointment',
    }


def professional_text(raw):
    text = clean(unescape(raw or ""))
    return " ".join(re.sub(r"\S+@\S+|https?://\S+|\+?\d[\d ()-]{7,}\d", " ", text).split())


def firm_match(text, firm):
    """Token boundaries handle &, parentheses and dotted legal suffixes."""
    brand = canonical(firm)
    return bool(brand and mentions(" ".join(words(text)), brand))


# These are profile leads only. Never copy one into a current employer or role field.
_PROFILE_ROLE = (r"(?:(?:senior|assistant|associate|managing|executive|vice|investment|banking) ){0,4}"
                 r"(?:president|director|partner|analyst|associate|manager|banker|VP|SVP|AVP|MD)\b")


def _employer_basis(label, firm):
    """A complete label is stronger than a shared regional brand or a prefix."""
    if "…" in label or "..." in label:
        return ""
    actual, expected = canonical(label), canonical(firm)
    if not actual or not expected:
        return ""
    if actual == expected:
        return "exact"
    if actual in (expected+" india", expected+" in india"):
        return "regional"
    anchor, _, suffix = expected.partition(" ")
    if (suffix in {"capital", "bank", "advisors", "securities"} and len(anchor) >= 5
            and anchor not in {"capital", "credit", "national", "state", "indian", "union", "india"}
            and actual == anchor+" india"):
        return "brand"
    return ""


def profile_body(text):
    """Ignore related-person widgets even when the search result title matches."""
    return re.split(r"\b(?:people also viewed|other similar profiles|similar profiles|"
                    r"people you may know|related profiles)\b", text, maxsplit=1, flags=re.I)[0].strip()


def _employment_lead(name, firm, item, alternatives):
    """Preserve source wording. A regional or group brand is only an identity clue."""
    from .directory_identity import title_level

    fields = item["fields"]
    person = words(name)
    if item["changed_employer_hint"] or len(person) < 2 or any(len(w) < 2 for w in person):
        return None
    matches = []
    contexts = {}
    for headline in fields.get("headline", []):
        if re.search(r"\b(?:ex|former|previously|retired|until|interned)\b", headline, re.I):
            continue
        for segment in map(str.strip, headline.split("|")):
            match = re.fullmatch(rf"({_PROFILE_ROLE})\s+(?:at|@|[-–—])\s+(.+)", segment, re.I)
            employer = match[2] if match else segment
            basis = _employer_basis(employer, firm)
            if not basis:
                continue
            experience = next((v for v in fields.get("experience", []) if _employer_basis(v, firm) == basis), "")
            # Require a second structured field for a firm-only headline.
            if not experience and (not match or basis != "exact"):
                continue
            matches.append((basis, employer, headline, experience))
            if match:
                contexts[segment] = title_level(match[1]) or match[1].casefold()
    if not matches or len({m[0] for m in matches}) > 1:
        return None
    basis, employer, headline, experience = min(matches)
    label = r"[\s.&-]+".join(map(re.escape, canonical(employer).split()))
    for text in item["snippets"]:
        for role in re.finditer(
                rf"(?<!\w){re.escape(name)},\s+({_PROFILE_ROLE})(?:\s+[-–—]\s+Investment Banking)?"
                rf"\s+at\s+{label}(?=$|[,.;]| for\b)", text, re.I):
            contexts[role[0]] = title_level(role[1]) or role[1].casefold()
    historical = any(re.search(rf"\b(?:formerly|previously|ex)[ -]+(?:at )?{label}\b"
                               rf"|\b{label}\b[^.·|]{{0,60}}\d{{4}}\s*[-–—]\s*(?:[a-z]+ )?\d{{4}}",
                               text, re.I) for text in item["snippets"])
    return dict(url=item["url"], employer=employer, basis=basis, headline=headline, experience=experience,
                alternative_profiles=alternatives, historical=historical, role_mentions=sorted(contexts),
                title_conflict=len(set(contexts.values())) > 1, review_only=True)


def linkedin_profiles(name, firm, hits, recorded=None, official=()):
    """Group public snippets by profile URL. Never stitch two people together."""
    anchors = {profile_url(u) for u in [recorded, *official]} - {None}
    grouped = {}
    excluded = set()
    other_owners = set()
    for hit in hits:
        url = profile_url(hit.get("url"))
        if not url:
            continue
        title = professional_text(hit.get("title"))
        body = profile_body(professional_text(hit.get("content") or hit.get("description")))
        parts = re.split(r"\s+[-–—|]\s+|,\s*(?=CFA\b|CA\b|MBA\b|FRM\b)", title, maxsplit=1)
        displayed = words(parts[0]) == words(name)
        explicit = re.search(r"\bView " + re.escape(name) + r"(?:['’]s)? profile\b", body, re.I)
        owner_template = (explicit and re.search(r"\bat\b|@",parts[0],re.I)
                          and re.search(r"[-–|]\s*LinkedIn$",title,re.I))
        if not displayed and not (explicit and url in anchors) and not owner_template:
            # Blank and truncated search titles are missing evidence, not another owner.
            if (len(parts) == 2 and 2 <= len(words(parts[0])) <= 5
                    and not mentions(parts[0], name) and not explicit
                    and re.fullmatch(r"[A-Za-z .’'-]+", parts[0])):
                other_owners.add(url)
            excluded.add(url)
            continue
        item = grouped.setdefault(url,dict(url=url, fields={}, snippets=[], hits=0))
        item["hits"] += 1
        excerpt = (title + " • " + body).strip(" •")
        if excerpt not in item["snippets"]:
            item["snippets"].append(excerpt)
        def keep(field, value):
            value = value.strip(" |·•-")
            if value and len(value) <= 200 and value not in item["fields"].get(field, []):
                item["fields"].setdefault(field, []).append(value)

        if (displayed and len(parts) == 2) or owner_template:
            headline = re.sub(r"\s*[-|–]\s*LinkedIn.*$", "", parts[0] if owner_template else parts[1], flags=re.I)
            keep("headline", headline)
            for segment in re.split(r"\s*\|\s*",headline):
                match = re.fullmatch(r"([^@|]{2,85}?)\s+(?:at|@)\s+(.{2,100})", segment, re.I)
                # Accept a role separated by a dash only for a complete employer match.
                dash = re.fullmatch(r"((?:(?:senior|assistant|associate|managing|vice|investment|banking) )*(?:president|director|partner|analyst|associate|manager|banker)) +[-–—] +(.+)", segment, re.I)
                if dash and canonical(dash[2]) == canonical(firm) and canonical(firm):
                    keep("role and employer", segment)
                if match and not re.search(r"\.\.\.|…|\b(?:former|previously|ex|hiring|student)\b", segment, re.I):
                    keep("role and employer",segment)
            if re.search(r"\b(?:MBA|MSc|BCom|BSc|B\.Com|LLB|CFA|ACA|Chartered Accountant|CA)\b",headline,re.I):
                keep("qualification headline",headline)
        body = re.split(r"\. View .{1,70} profile on LinkedIn", body, maxsplit=1,flags=re.I)[0]
        for m in re.finditer(r"(?:^|[•·|]|\.\.\.)\s*(Experience|Education|Location|Skills)\s*:\s*"
                             r"(.+?)(?=[•·|]|\.\.\.|$)", body, re.I):
            # A terminal ellipsis is evidence of missing content.
            if not body[m.end():].startswith("...") and "…" not in m[2]:
                keep(m[1].lower(), m[2])
    brand = canonical(firm)
    for url,item in grouped.items():
        fields = item["fields"]
        item["firm_mention"] = bool(brand and any(firm_match(x,firm) for x in item["snippets"]))
        explicit_firm = any(firm_match(x,firm) for k in ("role and employer","experience")
                            for x in fields.get(k,[]))
        item["match"] = ("linked" if url in anchors else "different profile" if anchors
                         else "employment signal" if explicit_firm else "firm mentioned" if item["firm_mention"] else "name only")
        item["changed_employer_hint"] = False
        for headline in fields.get("headline", []):
            match = re.search(r"(?:\bat\s+|@\s*)([^|·•]+)", headline, re.I)
            if (match and brand and not firm_match(match[1],firm)
                    and any(firm_match(v,firm) for v in fields.get("experience", []))
                    and not firm_match(headline,firm)):
                item["changed_employer_hint"] = True
    choices = [p for p in grouped.values() if p["match"] in ("linked","employment signal")]
    chosen = choices[0]["url"] if len(choices)==1 and len(anchors)<=1 else None
    owner_conflict = bool(other_owners & (set(grouped) | anchors))
    if owner_conflict:
        chosen = None
    profiles = sorted(grouped.values(), key=lambda p: (p["url"] != chosen, not p["firm_mention"],p["url"]))
    ambiguous = owner_conflict or len(choices)>1 or len(anchors)>1 or (len(grouped)>1 and not chosen)
    result = dict(profiles=profiles, candidate=chosen, owner_conflict=owner_conflict, ambiguous=ambiguous,
                  excluded=len(excluded-set(grouped)), anchors=sorted(anchors))
    if not ambiguous and profiles and (chosen or not anchors):
        lead = _employment_lead(name, firm, profiles[0], len(profiles)-1)
        if lead:
            result["employment_lead"] = lead
    return result


def ranked_sources(name, firm, hits):
    """Rank all hits, including duplicate snippets, with the best personal match first."""
    def order(hit):
        link = profile_url(hit.get("url"))
        title = professional_text(hit.get("title"))
        body = profile_body(professional_text(hit.get("content") or hit.get("description")))
        person = mentions(title,name)
        employer = bool(firm and mentions(title+" "+body,canonical(firm)))
        return (not (link and person), not person, not employer)
    return sorted(hits,key=order)


def attach_profiles(bundle, name, firm, recorded, hits):
    """Make a LinkedIn match the first review item without merging namesakes."""
    result = linkedin_profiles(name,firm,hits,recorded,bundle.get("links",[]))
    bundle["linkedin"] = result
    for item in result["profiles"]:
        if item["url"] != result["candidate"]:
            continue
        if item["changed_employer_hint"]:
            bundle["profile_change_review"] = dict(url=item["url"], headlines=item["fields"]["headline"])
            if bundle["fields"]["title"]:
                bundle["title_conflict"] = True
                bundle["title_review"] = dict(employer=bundle["fields"]["title"], alternatives=[
                    dict(url=item["url"],excerpt=headline) for headline in item["fields"]["headline"]])
                bundle["fields"]["title"] = {}
