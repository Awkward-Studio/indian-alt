"""Review-only institutions explicitly labelled on a single indexed profile."""

import re
from types import SimpleNamespace

from contacts.services.profile_discovery import profile_url

from .attribution import subject_text
from .discovery import _linked, employer_hints, profile_match
from .evidence import firm, norm

_PLATFORM = re.compile(r"\s*\|\s*LinkedIn\b", re.IGNORECASE)
_FIELD = re.compile(r"(?:^|[·•])\s*(Education:\s*([^·•|\n]+))", re.IGNORECASE)
_EXPERIENCE = re.compile(r"(?:^|[·•])\s*Experience:\s*([^·•|…]+)$", re.IGNORECASE)
_SCHOOL = re.compile(
    r"\b(?:university|college|institute|school|academy|polytechnic|IIT|IIM)\b",
    re.IGNORECASE,
)
_GENERIC = {
    "the",
    "of",
    "and",
    "business",
    "law",
    "management",
    "high",
    "higher",
    "public",
    "secondary",
    "engineering",
    "finance",
    "arts",
    "commerce",
    "science",
    "education",
}


def _institution(school):
    """Keep one institution, not degree text, dates, or a second person's biography."""
    if (
        not 4 <= len(school) <= 120
        or not _SCHOOL.search(school)
        or school.count("(") != school.count(")")
    ):
        return False
    if re.search(
        r"…|\.\.\.|[:;/]| [–—-] |[a-z]{3,}\. |\b(?:at|and|of|the)$|"
        r"\b(?:MBA|CA|CFA|graduate|degree|bachelor|master|diploma|unknown|(?:19|20)\d\d)\b",
        school,
        re.IGNORECASE,
    ):
        return False
    if len(_SCHOOL.findall(school)) > 1 and re.search(
        r" and |, | & ", school, re.IGNORECASE
    ):
        return False
    if re.search(r", [A-Z][\w'’-]+ [A-Z][\w'’-]+$", school):
        # Two unlabelled capitalized words could be the next person's name.
        return False
    return bool(set(norm(_SCHOOL.sub(" ", school)).split()) - _GENERIC)


def education_leads(c, sources, profile_source):
    """Only reuse another snippet with the same profile ID, headline and explicit firm."""
    if (
        len(norm(c["name"]).split()) < 2
        or type(profile_source) is not int
        or not 1 <= profile_source <= len(sources)
    ):
        return []
    source = sources[profile_source - 1]
    if source.kind != "snippet" or profile_match(
        SimpleNamespace(c=c, sources=sources)
    ) != (profile_source, False):
        return []
    anchor = profile_url(source.url)
    headline = norm(_PLATFORM.split(source.text, 1)[0])
    labels = {firm(c["firm"]), *employer_hints(c["firm"])} - {""}
    employers = {
        label + suffix for label in labels for suffix in ("", " india", " in india")
    }
    schools = set()
    lead = None
    for i, other in enumerate(sources, 1):
        if other.kind != "snippet" or profile_url(other.url) != anchor:
            continue
        parts = _PLATFORM.split(subject_text(other.text))
        if len(parts) != 2:
            continue
        header, body = parts
        body = body.strip()
        fields = list(_FIELD.finditer(body))
        if not fields:
            continue
        if (
            len(fields) != 1
            or len(re.findall(r"\bEducation\s*:", body, re.IGNORECASE)) != 1
        ):
            return []
        field = fields[0]
        quote, school = (part.strip() for part in field.groups())
        if not _institution(school):
            continue
        schools.add(norm(school))
        if len(schools) > 1:
            return []
        if norm(header) != headline:
            continue
        prefix = body[: field.start()].strip(" ·•")
        experience = _EXPERIENCE.search(prefix)
        if prefix and (not experience or firm(experience[1]) not in employers):
            continue
        if (
            experience
            and experience.start()
            and not re.search(
                r"\b(?:I|me|my)\b", prefix[: experience.start()], re.IGNORECASE
            )
        ):
            continue
        if i != profile_source and (
            not experience
            or experience.start() != 0
            or not _linked(header, [firm(experience[1])])
        ):
            continue
        if not lead or i == profile_source:
            lead = {"source": i, "institution": school, "quote": quote}
    return [lead] if lead else []
