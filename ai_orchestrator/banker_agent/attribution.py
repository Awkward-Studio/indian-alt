"""Require a bounded named role and a separate former-employer bridge for moves."""

import re
from urllib.parse import urlsplit

from .evidence import directed, domain, firm, norm, owns, usable

_DIVISION = (
    r"(?:Corporate Finance(?: and Investment Banking)?|Investment Banking|"
    r"Mergers (?:&|and) Acquisitions|M&A|Private Equity|(?:Equity |Debt )?Capital Markets|"
    r"Transaction (?:Services|Advisory)|Deal Advisory|Research|Credit Risk|AIF|Wealth Management)"
)
_HEAD = rf"(?:(?:Group |Global |Co[- ])?Head(?: of |, | [-–—] ){_DIVISION})"
_CHIEF = r"(?:CEO|CFO|COO|Chief (?:Investment|Financial|Executive|Operating) Officer)"
ROLE = re.compile(
    r"(?:(?:co[- ]founder|founder) (?:and|&) )?"
    rf"(?:{_HEAD}|{_CHIEF}|Co[- ]Founder|Associate Counsel|"
    r"(?:(?:senior|associate|assistant|executive|managing|vice|investment|banking|joint|group) ){0,4}"
    r"(?:partner|president|director|manager|principal|associate|analyst|professional|founder|SVP|AVP|EVP|VP|MD))"
    rf"(?: (?:and|&) (?:{_HEAD}|{_CHIEF}|Co[- ]Founder)| \({_DIVISION}\)|"
    rf"(?:, | [-–—] | of ){_DIVISION}(?: \| Head [-–] [\w-]+)?)?(?!\w)",
    re.IGNORECASE,
)
_ENDED = re.compile(
    r"^[\s(|,:–—-]*(?:until|through|from|former(?:ly)?|previously|ex[- ]employee|retired|retd|"
    r"(?:who )?(?:has )?(?:left|ended|resigned|stepped down|departed|retired|passed away)|"
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? )?(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_CUT = re.compile(
    r"\b(?:people also viewed|(?:other people|others) named|similar profiles|related profiles|people you may know)\b",
    re.IGNORECASE,
)


def subject_text(text):
    """Keep the original passage up to the first related-person widget."""
    return _CUT.split(text, maxsplit=1)[0]


def _incomplete(suffix, url):
    """Do not shorten an unsupported compound role or credit another issuer."""
    if _ENDED.match(suffix) or re.match(
        r"^\s*(?:…|\.\.\.|[&/(-]|[–—]|(?:and|or|of|relations|counsel)\b)",
        suffix,
        re.IGNORECASE,
    ):
        return True
    issuer = re.match(
        r"(?:, | (?i:at|with|for) )(?P<firm>(?:[A-Z][\w&'-]*|[a-z]\d+)"
        r"(?: (?:[A-Z][\w&'-]*|&|of)){0,7})(?=[|,;.(\s]|$)",
        re.split(
            r"\s+(?:Read More|View Profile)\b", suffix, maxsplit=1, flags=re.IGNORECASE
        )[0],
    )
    return bool(issuer and not owns(url, issuer["firm"]))


def extended_name(before):
    """A shorter name embedded at the end of another full name is not a match."""
    prefix = re.search(r"(?:^|[.;|·:]\s*)([A-Z][\w'’-]+) $", before)
    return bool(
        prefix
        and prefix[1].lower()
        not in {
            "mr",
            "mrs",
            "ms",
            "dr",
            "meet",
            "team",
            "people",
            "leadership",
            "name",
        }
        and not ROLE.fullmatch(prefix[1])
    )


def employer_key(label):
    return domain(label) or firm(label)


def adjacent(name, source):
    if (
        len(norm(name).split()) < 2
        or source.kind != "page"
        or not usable(source.url)
        or not directed(source, name)
    ):
        return []
    if re.search(
        r"/(?:news|blog|press|podcasts?|events?|tags?|interviews?|webinars?)(?:/|$)",
        urlsplit(source.url).path,
        re.IGNORECASE,
    ):
        return []
    result = []
    text = subject_text(source.text)
    for match in re.finditer(
        r"(?<![\w'’-])" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE
    ):
        before, after = text[: match.start()], text[match.end() :]
        if extended_name(before) or re.search(
            r"\b(previously|former|formerly|ex|retired|by|past)\W*$",
            before,
            re.IGNORECASE,
        ):
            continue
        label = re.match(
            r"\s*(?:[,|:–—-]\s*)?(?:Position:\s*|is (?:a |an )?)?\(?",
            after,
            re.IGNORECASE,
        )
        role = ROLE.match(after, label.end())
        if role:
            end = role.end()
            if label[0].endswith("("):
                if not after.startswith(")", end):
                    continue
                end += 1
            if _incomplete(after[end:], source.url):
                continue
            result.append((role[0], text[match.start() : match.end() + end]))
        elif not after.strip() or after.strip().startswith(name.split()[0] + " "):
            # A title preceding the name must start the isolated card.
            prior = ROLE.fullmatch(before.strip())
            if prior:
                result.append((prior[0], source.text[: match.end()]))
    return result


def prior_clause(name, employer, text):
    """An employer following 'prior to joining' is the destination, not the old job."""
    from .history_events import employment_clauses

    label = firm(employer)
    if label:
        for company, passage, _, _ in employment_clauses(name, text, brief=True):
            if firm(company) == label:
                return passage
    return ""


def title_key(value):
    """Expand unambiguous ranks while retaining divisions and seniority."""
    ranks = {
        "svp": "senior vice president",
        "vp": "vice president",
        "md": "managing director",
        "evp": "executive vice president",
        "ceo": "chief executive officer",
        "cfo": "chief financial officer",
        "coo": "chief operating officer",
    }
    wording = norm(value.replace(" & ", " and "))
    wording = re.sub(r"^sr ", "senior ", wording)
    wording = re.sub(r"^asst ", "assistant ", wording)
    wording = re.sub(
        r"^(assistant|associate|senior|executive) vp\b", r"\1 vice president", wording
    )
    rank, separator, rest = wording.partition(" ")
    return ranks.get(rank, rank) + separator + rest


def title_agrees(proposed, exact, employer):
    """Only drop the publisher suffix. Preserve seniority and business lines."""
    if not exact or not proposed:
        return False
    a, b = title_key(proposed), title_key(exact)
    if not a or not b:
        return False
    if a == b:
        return True
    return any(
        a == b + " " + firm(employer) + suffix for suffix in ("", " india", " in india")
    )


# External headlines can trigger review, never overwrite the publisher's role.
_RANK = re.compile(
    r"(?:(?:assistant|associate|senior|executive) )?(?:vice president|vp)|"
    r"(?:managing |executive |associate |senior )?director|"
    r"(?:managing |senior |associate )?partner|(?:senior )?(?:analyst|associate)|"
    r"principal|president|avp|svp|evp|md",
    re.IGNORECASE,
)


def _possible_ranks(label):
    # Either expansion can explain the abbreviation. Never promote an expansion.
    if norm(label) == "avp":
        return {"assistant vice president", "associate vice president"}
    return {title_key(label)}


def external_dispute(c, sources, company, title):
    """Find a different rank explicitly attached to this person and firm."""
    from types import SimpleNamespace

    from contacts.services.profile_discovery import profile_url

    from .discovery import profile_match

    expected = _RANK.match(title or "")
    if (
        not expected
        or len(norm(c["name"]).split()) < 2
        or not firm(company)
        or re.match(
            r"\w|\s*(?:[&/]|(?:and|or|emeritus)\b)",
            title[expected.end() :],
            re.IGNORECASE,
        )
    ):
        return None
    subject = re.compile(
        rf"^(?:Contact )?{re.escape(c['name'])}\b"
        r"(?:(?:,? Email:?(?: &| and) Phone Number \| )|"
        r"(?:\s*[,|:–—-]\s*|\s+)(?:is (?:an? )?)?)",
        re.IGNORECASE,
    )
    case = SimpleNamespace(c={**c, "firm": company}, sources=sources)
    selected, _ = profile_match(case)
    anchor = profile_url(sources[selected - 1].url) if selected else None
    for i, source in enumerate(sources, 1):
        if source.kind not in {"page", "snippet"} or not usable(source.url):
            continue
        start = subject.match(source.text.strip())
        if not start or owns(source.url, company) or not directed(source, c["name"]):
            continue
        link = profile_url(source.url)
        if link and link != anchor:
            continue
        text = start.string[start.end() :]
        rank = _RANK.match(text)
        if not rank or _possible_ranks(rank[0]) & _possible_ranks(expected[0]):
            continue
        tail = re.match(
            r"(?:, Investment Banking)? (?:at|with|[-–—]) (.+)",
            text[rank.end() :],
            re.IGNORECASE,
        )
        if not tail:
            continue
        label = re.split(r"\s+[-–—|·]\s+|[;\n]", tail[1], maxsplit=1)[0]
        if re.search(
            r"…|\.\.\.|\b(?:former(?:ly)?|past|until|previously|retired|\d{4})\b",
            tail[1][:100],
            re.IGNORECASE,
        ):
            continue
        if firm(label) == firm(company):
            return i
    return None
