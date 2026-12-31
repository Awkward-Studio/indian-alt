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
    "Veda Corporate Advisors": "vedacorp.com",
    "Vivro": "vivro.net",
    "Elara Capital": "elaracapital.com",
    "KNAV": "knavcpa.com",
    "Stifel": "stifel.com",
    "Capwise Financial Services Pvt Ltd": "capwisefin.com",
    "PwC": "pwc.in",
    "Dexter Capital": "dextercapital.in",
    "IndigoEdge": "indigoedge.com",
    "Equirus": "equirus.com",
    "Felix Advisory": "felixadvisory.com",
    "Quest Profin": "questprofin.co.in",
    "Lodha Capital Markets": "lodhacapitalmarkets.com",
    "RarEver Financial": "rarever.in",
    "Polymath Advisors": "polymathadvisors.com",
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
    ("fairnorth.in", "fairnorthadvisory.com"),
    ("knavcpa.com", "knavco.in"),
    ("stifel.com", "stifelinstitutional.com"),
    ("pwc.in", "pwc.com"),
    ("equirus.com", "equiruswealth.com"),
    ("questprofin.co.in", "questprofin.com"),
)


def norm(value):
    return " ".join(words(value))


def firm(value):
    cleaned = re.sub(r"\([^)]*\)", " ", str(value or ""))
    return re.sub(r"(?: (?:pvt|private|limited|llp|ltd|inc))+$", "", norm(cleaned))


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


_PERSONAL_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in",
    "hotmail.com", "outlook.com", "live.com", "msn.com", "icloud.com",
    "me.com", "rediffmail.com", "aol.com", "proton.me", "protonmail.com",
    "yandex.com", "zohomail.com",
})

_GENERIC_MAILBOX_PREFIXES = frozenset({
    "info", "contact", "contacts", "support", "help", "careers", "career",
    "jobs", "hr", "press", "media", "admin", "hello", "sales", "enquiry",
    "enquiries", "inquiries", "inquiry", "noreply", "no-reply", "donotreply",
    "privacy", "legal", "compliance", "investorrelations", "ir", "team",
    "office", "reception", "marketing", "events", "webmaster", "newsletter",
    "alerts", "feedback", "billing", "accounts",
})

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{2,120}\.[A-Za-z]{2,12})\b")
_LINKEDIN_IN_RE = re.compile(r"https?://(?:www\.|[a-z]{2}\.)?linkedin\.com/in/([A-Za-z0-9_%-]{2,100})/?", re.I)


def is_business_email(email):
    raw = str(email or "").strip().lower()
    if "@" not in raw:
        return False
    local, _, dom = raw.partition("@")
    if not local or not dom or dom in _PERSONAL_EMAIL_DOMAINS:
        return False
    if local in _GENERIC_MAILBOX_PREFIXES:
        return False
    if any(dom.endswith("." + d) for d in ("example.com", "sentry.io", "wixpress.com", "schema.org")):
        return False
    return True


def email_matches_firm(email, firm_name):
    raw = str(email or "").strip().lower()
    if "@" not in raw or not firm_name:
        return False
    _, _, dom = raw.partition("@")
    dom = dom.removeprefix("www.")
    for gd in group_domains(firm_name):
        gd = gd.lower().removeprefix("www.")
        if dom == gd or dom.endswith("." + gd):
            return True
    return False


