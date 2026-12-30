"""One source register per banker. The model can cite only text in this register."""

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from contacts.services.profile_discovery import EMPLOYERS, words

from ..directory_web import candidate, follow, public_url

PUBLISHERS = {
    **EMPLOYERS,
    "RBSA Advisors": "rbsa.in",
    "KPMG": "kpmg.com",
    "Unitus": "unituscapital.com",
    "Unitus Capital": "unituscapital.com",
    "O3 Capital": "o3capital.com",
    "o3 Capital Global Advisory Pvt Ltd": "o3capital.com",
    "o3 Capital Global Advisory": "o3capital.com",
    "Avataar Venture Partners": "avataar.vc",
    "Avataar VC": "avataar.vc",
    "Avataar": "avataar.vc",
    "Stakeboat Capital": "stakeboat.com",
    "X-B4 Advisory": "x-b4.com",
    "Maple Capital Advisors": "maple-advisors.com",
    "Systematix Corporate Services Ltd.": "systematixgroup.in",
    "Systematix Group": "systematixgroup.in",
    "Rothschild": "rothschildandco.com",
    "Rothschild & Co": "rothschildandco.com",
    "BDA Partners": "bdapartners.com",
    "ZADN & Associates": "zadn.in",
    "BDO": "bdo.in",
    "BDO India LLP": "bdo.in",
    "ITI Capital Ltd.": "iticapital.in",
    "ITI Capital": "iticapital.in",
    "SAMVEDANAM": "samvedanam.com",
    "Lastaki": "lastaki.com",
    "Lastaki Advisors": "lastaki.com",
    "Grant Thornton": "grantthornton.in",
    "FundTQ": "fundtq.com",
    "TH Healthcare": "thhealthcare.com",
    "Blue Seiner Advisors LLP": "blueseiner.com",
    "New Age Financial Advisory": "nafacapital.com",
    "Ambit Pvt. Ltd.": "ambit.co",
    "Ambit Capital": "ambit.co",
    "Avendus": "avendus.com",
    "DC Advisory": "dcadvisory.com",
    "Nine Rivers Capital": "nineriverscapital.com",
    "Centrum Capital Limited": "centrum.co.in",
    "ICICI Securities Limited": "icicisecurities.com",
    "Kotak Mahindra Bank": "kotak.com",
    "Client Associates": "clientassociates.com",
    "FairNorth Advisory": "fairnorth.in",
    "Challenge Advisors LLP": "challengeadvisors.in",
}

GROUP_DOMAINS = (
    ("bdo.in", "bdo.global"),
    ("rothschildandco.com", "rothschild.com"),
    ("o3capital.com", "o3capital.in"),
    ("ambit.co", "ambitcapital.com"),
    ("grantthornton.in", "grantthornton.global", "grantthornton.com"),
    ("systematixgroup.in", "systematix.in"),
    ("nafacapital.com", "newageadvisory.in"),
    ("dcadvisory.com", "dcadvisory.co.uk"),
    ("kotak.com", "kotakinvestmentbanking.com"),
)


def norm(value):
    return " ".join(words(value))


def firm(value):
    return re.sub(r"(?: (?:pvt|private|limited|llp|ltd|inc))+$", "", norm(value))


def contains(text, phrase):
    return bool(norm(phrase)) and " " + norm(phrase) + " " in " " + norm(text) + " "


def group_domains(employer):
    primary = domain(employer)
    if not primary:
        return []
    found = [primary]
    for group in GROUP_DOMAINS:
        if primary in group:
            for d in group:
                if d not in found:
                    found.append(d)
    return found


def domain(employer):
    target = firm(employer)
    exact = next((v for k, v in PUBLISHERS.items() if firm(k) == target), None)
    if exact:
        return exact
    # Fall back to matching a distinctive group-company prefix (e.g. "o3 capital ...").
    stripped = re.sub(
        r"\b(?:global|advisory|advisors|corporate|services|india|group|holdings|ventures|financial|partners|capital|investment|banking|bank|consultants|consulting|associates)\b",
        " ",
        target,
    )
    core = " ".join(stripped.split())
    if len(core) >= 4:
        for k, v in PUBLISHERS.items():
            k_core = " ".join(
                re.sub(
                    r"\b(?:global|advisory|advisors|corporate|services|india|group|holdings|ventures|financial|partners|capital|investment|banking|bank|consultants|consulting|associates)\b",
                    " ",
                    firm(k),
                ).split()
            )
            if k_core and k_core == core:
                return v
    return None


