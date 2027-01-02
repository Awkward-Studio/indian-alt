"""Review-only facts from bounded employer team cards. Never promote snippets."""
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from contacts.services.education_evidence import education_hold
from contacts.services.profile_discovery import profile_url
from .directory_employers import employer_site, branded, canonical, known_domain, signature
from .directory_extraction import scrub
from .directory_identity import title_level
from .directory_web import candidate, public_url

TEAM_PATH = re.compile(r"(?:^|[/_-])(?:teams?|leadership|management|people|professionals|partners|the_group)(?:[./_-]|$)", re.I)
HEADINGS = "h1,h2,h3,h4,h5,h6"
ROLE = (r"(?:(?:Senior|Associate|Assistant|Managing|Executive|Vice) ){0,3}"
        r"(?:Investment Professional|President|Director|Partner|Principal|Associate|Analyst|Manager|SVP|AVP|VP|MD)\b"
        r"(?:\s*(?:,\s*|\()Investment Banking\)?)?")


def ambiguous(name):
    return len(name.split()) < 2 or any(len(w.strip(".")) < 2 for w in name.split())


def firm_pattern(firm):
    return r"(?<!\w)" + r"[\s&.,-]+".join(map(re.escape, canonical(firm).split())) + r"(?!\w)"


def firm_match(text, firm):
    return bool(canonical(firm) and re.search(firm_pattern(firm), text, re.I))


def team_brand(hit):
    """A matching brand in a team result is a read hint, never identity proof."""
    url = public_url(hit["url"])
    if not url or not TEAM_PATH.search(urlsplit(url).path):
        return ""
    for label in re.split(r"\s*[|–—:]\s*|\s+-\s+", hit["title"]):
        if re.fullmatch(r"[\w &.'()-]{3,80}", label) and candidate(url, label) and canonical(label) not in {"team", "management", "people", "leadership"}:
            return label.strip()
    return ""


def cards(soup, name):
    subject = rf"(?:Mr\.? |Ms\.? |Mrs\.? )?{re.escape(name)}"
    for heading in soup.select(HEADINGS):
        if not re.fullmatch(rf"{subject}(?:\s*\(?{ROLE}\)?)?", heading.get_text(" ", strip=True), re.I):
            continue
        for node in heading.parents:
            if node.name in ("body", "html", "[document]"):
                break
            text = scrub(node.get_text(" ", strip=True))
            if len(text) > 2200 or not re.match(subject, text, re.I):
                break
            others = [x.get_text(" ", strip=True) for x in node.select(HEADINGS) if x is not heading]
            if any(not re.fullmatch(ROLE, x, re.I) for x in others):
                break
            role = re.match(rf"{subject}\s*\(?({ROLE})", text, re.I)
            if role:
                # Reject a shared container even if the next person has no heading.
                rest = text[role.end():].replace(name, "")
                if re.search(r"\b[A-Z][a-z]+ [A-Z][a-z]+ (?:is |has |previously |worked |holds )", rest):
                    break
                yield role[1], text, {profile_url(a["href"]) for a in node.select("a[href]")} - {None}
                if heading.name != "h1" or node.find("p"):
                    break


def background(text, name):
    first = re.escape(name.split()[0])
    subject = rf"(?:{re.escape(name)}|{first}|he|she)"
    history = re.findall(
        rf"\b(?:prior to (?:joining )?[\w &-]+, |before this, )?{subject} (?:has )?"
        r"(?:previously )?worked (?:at|with|for|in) (?:leading organisations including )?"
        r"([^.!?;]{2,155})(?=[.!?;]|$)", text, re.I)
    history.extend(re.findall(
        rf"\bBefore [\w &-]+, {subject} spent \d+ years? at ([^.,;!?]{{2,90}})(?=[.,;!?]|$)", text, re.I))
    history.extend(re.findall(
        rf"\b{subject} (?:was previously|previously served as) (?:an? )?{ROLE} (?:at|with) "
        r"([A-Z][\w& -]{2,70})(?=[.,;!?]|$)", text, re.I))
    education = re.findall(
        rf"\b{subject} (?:is [^.!?;]{{1,70}} and has graduated in |has graduated in |(?:holds|earned|completed|received) (?:a |an )?|is (?:a |an )?)"
        r"((?:Bachelor|Master|MBA\b|PhD\b|CFA charterholder|Chartered Accountant|Company Secretary)[^.!?;]{0,190})(?=[.!?;]|$)",
        text, re.I)
    degrees = [re.split(r" with (?:more than |over |\d)", item)[0] for item in education
               if not education_hold(item, text)]
    employers = [re.split(r", (?:managing|where|focusing) | in [A-Z]|[’']s ", item)[0]
                 for item in history if item[0].isupper()]
    return degrees, employers


def team_facts(contact, hits, pages, leads):
    name, firm = contact["name"], contact["firm"]
    if ambiguous(name) or not canonical(firm):
        return []
    brands = {h["url"]: label for h in hits if (label := team_brand(h))}
    result = []
    for url, body in pages.items():
        recorded = candidate(url, firm, known_domain(firm))
        label = brands.get(url)
        lead = next((m for m in leads if employer_site(url, m["employer"]) or
                     (label and canonical(m["employer"]).startswith(canonical(label)+" "))), None)
        proposed = lead["employer"] if lead else label
        if not recorded and not proposed:
            continue
        soup = BeautifulSoup(body, "html.parser")
        if recorded and not known_domain(firm) and not branded(firm, url, signature(soup)):
            continue
        for node in soup.select("script,style,nav,aside,form"):
            node.decompose()
        if not recorded:
            matched_site = employer_site(url, proposed)
            linked = lead and lead.get("profile") and matched_site
            if not (linked or (known_domain(proposed) and matched_site)
                    or firm_match(soup.get_text(" ", strip=True), label or proposed)):
                continue
        for role, text, profiles in cards(soup, name):
            expected = {profile_url(contact.get("profile")), (lead or {}).get("profile")} - {None}
            if len(profiles | expected) > 1 or (lead and lead.get("profile") and profiles != expected):
                continue
            education, history = background(text, name)
            # Reject partial brand matches such as Atlas Capital Partners vs Atlas Capital.
            former = any(canonical(item) == canonical(firm) for clause in history
                         for item in re.split(r", | and ", clause))
            if not recorded and not former:
                continue
            if recorded and former:
                continue
            result.append(dict(url=url, employer=firm if recorded else proposed, role=role,
                               transition=not recorded, education=education, history=history,
                               profile=next(iter(profiles), None), evidence=text[:1200]))
    return result


def review_stop(bundle, facts):
    """Stop spending on evidence which already warrants a human decision."""
    if not facts or bundle.get("conflict"):
        return ""
    if any(f["transition"] for f in facts):
        bundle["employment_hold"] = True
        bundle.get("grounded", {}).pop("title", None)
        return "employer transition for review"
    levels = {title_level(f["role"]) for f in facts} - {None}
    if len(levels) > 1 or bundle.get("title_conflict"):
        bundle["title_conflict"] = True
        bundle.get("grounded", {}).pop("title", None)
        return "designation for review"
    return ""