def extract_public_work_contacts(body, url="", *, pdf=False, firm="", current_employer="", page_text=""):
    """Extract publicly published business emails and LinkedIn /in/ links from raw HTML or PDF text."""
    text = page_text or ""
    mailto_candidates = []
    linkedin_urls = []
    if not pdf and body:
        try:
            html_str = body.decode("utf-8", errors="ignore") if isinstance(body, (bytes, bytearray)) else str(body)
            soup = BeautifulSoup(html_str, "html.parser")
            for a in soup.select("a[href]"):
                href = str(a.get("href") or "").strip()
                if href.lower().startswith("mailto:"):
                    addr = href[7:].split("?", 1)[0].strip()
                    if addr:
                        mailto_candidates.append(addr)
                m_li = _LINKEDIN_IN_RE.match(href)
                if m_li:
                    canon_li = f"https://www.linkedin.com/in/{m_li.group(1)}/"
                    if canon_li not in linkedin_urls:
                        linkedin_urls.append(canon_li)
            if not text:
                for node in soup.select("script,style"):
                    node.decompose()
                text = " ".join(soup.get_text(" ", strip=True).split())[:30000]
        except Exception:
            pass
    else:
        for m_li in _LINKEDIN_IN_RE.finditer(text):
            canon_li = f"https://www.linkedin.com/in/{m_li.group(1)}/"
            if canon_li not in linkedin_urls:
                linkedin_urls.append(canon_li)

    seen = set()
    emails = []
    firms_to_check = [f for f in (current_employer, firm) if f]
    # Check mailto links first, then inline text matches.
    candidates = [(addr, f"mailto:{addr}") for addr in mailto_candidates]
    for m in _EMAIL_RE.finditer(text):
        start = max(0, m.start() - 50)
        end = min(len(text), m.end() + 50)
        candidates.append((m.group(1), text[start:end].strip()))
    for raw_addr, quote in candidates:
        addr = raw_addr.strip(".,;:()[]<>'\"").lower()
        if addr in seen or not is_business_email(addr):
            continue
        seen.add(addr)
        matches_emp = any(email_matches_firm(addr, f) for f in firms_to_check)
        emails.append({
            "email": addr,
            "matches_employer_domain": matches_emp,
            "quote": quote[:180],
            "source_url": url,
        })
        if len(emails) >= 8:
            break
    # Put employer-domain matches first.
    emails.sort(key=lambda e: (0 if e["matches_employer_domain"] else 1, e["email"]))
    return {"emails": emails, "linkedin_urls": linkedin_urls[:5]}


def clean(text):
    text = re.sub(r"[.#]?[\w-]+\s*\{[^{}]{0,400}\}", " ", text)
    return " ".join(
        re.sub(r"\S+@\S+|https?://\S+|\+?\d[\d ()-]{7,}\d", " ", text).split()
    )


_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def parse_article_date(raw, *, allow_year=False):
    """Normalize explicit article/publication dates to YYYY-MM-DD, YYYY-MM, or (when allowed) YYYY."""
    value = str(raw or "").strip()
    if not value:
        return None
    m = re.search(r"(?<!\d)((?:19|20)\d{2})-(\d{2})-(\d{2})(?!\d)", value)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
    m = re.search(r"(?<!\d)((?:19|20)\d{2})-(\d{2})(?!\d)", value)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12:
            return f"{year:04d}-{month:02d}"
    m = re.search(
        r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b",
        value,
        re.I,
    )
    if m:
        return f"{int(m.group(3)):04d}-{_MONTH_MAP[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}"
    m = re.search(
        r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+((?:19|20)\d{2})\b",
        value,
        re.I,
    )
    if m:
        return f"{int(m.group(3)):04d}-{_MONTH_MAP[m.group(2)[:3].lower()]:02d}-{int(m.group(1)):02d}"
    m = re.search(
        r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+((?:19|20)\d{2})\b",
        value,
        re.I,
    )
    if m:
        return f"{int(m.group(2)):04d}-{_MONTH_MAP[m.group(1)[:3].lower()]:02d}"
    if allow_year:
        m = re.search(r"(?<!\d)((?:199\d|20\d{2}))(?!\d)", value)
        if m:
            return m.group(1)
    return None


_DATE_TOKEN = (
    r"(?:\d{4}-\d{2}-\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+(?:19|20)\d{2}"
    r"|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(?:19|20)\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(?:19|20)\d{2})"
)
_ROLE_EVENT_PAT = re.compile(
    rf"\b(?:appointed|elevates|elevated|promoted\s+to|joined|named)\b[^.;]{{0,70}}?\b(?:in|on|from|w\.e\.f\.?)\s+({_DATE_TOKEN}|(?:199\d|20\d{{2}}))\b",
    re.I,
)
_DATELINE_PAT = re.compile(
    rf"\b(?:Mumbai|New\s+Delhi|Delhi|Bengaluru|Bangalore|Chennai|Hyderabad|Kolkata|Pune|"
    rf"Gurugram|Gurgaon|Noida|Ahmedabad|London|New\s+York|Singapore|Hong\s+Kong)"
    rf",?\s+({_DATE_TOKEN})(?:\s*[:\-–|]|\s+[A-Z])",
    re.I,
)
_TEXT_PUB_PAT = re.compile(
    rf"\b(?:published|posted|last\s+updated|updated|dated|date)(?:\s+on)?\s*:?\s*({_DATE_TOKEN})",
    re.I,
)
_EVENT_CREDIT_PAT = re.compile(
    r"\b(?:summit|conference|forum|conclave|roundtable|webinar|awards?|symposium|annual\s+meet)\b"
    r"[^.;|]{0,45}?\b((?:201\d|202\d))\b",
    re.I,
)