def owns(url, employer):
    if not firm(employer):
        return False
    primary = domain(employer)
    if candidate(url, employer, primary):
        return True
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    for alt in group_domains(employer):
        if host == alt or host.endswith("." + alt):
            return True
    return False


def clean(text):
    text = re.sub(r"[.#]?[\w-]+\s*\{[^{}]{0,400}\}", " ", text)
    return " ".join(
        re.sub(r"\S+@\S+|https?://\S+|\+?\d[\d ()-]{7,}\d", " ", text).split()
    )


def usable(url):
    return (
        public_url(url) == url
        and bool(url)
        and not re.search(
            r"(?i)dropmms|/(?:topics?|forum|leaks?)/|(?:^|[-/])(?:porn|nude|xxx)(?:[-/]|$)",
            url,
        )
    )


@dataclass(frozen=True)
class Source:
    kind: str
    url: str
    text: str
    timestamp: float
    page: int = 0


def passage(text, name):
    text = clean(text)
    matches = list(
        re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)
    )
    if not matches:
        return ""
    first, last = matches[0], matches[-1]
    if last.end() - first.start() < 300:
        return text[max(0, first.start() - 70) : last.end() + 650]
    return (
        text[max(0, first.start() - 55) : first.end() + 240]
        + " … "
        + text[max(0, last.start() - 55) : last.end() + 580]
    )


def full_html_text(body, *, limit=20000):
    """Extract complete cleaned text from an HTML page without truncating to a single card."""
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script,style,header,footer,nav,form,aside"):
        node.decompose()
    return clean(soup.get_text(" ", strip=True))[:limit]


def html_evidence(body, url, name):
    soup = BeautifulSoup(body, "html.parser")
    links = sorted(set(follow(soup, url, name)))
    for node in soup.select("script,style,header,footer,nav,form,aside"):
        node.decompose()
    headings = "h1,h2,h3,h4,h5,h6"
    # Stop before spilling into the next employee's card.
    cards = set()
    for h in soup.select(headings):
        if norm(h.get_text(" ", strip=True)) != norm(name):
            continue
        best = ""
        for parent in h.parents:
            if (
                parent.name in ("body", "html", "[document]")
                or len(parent.select(headings)) != 1
            ):
                break
            text = clean(parent.get_text(" ", strip=True))
            if len(text) > 1400:
                break
            if norm(text) != norm(name):
                best = text
        if best:
            cards.add(best)
    return (
        next(iter(cards))
        if len(cards) == 1
        else passage(soup.get_text(" ", strip=True), name)
    ), links


def pdf_evidence(body, name):
    worker = Path(__file__).resolve().parents[1] / "directory_pdf_worker.py"
    try:
        raw = subprocess.run(
            [sys.executable, "-I", str(worker)],
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
            env={"LANG": "C.UTF-8"},
        )
        pages = json.loads(raw.stdout)["pages"]
    except (ValueError, KeyError, subprocess.SubprocessError):
        return []
    return [(i, text) for i, p in enumerate(pages, 1) if (text := passage(p, name))][:5]


def role_conflict(name, employer, title, sources):
    # An explicit contradiction on the publisher's own site warrants review,
    # including when the conflicting biography is visible only in its snippet.
    levels = {
        "vp": "vice president",
        "avp": "associate vice president",
        "svp": "senior vice president",
        "md": "managing director",
    }

    def level(text):
        value = norm(text)
        return levels.get(value, value)

    roles = (
        set(levels)
        | set(levels.values())
        | {"partner", "director", "managing partner", "executive director"}
    )
    expected = level(title)
    if expected not in roles:
        return False
    person = re.escape(norm(name))
    first = re.escape(norm(name).split()[0])
    variants = "|".join(map(re.escape, roles))
    pattern = rf"\b(?:{person}|{first}) (?:is (?:an? )?)?({variants}) (?:at|with) {re.escape(firm(employer))}\b"
    for source in sources:
        if not owns(source.url, employer) or not contains(source.text, name):
            continue
        if any(
            level(role) != expected for role in re.findall(pattern, norm(source.text))
        ):
            return True
    return False