def extract_text_date(text, *, max_year=2026):
    """Extract article publication/update/dateline date from explicit labels or city datelines."""
    if not text:
        return None
    for pat in (_TEXT_PUB_PAT, _DATELINE_PAT):
        match = pat.search(text)
        if match:
            parsed = parse_article_date(match.group(1))
            if parsed and 1995 <= int(parsed[:4]) <= max_year:
                return parsed
    return None


def extract_url_date(url, *, max_year=2026):
    """Extract YYYY-MM-DD or YYYY-MM from a news/blog/press-release URL path only."""
    if not url:
        return None
    path = urlsplit(url).path or ""
    m = re.search(r"/(199\d|20\d{2})/(0[1-9]|1[0-2])/(0[1-9]|[12]\d|3[01])(?:/|$|-)", path)
    if m and int(m.group(1)) <= max_year:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"/(199\d|20\d{2})/(0[1-9]|1[0-2])(?:/|$)", path)
    if m and int(m.group(1)) <= max_year:
        return f"{m.group(1)}-{m.group(2)}"
    return None


def extract_role_event_date(text, name, *, max_year=2026):
    """Extract appointment/promotion/joining date strictly within the subject's own clause."""
    if not text or not name:
        return None
    for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I):
        # Allow verbs right before ("appointed ... Name in May 2024") or right after ("Name joined ... in Mar 2023").
        start = max(0, match.start() - 60)
        window = re.split(r"\b(?:Mr|Mrs|Ms|Dr)\. [A-Z]\w+ [A-Z]\w+", text[match.end():match.end() + 220])[0]
        clause = text[start:match.end()] + window
        em = _ROLE_EVENT_PAT.search(clause)
        if em:
            parsed = parse_article_date(em.group(1), allow_year=True)
            if parsed and 1995 <= int(parsed[:4]) <= max_year:
                return {"kind": "role_event", "date": parsed, "quote": em.group(0).strip(), "date_source": "role_event"}
    return None


def extract_event_year(text, name, *, max_year=2026):
    """Extract a conference/summit year directly tied to the banker's credit (<=160 chars)."""
    if not text or not name:
        return None
    for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I):
        left = max(0, match.start() - 160)
        right = min(len(text), match.end() + 120)
        span = text[left:right]
        em = _EVENT_CREDIT_PAT.search(span)
        if em:
            year = int(em.group(1))
            if 2015 <= year <= max_year:
                return {"kind": "event_year", "date": str(year), "quote": em.group(0).strip(), "date_source": "event_year"}
    return None


def extract_published_date(body):
    """Extract real publication date from HTML meta tags, JSON-LD, or <time>. Never uses fetch date or modified date."""
    if not body:
        return None
    html = body.decode("utf-8", errors="ignore") if isinstance(body, (bytes, bytearray)) else str(body)
    head = html[:40000]
    # 1. Explicit meta publication tags (ignore modified/updated tags).
    meta_pat = re.compile(
        r"<meta[^>]+(?:property|name|itemprop)\s*=\s*['\"]"
        r"(?:article:published_time|og:article:published_time|datePublished|pubdate|publish-date|dc\.date\.issued|sailthru\.date)"
        r"['\"][^>]+content\s*=\s*['\"]([^'\"]{4,40})['\"]",
        re.I,
    )
    meta_rev = re.compile(
        r"<meta[^>]+content\s*=\s*['\"]([^'\"]{4,40})['\"][^>]+(?:property|name|itemprop)\s*=\s*['\"]"
        r"(?:article:published_time|og:article:published_time|datePublished|pubdate|publish-date|dc\.date\.issued|sailthru\.date)"
        r"['\"]",
        re.I,
    )
    for pat in (meta_pat, meta_rev):
        match = pat.search(head)
        if match:
            parsed = parse_article_date(match.group(1))
            if parsed:
                return parsed
    # 2. JSON-LD datePublished.
    ld = re.search(r'"datePublished"\s*:\s*"([^"]{4,40})"', head, re.I)
    if ld:
        parsed = parse_article_date(ld.group(1))
        if parsed:
            return parsed
    # 3. <time datetime="..."> near article header (first 25k chars).
    tm = re.search(r"<time[^>]+datetime\s*=\s*['\"]([^'\"]{4,40})['\"]", html[:25000], re.I)
    if tm:
        parsed = parse_article_date(tm.group(1))
        if parsed:
            return parsed
    return None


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


def parse_pdf_date(date_str, *, max_year=2026):
    """Parse PDF metadata date strings like D:20250214123000+05'30' into YYYY-MM-DD."""
    if not date_str or not isinstance(date_str, str):
        return None
    cleaned = date_str.strip().removeprefix("D:")
    m = re.match(r"(\d{4})(\d{2})?(\d{2})?", cleaned)
    if not m:
        return parse_article_date(cleaned)
    year = int(m.group(1))
    if not (1995 <= year <= max_year):
        return None
    month = int(m.group(2)) if m.group(2) else None
    day = int(m.group(3)) if m.group(3) else None
    if month and not (1 <= month <= 12):
        return f"{year:04d}"
    if month and day and (1 <= day <= 31):
        return f"{year:04d}-{month:02d}-{day:02d}"
    if month:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}"


def extract_xmp_dates(xmp_xml, *, max_year=2026):
    """Extract publication/creation dates from a PDF XMP XML metadata stream."""
    if not xmp_xml:
        return {}
    out = {}
    patterns = {
        "xmp_publication": r"<prism:publicationDate[^>]*>([^<]{4,40})</prism:publicationDate>",
        "xmp_dc_date": r"<(?:dc:date|rdf:li)[^>]*>(\d{4}-\d{2}(?:-\d{2})?[^<]{0,20})</(?:dc:date|rdf:li)>",
        "xmp_create": r"<xmp:CreateDate[^>]*>([^<]{4,40})</xmp:CreateDate>",
        "xmp_modify": r"<xmp:ModifyDate[^>]*>([^<]{4,40})</xmp:ModifyDate>",
    }
    for key, pat in patterns.items():
        m = re.search(pat, xmp_xml, re.I)
        if m:
            parsed = parse_article_date(m.group(1)) or parse_pdf_date(m.group(1), max_year=max_year)
            if parsed and 1995 <= int(parsed[:4]) <= max_year:
                out[key] = parsed
    return out


def extract_clean_article(body, url="", *, name="", limit=12000):
    """Extract clean article markdown via trafilatura when available, preserving name-rich team cards."""
    if not body:
        return ""
    html_str = body.decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else str(body)
    cleaned = ""
    try:
        import trafilatura
        extracted = trafilatura.extract(
            html_str,
            url=url or None,
            output_format="markdown",
            include_formatting=True,
            include_links=False,
            include_tables=True,
            favor_recall=True,
            deduplicate=True,
        )
        if extracted:
            cleaned = extracted.strip()
    except Exception:
        cleaned = ""
    # Fall back to BeautifulSoup full_html_text if trafilatura returned empty or dropped the banker's name.
    if not cleaned or (name and name.lower() not in cleaned.lower()):
        fallback = full_html_text(body, limit=limit)
        if fallback and (not cleaned or (name and name.lower() in fallback.lower())):
            cleaned = fallback
    return cleaned[:limit]