def directed(source, name):
    """A name in another person's profile widget is not employment evidence."""
    if not contains(source.text, name):
        return False
    url = urlsplit(source.url)
    host = url.hostname or ""
    profiles = (
        "linkedin.com",
        "rocketreach.co",
        "zoominfo.com",
        "contactout.com",
        "signalhire.com",
        "easyleadz.com",
        "apollo.io",
        "lusha.com",
        "theorg.com",
    )
    if not any(host == d or host.endswith("." + d) for d in profiles):
        return True
    if host.endswith("linkedin.com") and not url.path.startswith("/in/"):
        return False
    subject = norm(source.text).removeprefix("contact ")
    return (subject + " ").startswith(norm(name) + " ")


def grade(c, sources, proposal):
    """Score employer and title independently. No inference by source count alone."""
    ids = list(dict.fromkeys(proposal.sources))
    if not ids or any(i < 1 or i > len(sources) for i in ids):
        return "unresolved", "invalid or missing citation"
    name, old, new = c["name"], c["firm"], proposal.employer
    anchors = set()
    primary = False
    titled = False
    move = firm(new) != firm(old)
    for i in ids:
        s = sources[i - 1]
        if not directed(s, name):
            continue
        if proposal.title and contains(
            s.text, name + " " + proposal.title + " at " + new
        ):
            host = urlsplit(s.url).hostname.removeprefix("www.")
            labels = host.split(".")
            suffix = 3 if host.endswith((".co.in", ".co.uk", ".com.au")) else 2
            anchors.add(".".join(labels[-suffix:]))
        if s.kind != "page" or not owns(s.url, new):
            continue
        if re.search(
            r"/(?:press|news|blog|podcasts?|events?|interviews?|webinars?)(?:/|$)",
            urlsplit(s.url).path,
            re.IGNORECASE,
        ):
            continue
        head, *past = re.split(
            r"\b(?:former experience|previously|before joining|prior to joining|formerly|before [\w &.-]{2,55}, (?:he|she|they) spent)\b",
            s.text,
            maxsplit=1,
            flags=re.IGNORECASE,
        )
        if not contains(head, name):
            continue
        if (
            move
            and not owns(s.url, old)
            and not (past and contains(past[0], firm(old)))
        ):
            continue
        primary = True
        if proposal.title and any(
            contains(head, x)
            for x in (
                name + " " + proposal.title,
                name + " Position " + proposal.title,
                proposal.title + " " + name,
            )
        ):
            titled = True
    if not new or not firm(new):
        return "unresolved", "missing employer"
    if primary:
        if titled and role_conflict(name, new, proposal.title, sources):
            return "conflict", "Employer sources disagree on the title"
        return (
            ("review", "named employer page")
            if titled
            else ("employer_only", "title needs attribution")
        )
    if len(anchors) >= 2:
        return "corroboration_lead", "two publishers, independence unverified"
    if any(
        directed(sources[i - 1], name)
        and (contains(sources[i - 1].text, new) or owns(sources[i - 1].url, new))
        for i in ids
    ):
        if move and not any(
            directed(sources[i - 1], name)
            and (
                contains(sources[i - 1].text, firm(old))
                or owns(sources[i - 1].url, new)
                or re.search(
                    r"\b(?:banking|capital|advisor|securities|investments?|finance|financial|equity)\b",
                    sources[i - 1].text,
                    re.IGNORECASE,
                )
            )
            for i in ids
        ):
            return "unresolved", "Possible namesake without a professional link"
        return "lead", "employment or identity link unverified"
    return "unresolved", "claim absent from evidence"