def extract_document_dates(
    body,
    url="",
    *,
    pdf=False,
    name="",
    pdf_meta=None,
    pdf_xmp_xml="",
    page_text="",
    max_year=2026,
):
    """Multi-layer date extractor combining meta/JSON-LD, htmldate, URL path, body text, and PDF metadata."""
    info = {
        "published_at": None,
        "updated_at": None,
        "year_only_hint": None,
        "pdf_creation_date": None,
        "pdf_mod_date": None,
        "role_event_date": None,
        "event_year": None,
        "date_source": None,
    }
    if pdf:
        meta = pdf_meta or {}
        cdate = parse_pdf_date(meta.get("creationDate"), max_year=max_year)
        mdate = parse_pdf_date(meta.get("modDate"), max_year=max_year)
        xmp = extract_xmp_dates(pdf_xmp_xml, max_year=max_year)
        text_dt = extract_text_date((page_text or "")[:6000], max_year=max_year)
        url_dt = extract_url_date(url, max_year=max_year)
        info["pdf_creation_date"] = xmp.get("xmp_create") or cdate
        info["pdf_mod_date"] = xmp.get("xmp_modify") or mdate
        if xmp.get("xmp_publication"):
            info["published_at"] = xmp["xmp_publication"]
            info["date_source"] = "pdf_xmp_publication"
        elif xmp.get("xmp_dc_date"):
            info["published_at"] = xmp["xmp_dc_date"]
            info["date_source"] = "pdf_xmp_dc_date"
        elif text_dt:
            info["published_at"] = text_dt
            info["date_source"] = "pdf_text"
        elif url_dt:
            info["published_at"] = url_dt
            info["date_source"] = "url_path"
        elif info["pdf_creation_date"]:
            # Keep PDF creation date labeled explicitly rather than claiming editorial publication.
            info["date_source"] = "pdf_creation_metadata"
        if page_text and name:
            ev = extract_role_event_date(page_text, name, max_year=max_year)
            if ev:
                info["role_event_date"] = ev["date"]
            ey = extract_event_year(page_text, name, max_year=max_year)
            if ey:
                info["event_year"] = ey["date"]
        return info

    html_str = body.decode("utf-8", errors="ignore") if isinstance(body, (bytes, bytearray)) else str(body or "")
    # 1. Explicit HTML meta tags, JSON-LD datePublished, and <time datetime>.
    meta_dt = extract_published_date(html_str)
    if meta_dt and 1995 <= int(meta_dt[:4]) <= max_year:
        info["published_at"] = meta_dt
        info["date_source"] = "meta_jsonld"

    # 2. htmldate original and updated dates (covers OpenGraph, Dublin Core, bylines, URL, and HTML heuristics).
    try:
        from htmldate import find_date
        h_orig = find_date(
            html_str,
            url=url or None,
            original_date=True,
            extensive_search=True,
            max_date=f"{max_year}-12-31",
            outputformat="%Y-%m-%d",
        )
        h_upd = find_date(
            html_str,
            url=url or None,
            original_date=False,
            extensive_search=True,
            max_date=f"{max_year}-12-31",
            outputformat="%Y-%m-%d",
        )
        if not info["published_at"] and h_orig:
            if h_orig.endswith("-01-01"):
                # htmldate often turns footer copyright years like "© 2026" into YYYY-01-01.
                info["year_only_hint"] = h_orig[:4]
                info["date_source"] = "htmldate_year_hint"
            else:
                info["published_at"] = h_orig
                info["date_source"] = "htmldate_original"
        if h_upd and not h_upd.endswith("-01-01"):
            info["updated_at"] = h_upd
    except Exception:
        pass

    # 3. URL path date and full text (including <header> bylines, which full_html_text strips).
    if not info["published_at"]:
        url_dt = extract_url_date(url, max_year=max_year)
        if url_dt:
            info["published_at"] = url_dt
            info["date_source"] = "url_path"

    raw_text = page_text
    if not raw_text and body:
        try:
            soup = BeautifulSoup(body, "html.parser")
            for node in soup.select("script,style,nav,footer,form"):
                node.decompose()
            raw_text = clean(soup.get_text(" ", strip=True))[:12000]
        except Exception:
            raw_text = ""

    if not info["published_at"] and raw_text:
        text_dt = extract_text_date(raw_text[:8000], max_year=max_year)
        if text_dt:
            info["published_at"] = text_dt
            info["date_source"] = "text_dateline"

    # Drop updated_at if it is inverted or duplicates published_at.
    if info["updated_at"] and info["published_at"] and info["updated_at"] <= info["published_at"]:
        info["updated_at"] = None

    if raw_text and name:
        ev = extract_role_event_date(raw_text, name, max_year=max_year)
        if ev:
            info["role_event_date"] = ev["date"]
        ey = extract_event_year(raw_text, name, max_year=max_year)
        if ey:
            info["event_year"] = ey["date"]

    return info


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


def pdf_evidence_with_meta(body, name):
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
        data = json.loads(raw.stdout)
        pages = data.get("pages") or []
        meta = data.get("metadata") or {}
        xmp_xml = data.get("xmp_xml") or ""
    except (ValueError, KeyError, subprocess.SubprocessError):
        return [], {}, "", ""
    matched = [(i, text) for i, p in enumerate(pages, 1) if (text := passage(p, name))][:5]
    page1_text = clean(pages[0])[:6000] if pages else ""
    return matched, meta, xmp_xml, page1_text


def pdf_evidence(body, name):
    matched, _, _, _ = pdf_evidence_with_meta(body, name)
    return matched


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
