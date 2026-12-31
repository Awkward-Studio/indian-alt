"""Autonomous banker research agent with minimal tools and thin provenance tagging.

Unlike pi_session.py, this runner exposes no mid-loop verifier tool (no check_evidence,
compare_claims, or propose_claim) and never overrides the model's submitted status,
employer, title, or confidence. A thin post-submission tagger annotates each citation
with its actual origin (fetched page, PDF, search snippet, or unverified URL), whether
the host is an employer or reputed source, and whether the quote appears verbatim in
tool outputs seen during the session.
"""

import argparse
import ipaddress
import json
import os
import re
import socket
import time
import unicodedata
import zlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
import urllib3

from .evidence import (
    clean,
    domain,
    email_matches_firm,
    extract_clean_article,
    extract_document_dates,
    extract_public_work_contacts,
    extract_url_date,
    full_html_text,
    group_domains,
    html_evidence,
    is_business_email,
    owns,
    pdf_evidence_with_meta,
    usable,
)
from .pi_session import ROOT, archive_roster
from .research import Ledger, blocked_body, history, key
from ..directory_web import public_url

STUDIO_BASE = "http://192.168.1.35:1234"
OLLAMA_BASE = "http://127.0.0.1:11434"

# Directories and paywalled sites that consistently block automated HTTP reads.
# Use their Brave search snippets directly instead of wasting requests.
SNIPPET_ONLY_HOSTS = frozenset({
    "linkedin.com",
    "rocketreach.co",
    "zoominfo.com",
    "contactout.com",
    "signalhire.com",
    "aeroleads.com",
    "theorg.com",
    "crunchbase.com",
    "pitchbook.com",
    "zaubacorp.com",
    "filesure.in",
    "thecompanycheck.com",
    "mergr.com",
    "wiza.co",
    "profiles.crustdata.com",
    "simplywall.st",
    "ambitionbox.com",
    "indiamart.com",
    "trendlyne.com",
    "tracxn.com",
    "apollo.io",
    "datanyze.com",
    "salesql.com",
    "finalscout.com",
    "salesgear.io",
    "bebee.com",
    "scribd.com",
    "facebook.com",
    "instagram.com",
    "youtube.com",
})

REPUTED_EXTERNAL_HOSTS = frozenset({
    "linkedin.com",
    "rocketreach.co",
    "zoominfo.com",
    "contactout.com",
    "bloomberg.com",
    "reuters.com",
    "dealstreetasia.com",
    "vccircle.com",
    "economictimes.indiatimes.com",
    "livemint.com",
    "moneycontrol.com",
    "business-standard.com",
    "financialexpress.com",
    "indianexpress.com",
    "entrackr.com",
    "inc42.com",
    "yourstory.com",
    "forbesindia.com",
    "crunchbase.com",
    "pitchbook.com",
    "theorg.com",
    "equilar.com",
    "people.equilar.com",
    "mergr.com",
    "theofficialboard.com",
    "india.entrepreneur.com",
    "bwlegalworld.com",
    "law.asia",
})

PRESS_HOST_PARTS = (
    "dealstreetasia",
    "vccircle",
    "economictimes",
    "livemint",
    "moneycontrol",
    "business-standard",
    "financialexpress",
    "indianexpress",
    "entrackr",
    "inc42",
    "yourstory",
    "forbesindia",
    "entrepreneur.com",
    "bloomberg",
    "reuters",
    "bwlegalworld",
    "law.asia",
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_saved_evidence",
            "description": (
                "List already-cached snippets, move/namesake alerts, and prioritized fetchable URLs for this banker. "
                "Snippet-only directories and quarantined hosts are marked so you do not waste fetch_url calls on them."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": (
                "Search Brave Web Search for this banker. Use freshness='any' first so evergreen team "
                "and profile pages are not hidden, and 'py' or 'pm' only for follow-up recency checks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Brave search query"},
                    "freshness": {
                        "type": "string",
                        "enum": ["any", "pw", "pm", "py"],
                        "description": "Use 'any' for initial discovery",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": (
                "Fetch and extract clean text/markdown plus structured publication/creation dates "
                "(meta, htmldate, URL path, body dateline, PDF creation/XMP metadata) from one public URL or PDF. "
                "Prefer official employer_domain=true bio/team pages, reputed press, and MOVE_HINT URLs "
                "ahead of personal websites, blogs, or unrelated third-party pages."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Exact public https URL from tool output (never alter slugs)."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_urls",
            "description": (
                "Batch-fetch up to 4 promising public URLs or PDFs in a single turn after comparing "
                "all search result snippets. Returns clean article markdown/text and structured dates for each URL."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "urls": {
                        "type": "array",
                        "description": "1 to 4 exact public https URLs selected after comparing all snippets.",
                        "items": {"type": "string"},
                    },
                },
                "required": ["urls"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_result",
            "description": (
                "Submit your final JSON assessment for this banker. Include every required field (use [] for empty arrays, "
                "never null or omitted). A thin post-submission tagger annotates provenance without overriding your "
                "status, employer, title, or confidence."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "contact_id": {"type": "string"},
                    "name": {"type": "string"},
                    "recorded_firm": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["confirmed", "move", "needs_check", "conflict", "unresolved"],
                        "description": "Use 'confirmed' for legal-name, country, or group-entity variants of recorded_firm. Use 'move' only for a genuinely different parent company with career continuity.",
                    },
                    "current_employer": {
                        "type": "string",
                        "description": "ONE clean employer name only. Never concatenate multiple firms with slashes, never add labels like '(Conflicting)', never write 'Unknown'/'Needs Check'/'Multiple roles', and never put an unrelated non-IB namesake here on needs_check (use '' if no verified employer matches this banker, and list competing candidates in conflicts_or_risks).",
                    },
                    "current_title": {
                        "type": "string",
                        "description": "ONE exact clean designation only. Never concatenate multiple titles with slashes, never append bio text or headlines, and never write 'Unknown'/'Needs Check'/'needs_check' (use '' if unknown).",
                    },
                    "moved_from_recorded_firm": {
                        "type": "boolean",
                        "description": "True only when status='move' to a genuinely different parent company, not a legal suffix or group/division variant.",
                    },
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "url": {
                                    "type": "string",
                                    "description": "Exact unmodified URL from tool output.",
                                },
                                "source_type": {
                                    "type": "string",
                                    "enum": [
                                        "employer_page",
                                        "employer_snippet",
                                        "press_page",
                                        "press_snippet",
                                        "profile_snippet",
                                        "directory_page",
                                        "directory_snippet",
                                        "pdf",
                                    ],
                                },
                                "published_at": {
                                    "type": ["string", "null"],
                                    "description": "Explicit publication date shown in the source page/article, or JSON null (never the string 'null', never retrieved_on, and never a crawler timestamp from published_hint).",
                                },
                                "quote": {
                                    "type": "string",
                                    "description": "Short verbatim substring copied directly from THIS exact URL's tool output. Never paste a search snippet onto a fetched page/PDF URL, and never add, drop, or reorder words.",
                                },
                            },
                            "required": ["url", "source_type", "quote"],
                        },
                    },
                    "past_roles": {
                        "type": "array",
                        "description": "REQUIRED JSON array (always pass [] if none; never omit or use null). Include prior employers or superseded roles only. NEVER include current_employer (or any legal/group variant of it). NEVER write 'Present', 'Current', 'now', or 'to date' in period (use '' when end date is unknown). Leave unknown title/period as '' (never 'N/A' or '[Unknown]').",
                        "items": {
                            "type": "object",
                            "properties": {
                                "employer": {"type": "string"},
                                "title": {"type": "string"},
                                "period": {"type": "string"},
                                "source_url": {"type": "string"},
                            },
                            "required": ["employer"],
                        },
                    },
                    "education": {
                        "type": "array",
                        "description": "REQUIRED JSON array (always pass [] if none; never write placeholders like '[Degree/University not explicitly mentioned]'). Include every school, degree, or certification mentioned.",
                        "items": {"type": "string"},
                    },
                    "reasoning": {"type": "string"},
                    "conflicts_or_risks": {
                        "type": "array",
                        "description": "List competing profiles, namesakes, dual active roles, or unresolved doubts here instead of cramming them into current_employer/current_title.",
                        "items": {"type": "string"},
                    },
                    "contact_info": {
                        "type": "object",
                        "description": "Publicly published business contact info found verbatim in fetched pages/PDFs or snippets. Never guess email patterns and never include personal emails or private phone numbers.",
                        "properties": {
                            "work_email": {"type": "string", "description": "Exact business email published in tool output, or '' if none."},
                            "work_email_source_url": {"type": "string", "description": "Exact URL where work_email appeared, or ''."},
                            "work_email_quote": {"type": "string", "description": "Short verbatim snippet showing work_email, or ''."},
                            "linkedin_url": {"type": "string", "description": "Verified public https://www.linkedin.com/in/... URL for this exact banker, or ''."},
                            "location": {"type": "string", "description": "Office city/location stated in the source, or ''."},
                        },
                    },
                },
                "required": [
                    "contact_id",
                    "name",
                    "recorded_firm",
                    "status",
                    "current_employer",
                    "current_title",
                    "moved_from_recorded_firm",
                    "confidence",
                    "evidence",
                    "past_roles",
                    "education",
                    "reasoning",
                ],
            },
        },
    },
]

SYSTEM_PROMPT = """You are a thorough autonomous investment-banking directory researcher.
Your job is to verify a banker's current employer and exact current designation as of today, detect whether they moved away from their recorded firm, and submit the final JSON via submit_result.

Research workflow:
1. Start by calling list_saved_evidence to inspect ALL deduplicated search result snippets, alerts, and fetchable_primary_urls.
2. Compare EVERY relevant search result's title, snippet, and published_hint BEFORE opening pages. If search_web is available and evidence is thin, ambiguous, or shows possible namesakes, call search_web with freshness='any' first (and 'py'/'pm' only for follow-up recency checks), then compare all new and saved snippets together.
3. Open the 2 to 4 most informative fetchable URLs together using fetch_urls (or fetch_url for a single URL) in this priority order:
   (a) reputed financial press or MOVE_HINT articles about the banker,
   (b) official employer_domain=true team, bio, leadership pages, or PDFs on the recorded firm's domain,
   (c) other named industry profiles.
   Prefer official employer_domain pages ahead of personal websites, blogs, or unrelated third-party sites that often belong to a namesake. Never invent URLs or modify URL slugs.
4. Read the structured `dates` object returned by fetch_url/fetch_urls (`published_at`, `updated_at`, `year_only_hint`, `pdf_creation_date`, `pdf_mod_date`, `role_event_date`, `event_year`, `date_source`). Weight NEWER dated evidence more heavily when deciding `current_employer`, `current_title`, and whether a move happened (compare exact dates, `role_event_date`, and explicit tenure like "2025 - now" — while still verifying identity continuity so a newer page about a namesake NEVER replaces the real banker). Do NOT discard older dated sources: mine older press releases, team bios, deal cards, and PDFs for `past_roles` (prior employers, superseded titles, historical deal affiliations) and `education` (degrees, universities, certifications). Treat `year_only_hint` as a rough copyright/year clue, not an exact publication date.
5. "Snippet-only" ONLY means do not call fetch_url or include them inside fetch_urls (skip LinkedIn, RocketReach, ZoomInfo, ContactOut, Tracxn, Apollo, Datanyze, Scribd — keep all fetch_urls slots for `fetchable: true` URLs). Their titles and snippets ARE valid evidence — cite them directly!

Namesake and move discipline:
- Before treating ANY external profile or article as a move or a conflict, verify career-history overlap with recorded_firm (prior firm, investment-banking/M&A/PE/VC sector, city, or education).
- Law firm partners, IT/software engineers, AI trainers, oil/gas executives, mutual fund celebrities, corporate strategy managers, and unrelated startup founders with the same name and NO career link to recorded_firm are NAMESAKES. Do NOT treat a namesake as a move or as a reason to doubt a verified banker bio on the recorded firm's domain — note the namesake in conflicts_or_risks instead.
- If a banker genuinely moved to a different parent company with verified continuity (for example "360 ONE Capital brought on board a veteran banker from Kotak Investment Banking"), set status='move', moved_from_recorded_firm=true, put the new employer and title in current_employer and current_title, cite the NEW role, and put recorded_firm in past_roles.
- Do NOT mark status='move' when current_employer is only a legal-name, country, or group/division variant of recorded_firm. Examples that are status='confirmed' with moved_from_recorded_firm=false:
  * SAMVEDANAM vs SAMVEDANAM Consulting and Learning Solutions Private Limited
  * Rothschild vs Rothschild & Co
  * Grant Thornton vs Grant Thornton Bharat
  * Lastaki vs Lastaki Advisors
  * Systematix Corporate Services vs Systematix Group
  * Ambit Pvt. Ltd. vs Ambit Finvest
  * Dexter Capital vs Dexter Capital Advisors
  * Avataar VC vs Avataar Venture Partners
  * New Age Financial Advisory vs New Age Financial Advisory Pvt

Evidence, field hygiene, and submission rules:
- Count official employer domains, LinkedIn, RocketReach, ZoomInfo, ContactOut, Equilar, VCCircle, DealStreetAsia, Mint, and Economic Times as reputed sources.
- Only use status='confirmed' or status='move' when supported by EITHER (a) at least 2 independent hosts/sources agreeing on the current employer and title, OR (b) a reputed press or official employer source clearly stating the banker, current employer, and exact current title (with continuity verified for a move).
- On status='needs_check': keep ONE clean employer/title for the banker if known, or use "" when no verified source links to the banker. NEVER write "Unknown", "Needs Check", "needs_check", "Multiple roles identified", or slash-joined lists like "Firm A / Firm B (Conflicting)" in current_employer or current_title. NEVER put an unrelated non-IB namesake (like an IT engineer or lawyer) into current_employer. List competing candidates inside conflicts_or_risks and reasoning.
- Put only the exact clean designation in current_title. Do not append bio text, hobbies, or page headlines.
- Copy every evidence quote verbatim from the EXACT URL listed in that evidence item. Do NOT paste a search snippet onto a fetched page or PDF URL, and do NOT add, drop, or reorder words across snippets.
- Set published_at to JSON null (never the string "null") unless the source explicitly shows a publication date. NEVER copy retrieved_on or a LinkedIn/directory crawler timestamp from published_hint into published_at.
- Always include past_roles as a JSON array ([] if none; never omit or pass null). Include only prior or superseded roles. NEVER put current_employer (or its legal/group variant) in past_roles, and NEVER write "Present", "Current", "now", or "to date" in period. Use "" for unknown title or period (never "N/A" or "[Unknown]").
- Always include education as a JSON array ([] if none; never write placeholder strings like "[Degree/University not explicitly mentioned]").
- Populate optional `contact_info` with publicly published work contact info (`work_email`, `work_email_source_url`, `work_email_quote`, `linkedin_url`, `location`) when seen verbatim in `public_work_contacts` or snippets — especially a new work email after a firm change. Never guess email patterns like first.last@firm.com and never include personal emails (gmail/yahoo/outlook) or private phone numbers.
- If submit_result returns accepted=false, your submission was REJECTED and NOT saved. Follow its instructions and call fetch_url or submit_result again as a tool call (do not print raw JSON in plain text).
- Keep thinking concise and decisive."""


MOVE_SIGNAL_RE = re.compile(
    r"\b(?:brought on board|joins|joined|appointed|appoints|elevated|elevates|named|moves to|moved to|ropes in|hires|hired|steps down|leaves|left|departs|former|formerly at|previous roles? (?:at|with)|prior roles? (?:at|with)|earlier (?:at|with)|ex[- ])\b",
    re.I,
)

NON_IB_ROLE_RE = re.compile(
    r"\b(?:law firm|advocate|litigation|trilegal|shardul amarchand|amarchand|cyril amarchand|khaitan & co|azb & partners|dentons|indian oil|iocl|oil corp|bajaj capital|network|software engineer|technical lead|chief technology officer|\bcto\b|ai-ml|ehs|teacher|retired|mutual fund|vanguard|hone health|nobroker|motherson)\b",
    re.I,
)

ENTITY_SUFFIX_RE = re.compile(
    r"\b(?:pvt|private|ltd|limited|llp|inc|india|bharat|global|advisory|advisors|corporate|capital|financial|services|group|co|holdings|ventures)\b"
)


def url_cmp_key(url):
    """Canonical URL key for matching snippets/pages across www, regional LinkedIn subdomains, and trailing slashes."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower().removeprefix("www.")
    if re.fullmatch(r"[a-z]{2}\.linkedin\.com", host):
        host = "linkedin.com"
    path = (parts.path or "").rstrip("/").lower()
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{path}{query}"


_GENERIC_FIRM_TOKENS = frozenset({
    "india", "indian", "new", "blue", "first", "global", "national", "united", "south", "north", "east", "west",
    "bank", "banking", "finance", "financial", "capital", "partners", "advisors", "advisory", "group", "corp",
})


def _firm_match_terms(firm_name):
    core = entity_core(firm_name)
    terms = []
    if core:
        terms.append(core)
    parts = [p for p in core.split() if len(p) >= 4 and p not in _GENERIC_FIRM_TOKENS]
    if parts and parts[0] not in terms:
        terms.append(parts[0])
    return terms


def entity_core(name):
    cleaned = norm_cmp(name)
    cleaned = ENTITY_SUFFIX_RE.sub(" ", cleaned)
    return " ".join(cleaned.split())


def is_same_entity_variant(recorded_firm, current_employer):
    rec_core = entity_core(recorded_firm)
    cur_core = entity_core(current_employer)
    if not rec_core or not cur_core:
        return False
    return rec_core == cur_core or rec_core in cur_core or cur_core in rec_core


def linkedin_profile_slug(url):
    u = url_cmp_key(url)
    m = re.search(r"linkedin\.com/in/([^/?#]+)", u)
    return m.group(1) if m else ""


def quote_matches_source(quote, source_text):
    """Verify verbatim quote or ellipsis-separated segments appear in source_text (no bag-of-words fallback)."""
    raw_q = unicodedata.normalize("NFKC", str(quote or "")).strip()
    t_norm = norm_cmp(source_text)
    if not raw_q or not t_norm:
        return False
    q_norm = norm_cmp(raw_q)
    if not q_norm:
        return False
    if q_norm in t_norm:
        return True
    segments = [norm_cmp(seg) for seg in re.split(r"…|\.\.\.", raw_q)]
    segments = [s for s in segments if len(s.split()) >= 2]
    if not segments:
        return False
    if len(segments) == 1:
        return segments[0] in t_norm
    pos = 0
    matched_words = 0
    for seg in segments:
        idx = t_norm.find(seg, pos)
        if idx < 0:
            return False
        pos = idx + len(seg)
        matched_words += len(seg.split())
    return matched_words >= 4


def host_of(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def is_snippet_only(url):
    h = host_of(url)
    return any(h == d or h.endswith("." + d) for d in SNIPPET_ONLY_HOSTS)


def is_reputed(url, firm):
    if owns(url, firm):
        return True
    h = host_of(url)
    return any(h == d or h.endswith("." + d) for d in REPUTED_EXTERNAL_HOSTS)


def norm_cmp(text):
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = t.replace("…", " ").replace("...", " ")
    t = re.sub(r"[^a-z0-9]+", " ", t.lower())
    return " ".join(t.split())


def _decode_bounded_body(raw, content_encoding, max_bytes):
    """Safely decode identity, gzip, or deflate response bodies with a strict size cap."""
    enc = (content_encoding or "identity").split(",")[0].strip().lower()
    if enc in ("", "identity"):
        return "ok", raw[:max_bytes]
    if enc in ("gzip", "x-gzip"):
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif enc == "deflate":
        decomp = zlib.decompressobj(zlib.MAX_WBITS)
    else:
        return "unsupported_encoding", b""
    try:
        out = decomp.decompress(raw, max_bytes)
        if not decomp.eof:
            out += decomp.flush(max(0, max_bytes - len(out)))
        return "ok", out[:max_bytes]
    except zlib.error:
        return "decode_error", b""


def polite_fetch_resource(url, *, pdf=False, allowed_hosts=None):
    """Fetch a public HTTPS URL with honest standard headers, gzip/deflate, IPv4/IPv6 fallback, and same-site/group redirects."""
    seen = set()
    max_bytes = 10_000_000 if pdf else 2_500_000
    headers = {
        "User-Agent": "IndiaAlternativesDirectoryResearch/1.0 (+public-verification)",
        "Accept": "application/pdf,*/*;q=0.8" if pdf else "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }
    group_set = {str(h).lower().removeprefix("www.") for h in (allowed_hosts or ()) if h}
    for _ in range(4):
        if url in seen:
            return "redirect_loop", b""
        seen.add(url)
        if not public_url(url) or public_url(url) != url:
            return "invalid_url", b""
        if is_snippet_only(url):
            return "snippet_only", b""
        u = urlsplit(url)
        try:
            addresses = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
            ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
            if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
                return "blocked_address", b""
            # Try IPv4 first, then IPv6 if available (deduped, max 2 attempts).
            candidates = []
            seen_ver = set()
            for ip in sorted(ips, key=lambda i: i.version):
                if ip.version not in seen_ver:
                    seen_ver.add(ip.version)
                    candidates.append(ip)
            hdrs = {**headers, "Host": u.hostname}
            last_err = None
            response_outcome = None
            for ip in candidates[:2]:
                try:
                    with urllib3.HTTPSConnectionPool(
                        str(ip),
                        port=443,
                        server_hostname=u.hostname,
                        assert_hostname=u.hostname,
                        cert_reqs="CERT_REQUIRED",
                    ) as pool:
                        target_path = (u.path or "/") + (f"?{u.query}" if u.query else "")
                        with pool.urlopen(
                            "GET",
                            target_path,
                            headers=hdrs,
                            redirect=False,
                            retries=False,
                            preload_content=False,
                            timeout=urllib3.Timeout(connect=6, read=15),
                        ) as r:
                            if r.status in (301, 302, 303, 307, 308):
                                target = urljoin(url, r.headers.get("Location", ""))
                                target_norm = public_url(target)
                                if not target_norm:
                                    response_outcome = ("redirect_blocked", b"")
                                    break
                                cur_h = host_of(url)
                                tgt_h = host_of(target_norm)
                                same_site = tgt_h == cur_h
                                same_group = bool(group_set and cur_h in group_set and tgt_h in group_set)
                                if not (same_site or same_group):
                                    response_outcome = ("redirect_blocked", b"")
                                    break
                                response_outcome = ("redirect", target_norm)
                                break
                            if r.status != 200:
                                response_outcome = (str(r.status), b"")
                                break
                            mime = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
                            if pdf and mime not in ("application/pdf", "application/octet-stream"):
                                response_outcome = ("unsupported_type", b"")
                                break
                            if not pdf and mime not in ("text/html", "application/xhtml+xml", "text/plain", ""):
                                response_outcome = ("unsupported_type", b"")
                                break
                            raw = r.read(max_bytes, decode_content=False)
                            response_outcome = _decode_bounded_body(
                                raw,
                                r.headers.get("Content-Encoding", "identity"),
                                max_bytes,
                            )
                            break
                except (OSError, urllib3.exceptions.HTTPError, ValueError) as exc:
                    last_err = exc
                    continue
            if response_outcome is None:
                return ("fetch_error" if last_err else "fetch_error"), b""
            if response_outcome[0] == "redirect":
                url = response_outcome[1]
                continue
            return response_outcome
        except (OSError, urllib3.exceptions.HTTPError, ValueError):
            return "fetch_error", b""
    return "redirect_limit", b""


def _is_placeholder(val):
    s = norm_cmp(val)
    if not s:
        return True
    return s in ("unknown", "n a", "na", "none", "null", "needs check", "multiple roles identified") or s.startswith(
        ("multiple roles", "multiple potential", "needs check")
    )


def tag_submission(submitted, fetched_pages, fetched_pdfs, seen_snippets, firm, *, search_dates=None):
    """Annotate submitted evidence provenance without overriding model verdict or confidence."""
    if not isinstance(submitted, dict):
        return {
            "tagged_evidence": [],
            "provenance_summary": {
                "basis_kind": "no_submission",
                "has_unverified_evidence": True,
                "verified_quotes": 0,
                "unmatched_quotes": 0,
                "meets_confirmation_bar": False,
            },
        }
    items = submitted.get("evidence") or []
    cur_emp = str(submitted.get("current_employer") or "").strip()
    rec_firm = str(submitted.get("recorded_firm") or firm or "").strip()
    rec_core = entity_core(rec_firm)
    rec_terms = _firm_match_terms(rec_firm)
    is_move = (
        bool(submitted.get("moved_from_recorded_firm"))
        or submitted.get("status") == "move"
        or (
            bool(cur_emp)
            and bool(rec_firm)
            and not _is_placeholder(cur_emp)
            and not is_same_entity_variant(rec_firm, cur_emp)
        )
    )

    pdf_map = {}
    for k, v in (fetched_pdfs or {}).items():
        ck = url_cmp_key(k)
        pdf_map[ck] = (pdf_map.get(ck, "") + "\n" + str(v or "")).strip()
    page_map = {}
    for k, v in (fetched_pages or {}).items():
        ck = url_cmp_key(k)
        page_map[ck] = (page_map.get(ck, "") + "\n" + str(v or "")).strip()
    snip_map = {}
    for k, v in (seen_snippets or {}).items():
        ck = url_cmp_key(k)
        snip_map[ck] = (snip_map.get(ck, "") + "\n" + str(v or "")).strip()

    tagged = []
    counts = {
        "fetched_employer_pages": 0,
        "fetched_pdfs": 0,
        "employer_snippets": 0,
        "external_fetched_pages": 0,
        "external_snippets": 0,
        "unverified_urls": 0,
        "reputed_sources": 0,
        "verified_quotes": 0,
        "unmatched_quotes": 0,
    }
    seen_ev_keys = set()
    dup_ev_count = 0
    li_slugs = set()
    move_continuity_verified = False
    search_date_set = set(search_dates or ())
    suspected_pub_dates = []
    null_string_pub_dates = 0

    for ev in items:
        if not isinstance(ev, dict):
            continue
        url = str(ev.get("url") or "").strip()
        u_norm = public_url(url) or url
        u_key = url_cmp_key(u_norm)
        if u_key:
            if u_key in seen_ev_keys:
                dup_ev_count += 1
            else:
                seen_ev_keys.add(u_key)
        slug = linkedin_profile_slug(u_norm)
        if slug:
            li_slugs.add(slug)
        pa = ev.get("published_at")
        if isinstance(pa, str):
            pa_s = pa.strip()
            if pa_s.lower() in ("null", "none", "n/a", ""):
                null_string_pub_dates += 1
            elif pa_s[:10] in search_date_set:
                suspected_pub_dates.append(pa_s)

        quote = str(ev.get("quote") or "").strip()
        rec_emp_dom = owns(u_norm, rec_firm)
        sub_emp_dom = bool(cur_emp) and owns(u_norm, cur_emp)
        emp = rec_emp_dom or sub_emp_dom
        rep = emp or is_reputed(u_norm, rec_firm)
        h = host_of(u_norm)
        if re.fullmatch(r"[a-z]{2}\.linkedin\.com", h):
            h = "linkedin.com"
        is_profile = "linkedin.com" in h and "/in/" in urlsplit(u_norm).path.lower()
        is_press = any(d in h for d in PRESS_HOST_PARTS)

        if u_key in pdf_map:
            origin = "fetched_pdf"
            exact_type = "pdf"
            source_text = pdf_map[u_key]
            counts["fetched_pdfs"] += 1
        elif u_key in page_map:
            origin = "fetched_page"
            source_text = page_map[u_key]
            if emp:
                exact_type = "employer_page"
                counts["fetched_employer_pages"] += 1
            elif is_press:
                exact_type = "press_page"
                counts["external_fetched_pages"] += 1
            else:
                exact_type = "directory_page"
                counts["external_fetched_pages"] += 1
        elif u_key in snip_map:
            origin = "search_snippet"
            source_text = snip_map[u_key]
            if emp:
                exact_type = "employer_snippet"
                counts["employer_snippets"] += 1
            elif is_profile:
                exact_type = "profile_snippet"
                counts["external_snippets"] += 1
            elif is_press:
                exact_type = "press_snippet"
                counts["external_snippets"] += 1
            else:
                exact_type = "directory_snippet"
                counts["external_snippets"] += 1
        else:
            origin = "unverified_url"
            source_text = ""
            exact_type = str(ev.get("source_type") or "unknown")
            counts["unverified_urls"] += 1

        if rep and origin != "unverified_url":
            counts["reputed_sources"] += 1

        quote_ok = quote_matches_source(quote, source_text)
        if quote_ok:
            counts["verified_quotes"] += 1
            if is_move and not rec_emp_dom and rec_terms:
                blob_norm = norm_cmp(source_text)
                if any(t in blob_norm for t in rec_terms):
                    move_continuity_verified = True
        else:
            counts["unmatched_quotes"] += 1

        tagged.append({
            **ev,
            "url_key": u_key,
            "canonical_host": h,
            "origin": origin,
            "exact_source_type": exact_type,
            "employer_domain": emp,
            "recorded_employer_domain": rec_emp_dom,
            "submitted_employer_domain": sub_emp_dom,
            "reputed_source": rep,
            "quote_verified": quote_ok,
        })

    if is_move and not move_continuity_verified and rec_terms:
        cur_core = entity_core(cur_emp)
        for blob in list(page_map.values()) + list(snip_map.values()):
            b_norm = norm_cmp(blob)
            if any(t in b_norm for t in rec_terms) and cur_core and cur_core in b_norm:
                move_continuity_verified = True
                break

    verified_hosts = sorted({
        ev.get("canonical_host")
        for ev in tagged
        if ev.get("quote_verified") and ev.get("canonical_host")
    })
    reputed_verified_hosts = sorted({
        ev.get("canonical_host")
        for ev in tagged
        if ev.get("quote_verified") and ev.get("reputed_source") and ev.get("canonical_host")
    })
    unique_reputed_hosts = len(reputed_verified_hosts)

    if counts["fetched_employer_pages"] or counts["fetched_pdfs"]:
        basis_kind = "official_page_backed"
    elif counts["employer_snippets"] and unique_reputed_hosts >= 2:
        basis_kind = "employer_and_external_snippets"
    elif counts["employer_snippets"]:
        basis_kind = "employer_snippet_backed"
    elif counts["external_fetched_pages"] and counts["external_snippets"] and unique_reputed_hosts >= 2:
        basis_kind = "multi_reputed_pages_and_snippets"
    elif counts["external_fetched_pages"] >= 2 and unique_reputed_hosts >= 2:
        basis_kind = "multi_reputed_pages"
    elif counts["external_fetched_pages"] >= 1 and unique_reputed_hosts >= 1:
        basis_kind = "reputed_page_backed"
    elif unique_reputed_hosts >= 2:
        basis_kind = "multi_reputed_snippets"
    elif unique_reputed_hosts == 1:
        basis_kind = "single_host_reputed_snippets" if counts["reputed_sources"] >= 2 else "single_reputed_source"
    else:
        basis_kind = "weak_or_unverified"

    counts["basis_kind"] = basis_kind
    counts["unique_evidence_urls"] = len(seen_ev_keys)
    counts["duplicate_evidence_urls"] = dup_ev_count
    counts["unique_reputed_hosts"] = unique_reputed_hosts
    counts["linkedin_profile_slugs"] = sorted(li_slugs)
    counts["same_entity_or_group_hint"] = bool(
        is_move and is_same_entity_variant(rec_firm, cur_emp)
    )
    counts["move_continuity_verified"] = bool(not is_move or move_continuity_verified)

    namesake_flags = []
    title_emp_blob = f"{cur_emp} {submitted.get('current_title') or ''}"
    if is_move and not counts["same_entity_or_group_hint"]:
        if not move_continuity_verified:
            namesake_flags.append(
                f"No evidence ties {cur_emp!r} back to recorded firm {rec_firm!r}."
            )
        if NON_IB_ROLE_RE.search(title_emp_blob) and not NON_IB_ROLE_RE.search(rec_firm):
            namesake_flags.append(
                f"Submitted role/employer ({title_emp_blob.strip()!r}) matches non-IB domain keywords."
            )
    if len(li_slugs) >= 2:
        namesake_flags.append(
            f"Evidence cites {len(li_slugs)} distinct LinkedIn /in/ slugs; verify they are not namesakes or 'people also viewed' sidebars."
        )
    counts["possible_namesake_flags"] = namesake_flags

    past_issues = []
    cur_core = entity_core(cur_emp)
    for pr in submitted.get("past_roles") or []:
        if not isinstance(pr, dict):
            continue
        pe = str(pr.get("employer") or "").strip()
        per = str(pr.get("period") or "").strip()
        if pe and cur_core and entity_core(pe) == cur_core:
            past_issues.append(f"past_roles duplicates current_employer: {pe}")
        if re.search(r"\b(?:present|current|now|to\s+date)\b", per, re.I):
            past_issues.append(f"past_roles entry marked active ({per!r}): {pe}")
    counts["past_roles_issues"] = past_issues

    placeholder_fields = [
        fld for fld in ("current_employer", "current_title")
        if _is_placeholder(submitted.get(fld))
    ]
    counts["placeholder_fields"] = placeholder_fields
    counts["suspected_search_date_as_published"] = sorted(set(suspected_pub_dates))
    counts["null_string_published_at_count"] = null_string_pub_dates

    rec_l = rec_firm.lower()
    cur_l = cur_emp.lower()
    missed_move_hints = []
    cur_core = entity_core(cur_emp)
    if (
        (submitted.get("status") == "confirmed" or not submitted.get("moved_from_recorded_firm"))
        and rec_terms
        and (any(t in cur_core for t in rec_terms) or (rec_l and rec_l in cur_l))
    ):
        alt = "|".join(re.escape(t) for t in rec_terms)
        prev_pat = re.compile(
            rf"(?:previous|prior|former|earlier)\s+roles?\s+(?:at|with)\s+(?:{alt})"
            rf"|brought\s+on\s+board[^.]{{0,80}}\bfrom\s+(?:{alt})"
            rf"|\b(?:joins|joined|moves\s+to|moved\s+to|appointed)\b[^.]{{0,80}}\bfrom\s+(?:{alt})",
            re.I,
        )
        for u, blob in (seen_snippets or {}).items():
            if prev_pat.search(norm_cmp(blob)) or prev_pat.search(blob):
                missed_move_hints.append(f"Snippet hints move from {firm}: {u}")
                break
    counts["possible_missed_move"] = bool(missed_move_hints)
    if missed_move_hints:
        counts["missed_move_hints"] = missed_move_hints

    has_reputed_press_or_official = bool(
        counts["fetched_employer_pages"]
        or counts["fetched_pdfs"]
        or counts["employer_snippets"]
        or any(
            ev.get("quote_verified") and ev.get("reputed_source")
            and ev.get("exact_source_type") in ("press_page", "press_snippet", "employer_page", "employer_snippet", "pdf")
            for ev in tagged
        )
    )
    counts["independent_verified_hosts"] = len(verified_hosts)
    counts["meets_confirmation_bar"] = bool(
        (has_reputed_press_or_official or len(verified_hosts) >= 2)
        and (not is_move or move_continuity_verified or counts["same_entity_or_group_hint"])
        and not (is_move and any("non-IB domain" in f for f in namesake_flags))
    )
    counts["has_unverified_evidence"] = bool(
        counts["unverified_urls"] > 0 or (items and counts["verified_quotes"] == 0)
    )

    ci = submitted.get("contact_info") if isinstance(submitted.get("contact_info"), dict) else {}
    work_email = str(ci.get("work_email") or "").strip().lower()
    email_url = str(ci.get("work_email_source_url") or "").strip()
    email_quote = str(ci.get("work_email_quote") or "").strip()
    email_src_key = url_cmp_key(email_url)
    email_blob = pdf_map.get(email_src_key) or page_map.get(email_src_key) or snip_map.get(email_src_key) or ""
    if work_email:
        counts["work_email_is_business"] = is_business_email(work_email)
        counts["work_email_matches_employer"] = bool(
            (cur_emp and email_matches_firm(work_email, cur_emp))
            or email_matches_firm(work_email, rec_firm)
        )
        counts["work_email_verified"] = bool(
            email_blob and work_email in email_blob.lower() and (not email_quote or quote_matches_source(email_quote, email_blob) or work_email in email_quote.lower())
        )
    li_out = str(ci.get("linkedin_url") or "").strip()
    if li_out:
        counts["linkedin_url_valid"] = bool(linkedin_profile_slug(li_out))
    return {"tagged_evidence": tagged, "provenance_summary": counts}


def ollama_unload_all(base_url=OLLAMA_BASE):
    try:
        r = requests.get(f"{base_url}/api/ps", timeout=5)
        for m in r.json().get("models", []):
            name = m.get("name")
            if name:
                requests.post(
                    f"{base_url}/api/generate",
                    json={"model": name, "keep_alive": 0},
                    timeout=15,
                )
        time.sleep(1)
    except Exception:
        pass


def load_roster():
    roster = {}
    for item in archive_roster():
        if isinstance(item, dict) and item.get("name"):
            roster[item["name"]] = item
        elif isinstance(item, tuple):
            for sub in item:
                if isinstance(sub, dict) and sub.get("name"):
                    roster[sub["name"]] = sub
                    break
    return roster


def _extract_json_submission(content):
    """Recover a complete submit_result JSON object if a small model prints it as plain text."""
    if not content or "{" not in content:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", content, re.S | re.I)
    raw = m.group(1) if m else content[content.find("{"):content.rfind("}") + 1]
    try:
        obj = json.loads(raw)
    except Exception:
        return None
    if (
        isinstance(obj, dict)
        and obj.get("status") in ("confirmed", "move", "needs_check", "conflict", "unresolved")
        and isinstance(obj.get("evidence"), list)
        and "current_employer" in obj
    ):
        return obj
    return None


def _chat_completion(
    backend,
    model,
    messages,
    *,
    tools=None,
    context=16384,
    max_tokens=1600,
    timeout=900,
    think=True,
    stream_fn=None,
):
    active_tools = tools if tools is not None else TOOLS
    effective_max = max(max_tokens, 3200) if think else max_tokens
    if backend == "ollama":
        use_stream = stream_fn is not None
        payload = {
            "model": model,
            "messages": messages,
            "tools": active_tools,
            "stream": use_stream,
            "think": bool(think),
            "keep_alive": "15m",
            "options": {
                "temperature": 0,
                "num_ctx": context,
                "num_predict": effective_max,
            },
        }
        if not use_stream:
            resp = requests.post(f"{OLLAMA_BASE}/api/chat", json=payload, timeout=timeout)
            if not resp.ok:
                raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:1000]}")
            data = resp.json()
            msg = data.get("message") or {}
            eval_n = data.get("eval_count") or 0
            eval_ns = data.get("eval_duration") or 0
            tps = round(eval_n / (eval_ns / 1e9), 2) if eval_ns else 0.0
            return (
                (msg.get("content") or "").strip(),
                msg.get("tool_calls") or [],
                data.get("prompt_eval_count", "?"),
                tps,
                (msg.get("thinking") or "").strip(),
            )
        thinking_parts = []
        content_parts = []
        tool_calls = []
        prompt_toks = "?"
        eval_n = 0
        eval_ns = 0
        active_kind = None
        with requests.post(f"{OLLAMA_BASE}/api/chat", json=payload, timeout=(15, timeout), stream=True) as resp:
            if not resp.ok:
                raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:1000]}")
            for raw_line in resp.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                chunk = json.loads(raw_line)
                if "error" in chunk:
                    raise RuntimeError(f"Ollama stream error: {chunk['error']}")
                msg = chunk.get("message") or {}
                th = msg.get("thinking") or ""
                if th:
                    if active_kind != "thinking":
                        stream_fn("\n  [thinking] " if active_kind else "  [thinking] ")
                        active_kind = "thinking"
                    thinking_parts.append(th)
                    stream_fn(th)
                co = msg.get("content") or ""
                if co:
                    if active_kind != "model":
                        stream_fn("\n  [model] " if active_kind else "  [model] ")
                        active_kind = "model"
                    content_parts.append(co)
                    stream_fn(co)
                if msg.get("tool_calls"):
                    tool_calls.extend(msg["tool_calls"])
                if chunk.get("done"):
                    prompt_toks = chunk.get("prompt_eval_count", prompt_toks)
                    eval_n = chunk.get("eval_count") or 0
                    eval_ns = chunk.get("eval_duration") or 0
        if active_kind:
            stream_fn("\n")
        tps = round(eval_n / (eval_ns / 1e9), 2) if eval_ns else 0.0
        return (
            "".join(content_parts).strip(),
            tool_calls,
            prompt_toks,
            tps,
            "".join(thinking_parts).strip(),
        )

    payload = {
        "model": model,
        "messages": messages,
        "tools": active_tools,
        "tool_choice": "auto",
        "temperature": 0,
        "max_tokens": effective_max,
        **({} if think else {"reasoning_effort": "none"}),
    }
    resp = requests.post(f"{STUDIO_BASE}/v1/chat/completions", json=payload, timeout=timeout)
    if not resp.ok:
        raise RuntimeError(f"LM Studio HTTP {resp.status_code}: {resp.text[:1000]}")
    data = resp.json()
    msg = data["choices"][0]["message"]
    usage = data.get("usage") or {}
    return (
        (msg.get("content") or "").strip(),
        msg.get("tool_calls") or [],
        usage.get("prompt_tokens", "?"),
        0.0,
        (msg.get("reasoning_content") or "").strip(),
    )


def _summarize_tool_result(name, result):
    if not isinstance(result, dict):
        return str(result)
    if "error" in result:
        return f"ERROR: {result['error']}"
    if name == "list_saved_evidence":
        return (
            f"ok | snippets={len(result.get('saved_snippets') or [])}/{result.get('total_unique_results', '?')} "
            f"fetchable_urls={len(result.get('fetchable_primary_urls') or [])} "
            f"prev_queries={len(result.get('previous_queries') or [])} "
            f"quarantined={result.get('quarantined_hosts') or []} "
            f"snippet_only={result.get('snippet_only_hosts') or []}"
        )
    if name == "search_web":
        hits = result.get("hits") or []
        return (
            f"ok | query={result.get('query')!r} cached={result.get('cached')} "
            f"hits={len(hits)} remaining_paid={result.get('remaining_paid_searches')} "
            f"quarantined={result.get('quarantined_hosts_in_results') or []}"
        )
    if name == "fetch_url":
        st = result.get("status")
        if st == "ok":
            txt = result.get("text") or ""
            d = result.get("dates") or {}
            return (
                f"ok | url={result.get('url')} kind={result.get('kind')} "
                f"cached={result.get('cached')} employer_domain={result.get('employer_domain')} "
                f"published_at={result.get('published_at')} src={d.get('date_source')} "
                f"pdf_created={d.get('pdf_creation_date')} chars={len(txt)}"
            )
        note = result.get("note") or ""
        return f"{st} | url={result.get('url')} {note}".strip()
    if name == "fetch_urls":
        pages = result.get("results") or []
        ok_n = sum(1 for p in pages if p.get("status") == "ok")
        dated_n = sum(1 for p in pages if p.get("published_at") or (p.get("dates") or {}).get("pdf_creation_date"))
        return f"ok | fetched={ok_n}/{len(pages)} dated={dated_n}"
    if name == "submit_result":
        return f"accepted={result.get('accepted')}"
    return "ok"


def _summarize_tool_args(name, args):
    if name == "submit_result" and isinstance(args, dict):
        return json.dumps({
            "status": args.get("status"),
            "current_employer": args.get("current_employer"),
            "current_title": args.get("current_title"),
            "moved_from_recorded_firm": args.get("moved_from_recorded_firm"),
            "confidence": args.get("confidence"),
            "past_roles": args.get("past_roles") or [],
            "education": args.get("education") or [],
            "evidence_urls": [e.get("url") for e in (args.get("evidence") or []) if isinstance(e, dict)],
            "reasoning": args.get("reasoning"),
        }, ensure_ascii=False)
    return json.dumps(args, ensure_ascii=False)


CLEAN_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "contact_id": {"type": "string"},
        "name": {"type": "string"},
        "recorded_firm": {"type": "string"},
        "status": {"type": "string", "enum": ["confirmed", "move", "needs_check", "conflict", "unresolved"]},
        "current_employer": {"type": "string"},
        "current_title": {"type": "string"},
        "moved_from_recorded_firm": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "source_type": {
                        "type": "string",
                        "enum": [
                            "employer_page",
                            "employer_snippet",
                            "press_page",
                            "press_snippet",
                            "profile_snippet",
                            "directory_page",
                            "directory_snippet",
                            "pdf",
                        ],
                    },
                    "published_at": {"type": ["string", "null"]},
                    "quote": {"type": "string"},
                },
                "required": ["url", "source_type", "published_at", "quote"],
            },
        },
        "past_roles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "employer": {"type": "string"},
                    "title": {"type": "string"},
                    "period": {"type": "string"},
                    "source_url": {"type": "string"},
                },
                "required": ["employer", "title", "period", "source_url"],
            },
        },
        "education": {"type": "array", "items": {"type": "string"}},
        "contact_info": {
            "type": "object",
            "properties": {
                "work_email": {"type": "string"},
                "work_email_source_url": {"type": "string"},
                "work_email_quote": {"type": "string"},
                "linkedin_url": {"type": "string"},
                "location": {"type": "string"},
            },
            "required": ["work_email", "work_email_source_url", "work_email_quote", "linkedin_url", "location"],
        },
        "reasoning": {"type": "string"},
        "conflicts_or_risks": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "contact_id",
        "name",
        "recorded_firm",
        "status",
        "current_employer",
        "current_title",
        "moved_from_recorded_firm",
        "confidence",
        "evidence",
        "past_roles",
        "education",
        "contact_info",
        "reasoning",
        "conflicts_or_risks",
    ],
}

CLEAN_PASS_SYSTEM = """You are a strict JSON formatter for an investment-banking contact directory.
Convert the raw research output into clean, application-ready JSON matching the required schema.

Rules (preserve the researcher's factual finding; clean formatting only):
1. Keep contact_id, name, recorded_firm, status, moved_from_recorded_firm, and confidence EXACTLY as given in the raw submission. NEVER change status from "move" to "confirmed" or vice versa.
2. Never invent URLs, quotes, dates, emails, employers, titles, past roles, or degrees. Only keep facts present in the raw output or provenance summary.
3. Deduplicate evidence items with the same URL (keep the strongest verified quote). Preserve exact verbatim quotes and URLs from the input.
4. Set published_at to JSON null unless a real publication date was present (never string "null", never "Unknown", never "N/A").
5. Keep current_employer and current_title as ONE clean string each (or "" if empty/placeholder like "Unknown", "Needs Check", "Multiple roles", or slash-joined lists — move competing names into conflicts_or_risks).
6. past_roles MUST be a JSON array ([] if none). Remove any entry whose employer matches current_employer (or its legal/group variant), or whose title is meaningless (like "Experience"). Clear any period containing "Present", "Current", "now", or "to date" to "". Replace "N/A" or "[Unknown]" with "".
7. education MUST be a JSON array ([] if none). Remove placeholder strings like "[Degree/University not explicitly mentioned]".
8. Keep contact_info fields as "" when absent or unverified. Never keep personal emails or guessed emails."""


def clean_submission_with_llm(
    contact,
    raw_submitted,
    raw_provenance,
    *,
    backend="ollama",
    model="gemma4:e4b",
    context=16384,
    timeout=180,
):
    """Run a fast, tool-free Stage 2 structured-JSON cleanup pass on Stage 1's autonomous output."""
    if not isinstance(raw_submitted, dict):
        return raw_submitted, {"enabled": True, "ok": False, "reason": "no_raw_submission"}
    t0 = time.monotonic()
    payload_input = {
        "target": {
            "contact_id": contact["id"],
            "name": contact["name"],
            "recorded_firm": contact["firm"],
        },
        "raw_submission": raw_submitted,
        "provenance_flags": {
            "basis_kind": (raw_provenance.get("provenance_summary") or {}).get("basis_kind"),
            "same_entity_or_group_hint": (raw_provenance.get("provenance_summary") or {}).get("same_entity_or_group_hint"),
            "past_roles_issues": (raw_provenance.get("provenance_summary") or {}).get("past_roles_issues"),
            "placeholder_fields": (raw_provenance.get("provenance_summary") or {}).get("placeholder_fields"),
            "possible_namesake_flags": (raw_provenance.get("provenance_summary") or {}).get("possible_namesake_flags"),
            "suspected_search_date_as_published": (raw_provenance.get("provenance_summary") or {}).get("suspected_search_date_as_published"),
            "verified_evidence_urls": [
                {"url": e.get("url"), "quote_verified": e.get("quote_verified"), "quote": e.get("quote")}
                for e in (raw_provenance.get("tagged_evidence") or [])
            ],
        },
    }
    messages = [
        {"role": "system", "content": CLEAN_PASS_SYSTEM},
        {"role": "user", "content": json.dumps(payload_input, ensure_ascii=False)},
    ]
    try:
        if backend == "ollama":
            resp = requests.post(
                f"{OLLAMA_BASE}/api/chat",
                json={
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "think": False,
                    "format": CLEAN_JSON_SCHEMA,
                    "keep_alive": "15m",
                    "options": {"temperature": 0, "num_ctx": min(context, 16384), "num_predict": 1600},
                },
                timeout=timeout,
            )
            if not resp.ok:
                raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:500]}")
            data = resp.json()
            text = ((data.get("message") or {}).get("content") or "").strip()
            eval_n = data.get("eval_count") or 0
            eval_ns = data.get("eval_duration") or 0
            tps = round(eval_n / (eval_ns / 1e9), 2) if eval_ns else 0.0
        else:
            resp = requests.post(
                f"{STUDIO_BASE}/v1/chat/completions",
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": 1600,
                    "response_format": {"type": "json_schema", "json_schema": {"name": "banker_submission", "schema": CLEAN_JSON_SCHEMA}},
                },
                timeout=timeout,
            )
            if not resp.ok:
                raise RuntimeError(f"LM Studio HTTP {resp.status_code}: {resp.text[:500]}")
            text = (resp.json()["choices"][0]["message"].get("content") or "").strip()
            tps = 0.0
        cleaned = json.loads(text)
        # Lock immutable identity keys and Stage 1's autonomous verdict fields so cleanup cannot flip move <-> confirmed.
        cleaned["contact_id"] = contact["id"]
        cleaned["name"] = contact["name"]
        cleaned["recorded_firm"] = contact["firm"]
        if raw_submitted.get("status") in ("confirmed", "move", "needs_check", "conflict", "unresolved"):
            cleaned["status"] = raw_submitted["status"]
        if isinstance(raw_submitted.get("moved_from_recorded_firm"), bool):
            cleaned["moved_from_recorded_firm"] = raw_submitted["moved_from_recorded_firm"]
        if raw_submitted.get("confidence") in ("high", "medium", "low"):
            cleaned["confidence"] = raw_submitted["confidence"]
        dt = round(time.monotonic() - t0, 1)
        return cleaned, {"enabled": True, "ok": True, "dt": dt, "tok_s": tps}
    except Exception as exc:
        dt = round(time.monotonic() - t0, 1)
        return raw_submitted, {"enabled": True, "ok": False, "dt": dt, "error": str(exc)[:300]}


def run_banker(
    contact,
    ledger,
    *,
    backend="ollama",
    model="gemma4:e2b",
    context=12288,
    max_turns=40,
    per_contact_paid=0,
    live=False,
    sess_dir=None,
    log_fn=print,
    stream_fn=None,
    label="",
    think=True,
    timeout=900,
    clean_pass=True,
    fresh_fetch=True,
):
    cid = contact["id"]
    name = contact["name"]
    firm = contact["firm"]
    t0 = time.monotonic()
    tag = f"{label} " if label else ""
    log_fn(f"\n========== {tag}{name} | {firm} | {backend}:{model} ==========")

    queries, pages = history(ROOT, cid)
    used_q = {key(q) for q in queries}
    local_blocked = {}
    fetched_pages = {}
    fetched_pdfs = {}
    seen_snippets = {}
    seen_search_dates = set()
    primary_urls_seen = []
    nudged_unread_primary = False
    last_rejection_msg = ""
    paid_used = 0
    tool_calls = 0
    errors = []
    submitted = None
    transcript_path = Path(sess_dir) / f"{cid}.transcript.jsonl" if sess_dir else None
    if transcript_path:
        transcript_path.parent.mkdir(parents=True, exist_ok=True)
        transcript_path.write_text("", encoding="utf-8")

    def write_ev(ev):
        if transcript_path:
            with transcript_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def is_blocked(url):
        h = host_of(url)
        if not h:
            return "invalid_host", 0
        if h in local_blocked:
            return local_blocked[h], 86400
        wait = ledger.delay("blocked:" + h)
        if wait > 0:
            return "quarantined", int(wait)
        return "", 0

    def record_snippet(u, title, desc):
        blob = " ".join(x for x in (title, desc) if x)
        prev = seen_snippets.get(u, "")
        seen_snippets[u] = (prev + "\n" + blob).strip() if prev else blob

    def handle_list_saved():
        snippets_by_key = {}
        urls_by_key = {}
        skipped_blocked = set()
        snippet_only_seen = set()
        name_l = name.lower()
        name_slug = re.sub(r"[^a-z0-9]+", "-", name_l).strip("-")
        name_compact = re.sub(r"[^a-z0-9]+", "", name_l)
        alerts = []

        for q, (stamp, hits) in sorted(queries.items(), key=lambda x: -x[1][0]):
            dt = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d")
            seen_search_dates.add(dt)
            for h in hits:
                u = public_url(h.get("url", ""))
                if not usable(u):
                    continue
                t_txt = clean(h.get("title") or "")[:140]
                d_txt = clean(h.get("description") or "")[:280]
                record_snippet(u, t_txt, d_txt)
                b_reason, _ = is_blocked(u)
                snip_only = is_snippet_only(u)
                if b_reason:
                    skipped_blocked.add(host_of(u))
                if snip_only:
                    snippet_only_seen.add(host_of(u))
                uk = url_cmp_key(u)
                blob = f"{t_txt} {d_txt}"
                blob_l = blob.lower()
                is_named = name_l in blob_l or name_slug in u.lower() or name_compact in u.lower()
                is_press = any(d in host_of(u) for d in PRESS_HOST_PARTS)
                has_move_sig = bool(MOVE_SIGNAL_RE.search(blob))
                entry = {
                    "url": u,
                    "title": t_txt,
                    "snippet": d_txt,
                    "retrieved_on": dt,
                    "published_hint": str(h.get("page_age") or h.get("age") or "")[:30] or None,
                    "employer_domain": owns(u, firm),
                    "reputed_source": is_reputed(u, firm),
                    "is_press": is_press,
                    "mentions_banker": is_named,
                    "has_move_signal": has_move_sig,
                    "fetchable": (not b_reason and not snip_only) and (live or u in pages),
                }
                prev = snippets_by_key.get(uk)
                if prev is None:
                    snippets_by_key[uk] = entry
                else:
                    prev_score = (int(prev["mentions_banker"]), int(prev["has_move_signal"]), len(prev["snippet"]), prev["retrieved_on"])
                    cur_score = (int(entry["mentions_banker"]), int(entry["has_move_signal"]), len(entry["snippet"]), entry["retrieved_on"])
                    if cur_score > prev_score:
                        snippets_by_key[uk] = entry
                if not b_reason and not snip_only and (live or u in pages):
                    u_entry = {
                        "url": u,
                        "title": t_txt,
                        "cached": u in pages and pages[u][1] == "ok",
                        "employer_domain": owns(u, firm),
                        "is_press": is_press,
                        "mentions_banker": is_named,
                        "has_move_signal": has_move_sig,
                        "published_hint": str(h.get("page_age") or h.get("age") or "")[:30] or None,
                    }
                    if uk not in urls_by_key or (u_entry["cached"] and not urls_by_key[uk]["cached"]):
                        urls_by_key[uk] = u_entry

        for u, (stamp, state, payload) in pages.items():
            if state != "ok" or is_snippet_only(u) or is_blocked(u)[0]:
                continue
            ul = u.lower()
            uk = url_cmp_key(u)
            if uk in urls_by_key:
                continue
            if owns(u, firm) or name_slug in ul or name_compact in ul:
                cached_title = "Cached page"
                if not urlsplit(u).path.lower().endswith(".pdf") and payload:
                    try:
                        raw = zlib.decompress(payload)[:16384]
                        m = re.search(rb"(?is)<title[^>]*>(.*?)</title>", raw)
                        if m:
                            t = clean(m.group(1).decode("utf-8", errors="replace"))
                            if t:
                                cached_title = t[:140]
                    except Exception:
                        pass
                record_snippet(u, cached_title, "")
                is_named = name_l in cached_title.lower() or name_slug in ul or name_compact in ul
                urls_by_key[uk] = {
                    "url": u,
                    "title": cached_title,
                    "cached": True,
                    "employer_domain": owns(u, firm),
                    "is_press": any(d in host_of(u) for d in PRESS_HOST_PARTS),
                    "mentions_banker": is_named,
                    "has_move_signal": bool(MOVE_SIGNAL_RE.search(cached_title)),
                    "published_hint": None,
                }

        def snip_sort_key(s):
            if s["mentions_banker"] and (s["is_press"] or s["has_move_signal"]):
                tier = 0
            elif s["mentions_banker"] and (s["employer_domain"] or s["reputed_source"]):
                tier = 1
            elif s["mentions_banker"]:
                tier = 2
            elif s["employer_domain"]:
                tier = 3
            else:
                tier = 4
            return (tier, 0 if s["fetchable"] else 1, -int(s["has_move_signal"]), -len(s["snippet"]))

        ranked_snips = sorted(snippets_by_key.values(), key=snip_sort_key)
        total_unique = len(ranked_snips)
        final_snips = []
        unnamed_emp = 0
        for s in ranked_snips:
            if not s["mentions_banker"] and s["employer_domain"]:
                if unnamed_emp >= 4:
                    continue
                unnamed_emp += 1
            final_snips.append(s)
            snip_cap = 100 if context >= 24576 else 45
            if len(final_snips) >= snip_cap:
                break

        def url_sort_key(entry):
            if entry["mentions_banker"] and (entry["is_press"] or entry["has_move_signal"]):
                tier = 0
            elif entry["mentions_banker"] and entry["employer_domain"]:
                tier = 1
            elif entry["mentions_banker"]:
                tier = 2
            elif entry["employer_domain"]:
                tier = 3
            else:
                tier = 4
            return (tier, 0 if entry["cached"] else 1, -int(entry["has_move_signal"]))

        ranked_urls = sorted(urls_by_key.values(), key=url_sort_key)[:40]

        non_ib_hits = 0
        rec_terms = _firm_match_terms(firm)
        for s in final_snips:
            blob = f"{s['title']} {s['snippet']}"
            if s["mentions_banker"] and s["has_move_signal"] and (s["is_press"] or s["reputed_source"]):
                b_norm = norm_cmp(blob)
                if any(t in b_norm for t in rec_terms):
                    alerts.append(f"MOVE_HINT: Read/check {s['url']} ({s['title'][:80]})")
            if s["mentions_banker"] and NON_IB_ROLE_RE.search(blob) and not NON_IB_ROLE_RE.search(firm):
                non_ib_hits += 1
        if non_ib_hits >= 1:
            alerts.append(
                f"NAMESAKE_WARNING: {non_ib_hits} saved snippet(s) match non-IB keywords; verify career history links to {firm} before marking a move."
            )

        for entry in ranked_urls:
            eu = entry["url"]
            if eu not in primary_urls_seen and entry["mentions_banker"]:
                primary_urls_seen.append(eu)

        # Keep full snippets on large contexts (>=24k); compact only when running tight contexts.
        if context >= 24576:
            snip_lim = 280
        else:
            snip_lim = 150 if len(final_snips) > 30 else (200 if len(final_snips) > 20 else 280)
        clean_snips = []
        for s in final_snips:
            row = {k: v for k, v in s.items() if k not in ("is_press", "mentions_banker", "has_move_signal")}
            if not row.get("published_hint"):
                url_dt = extract_url_date(row["url"])
                if url_dt:
                    row["published_hint"] = url_dt
            row["snippet"] = row["snippet"][:snip_lim]
            clean_snips.append(row)
        clean_urls = [
            {k: v for k, v in u.items() if k not in ("is_press", "mentions_banker", "has_move_signal")}
            for u in ranked_urls
        ]
        return {
            "recorded_firm": firm,
            "inferred_domain": domain(firm) or None,
            "previous_queries": list(queries.keys()),
            "total_unique_results": total_unique,
            "remaining_paid_searches": max(0, min(per_contact_paid - paid_used, ledger.remaining_paid(cid))) if live else 0,
            "quarantined_hosts": sorted(skipped_blocked),
            "snippet_only_hosts": sorted(snippet_only_seen),
            "alerts": alerts[:8],
            "note": (
                "Compare ALL deduplicated snippets first, then open the 2 to 4 most informative URLs with fetch_urls. "
                "Do NOT copy retrieved_on into published_at. Use published_at=null unless a real publication date appears in the source."
            ),
            "saved_snippets": clean_snips,
            "fetchable_primary_urls": clean_urls,
        }

    def handle_search(args):
        nonlocal paid_used
        q = str(args.get("query") or "").strip()
        freshness = str(args.get("freshness") or "any").strip()
        if freshness not in ("any", "pw", "pm", "py"):
            freshness = "any"
        if not q:
            return {"error": "Empty query"}
        if key(q) in used_q:
            for old_q, (stamp, hits) in queries.items():
                if key(old_q) == key(q):
                    return {
                        "query": old_q,
                        "cached": True,
                        "note": "Already searched; returning cached hits.",
                        "queries_attempted": list(queries.keys()),
                        "hits": hits[:12],
                    }
            return {"error": "Already tried", "queries_attempted": list(queries.keys())}
        if not live:
            return {"error": "Offline mode: live Brave searches are disabled. Use saved snippets and cached pages.", "remaining_paid_searches": 0}
        rem = min(per_contact_paid - paid_used, ledger.remaining_paid(cid))
        if rem <= 0:
            return {"error": "Paid search budget exhausted for this banker.", "remaining_paid_searches": 0}
        paid_used += 1
        hits = ledger.search(cid, q, freshness=freshness)
        stamp = time.time()
        queries[q] = (stamp, hits)
        used_q.add(key(q))
        cleaned = []
        skipped = set()
        for h in hits[:15]:
            u = public_url(h.get("url", ""))
            if not usable(u):
                continue
            t_txt = clean(h.get("title") or "")[:140]
            d_txt = clean(h.get("description") or "")[:280]
            record_snippet(u, t_txt, d_txt)
            b_reason, _ = is_blocked(u)
            snip_only = is_snippet_only(u)
            if b_reason:
                skipped.add(host_of(u))
            cleaned.append({
                "url": u,
                "title": t_txt,
                "snippet": d_txt,
                "published_hint": str(h.get("page_age") or h.get("age") or "")[:30] or extract_url_date(u),
                "employer_domain": owns(u, firm),
                "reputed_source": is_reputed(u, firm),
                "fetchable": not b_reason and not snip_only,
                **({"skip_reason": "snippet_only_directory"} if snip_only else ({"skip_reason": "host_quarantined"} if b_reason else {})),
            })
        return {
            "query": q,
            "freshness": freshness,
            "cached": False,
            "remaining_paid_searches": max(0, min(per_contact_paid - paid_used, ledger.remaining_paid(cid))),
            "quarantined_hosts_in_results": sorted(skipped),
            "hits": cleaned,
        }

    def handle_fetch(args, *, max_chars=4000):
        url = str(args.get("url") or "").strip()
        u_norm = public_url(url) or url
        if not usable(u_norm):
            return {"error": "Invalid or disallowed URL"}
        if is_snippet_only(u_norm):
            return {
                "url": u_norm,
                "status": "snippet_only",
                "note": "This directory is snippet-only. Cite its search snippet directly.",
            }
        h = host_of(u_norm)
        b_reason, wait_s = is_blocked(u_norm)
        if b_reason:
            return {
                "url": u_norm,
                "status": "quarantined",
                "host": h,
                "cooldown_seconds": wait_s,
                "note": f"Host {h} is quarantined. Do NOT retry any URL on {h}.",
            }
        pdf = urlsplit(u_norm).path.lower().endswith(".pdf")
        if u_norm in pages and not (live and fresh_fetch):
            stamp, state, payload = pages[u_norm]
            body = zlib.decompress(payload) if state == "ok" else b""
            cached = True
        elif not live:
            return {"url": u_norm, "status": "not_cached", "note": "Offline mode: page is not in cache. Use cached URLs or search snippets."}
        else:
            allowed = group_domains(firm) if owns(u_norm, firm) else None
            if fresh_fetch:
                state, body = polite_fetch_resource(u_norm, pdf=pdf, allowed_hosts=allowed)
                stamp = time.time()
                cached = False
                if state == "ok":
                    ledger.put("pdf" if pdf else "page", u_norm, state, body)
                elif u_norm in pages and pages[u_norm][1] == "ok" and state == "fetch_error":
                    stamp, state, payload = pages[u_norm]
                    body = zlib.decompress(payload)
                    cached = True
            else:
                state, body = ledger.page(
                    u_norm,
                    lambda link: polite_fetch_resource(link, pdf=pdf, allowed_hosts=allowed),
                    kind="pdf" if pdf else "page",
                )
                stamp = ledger.page_stamps.get(u_norm, time.time())
                cached = False
        if state in ("401", "403", "429", "access_blocked") or (state == "ok" and not pdf and blocked_body(body)):
            prev_blocks = ledger.db.execute(
                "SELECT count(*) FROM snapshots WHERE source IN ('403','429','access_blocked') AND lookup LIKE ?",
                (f"%{h}%",),
            ).fetchone()[0]
            ttl = 7 * 86400 if prev_blocks >= 2 else 86400
            ledger.pause("blocked:" + h, ttl)
            local_blocked[h] = "access_blocked"
            return {
                "url": u_norm,
                "status": "quarantined",
                "host": h,
                "cooldown_seconds": ttl,
                "note": f"Host {h} blocked access. Quarantined for {ttl // 3600}h. Do NOT retry any URL on {h}.",
            }
        if state != "ok":
            note = (
                f"Page returned {state} (removed or moved; check its search snippet or parent team page — this can be a move signal on a former employer)."
                if state in ("404", "410")
                else "Could not read page."
            )
            return {"url": u_norm, "status": state, "cached": cached, "note": note}
        if pdf:
            ev_pages, pdf_meta, xmp_xml, page1_text = pdf_evidence_with_meta(body, name)
            text = "\n\n".join(f"[Page {i}] {t}" for i, t in ev_pages)[:4000]
            work_contacts = extract_public_work_contacts(
                body, u_norm, pdf=True, firm=firm, page_text=page1_text + "\n" + text
            )
            date_info = extract_document_dates(
                body,
                u_norm,
                pdf=True,
                name=name,
                pdf_meta=pdf_meta,
                pdf_xmp_xml=xmp_xml,
                page_text=page1_text + "\n" + text,
            )
            email_lines = "\n" + " ".join(e["email"] + " " + e["quote"] for e in work_contacts["emails"]) if work_contacts["emails"] else ""
            fetched_pdfs[u_norm] = (text + email_lines).strip()
            return {
                "url": u_norm,
                "status": "ok",
                "kind": "pdf",
                "cached": cached,
                "employer_domain": owns(u_norm, firm),
                "published_at": date_info.get("published_at"),
                "dates": date_info,
                "public_work_contacts": work_contacts if (work_contacts["emails"] or work_contacts["linkedin_urls"]) else None,
                "pdf_metadata": {k: v for k, v in (pdf_meta or {}).items() if v} or None,
                "text": text or "(No matching text extracted from PDF)",
            }
        clean_md = extract_clean_article(body, u_norm, name=name, limit=12000)
        full = full_html_text(body)
        snippet_text, links = html_evidence(body, u_norm, name)
        work_contacts = extract_public_work_contacts(body, u_norm, pdf=False, firm=firm)
        date_info = extract_document_dates(body, u_norm, pdf=False, name=name)
        display_text = clean_md or full or snippet_text
        excerpt = display_text[:max_chars]
        if len(display_text) > max_chars:
            idx = display_text.lower().find(name.lower())
            if idx >= 0:
                start = max(0, idx - min(800, max_chars // 4))
                excerpt = display_text[start:start + max_chars]
        email_lines = "\n" + " ".join(e["email"] + " " + e["quote"] for e in work_contacts["emails"]) if work_contacts["emails"] else ""
        base_page_text = (clean_md + "\n" + full).strip() if clean_md else (full or snippet_text)
        fetched_pages[u_norm] = (base_page_text + email_lines).strip()
        out_links = (
            [l for l in links[:8] if not is_blocked(l)[0] and not is_snippet_only(l) and (live or l in pages)]
            if owns(u_norm, firm)
            else []
        )
        return {
            "url": u_norm,
            "status": "ok",
            "kind": "page",
            "cached": cached,
            "employer_domain": owns(u_norm, firm),
            "published_at": date_info.get("published_at"),
            "dates": date_info,
            "public_work_contacts": work_contacts if (work_contacts["emails"] or work_contacts["linkedin_urls"]) else None,
            "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d"),
            "text": excerpt,
            "employer_links": out_links,
        }

    def handle_fetch_many(args):
        raw_urls = args.get("urls") or []
        if not isinstance(raw_urls, list) or not raw_urls:
            return {"error": "Pass a non-empty list of 1 to 4 URLs in 'urls'."}
        deduped = []
        seen = set()
        for u in raw_urls:
            su = str(u or "").strip()
            if su and su not in seen:
                seen.add(su)
                deduped.append(su)
        per_page = 4000 if context >= 24576 else (2000 if len(deduped) >= 3 else 3000)
        results = [handle_fetch({"url": u}, max_chars=per_page) for u in deduped[:4]]
        return {"results": results}

    def validate_submit(args):
        nonlocal nudged_unread_primary, last_rejection_msg, submitted
        unread_primary = [
            u for u in primary_urls_seen
            if u not in fetched_pages and u not in fetched_pdfs and not is_blocked(u)[0]
        ]
        if (
            not nudged_unread_primary
            and unread_primary
            and not fetched_pages
            and not fetched_pdfs
        ):
            nudged_unread_primary = True
            last_rejection_msg = (
                f"Unread primary pages exist. Call fetch_url on one of {unread_primary[:3]} "
                "before calling submit_result again."
            )
            return {
                "accepted": False,
                "error": (
                    "REJECTED (nothing was saved): Unread primary pages exist for this banker. "
                    "Call fetch_url on at least the most relevant page below before calling submit_result "
                    "so you do not miss a move or current team bio."
                ),
                "unread_primary_urls": unread_primary[:5],
            }
        last_rejection_msg = ""
        submitted = args
        return {"accepted": True, "note": "Submitted; provenance tagger will annotate citations."}

    active_tools = TOOLS if (live and per_contact_paid > 0) else [t for t in TOOLS if t["function"]["name"] != "search_web"]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + f"\nToday's date is {today}."},
        {
            "role": "user",
            "content": (
                f"Investigate this banker autonomously and submit the final JSON via submit_result.\n"
                f"contact_id: {cid}\n"
                f"name: {name}\n"
                f"recorded_firm: {firm}\n"
                f"recorded_domain: {domain(firm) or 'unknown'}\n"
                f"paid_search_budget_this_banker: {min(per_contact_paid, ledger.remaining_paid(cid)) if live else 0}\n"
                f"Reminder: compare ALL snippets first, then use fetch_urls on 2-4 `fetchable: true` URLs "
                f"(MOVE_HINT/press, official employer_domain pages, or PDFs before personal sites); "
                f"weight NEWER dated sources higher for current_employer/current_title (only when identity matches recorded_firm) "
                f"and mine OLDER dated sources for past_roles and education; "
                f"trust `dates` (`published_at=null` if none, `year_only_hint` is rough only); "
                f"keep current_employer/current_title clean (one firm/title or ''); "
                f"pass past_roles and education as JSON arrays ([] if none, no current_employer or 'Present' in past_roles); "
                f"copy quotes verbatim from each exact URL.\n"
            ),
        },
    ]

    retried_json_500 = False
    no_tool_streak = 0
    for turn in range(1, max_turns + 1):
        t_call = time.monotonic()
        if stream_fn and backend == "ollama":
            log_fn(f"--- [{name}] turn {turn}/{max_turns} (streaming) ---")
        try:
            content, tcs, toks, tps, thinking = _chat_completion(
                backend,
                model,
                messages,
                tools=active_tools,
                context=context,
                think=think,
                timeout=timeout,
                stream_fn=stream_fn if backend == "ollama" else None,
            )
        except Exception as exc:
            err_s = str(exc)
            if stream_fn and backend == "ollama":
                stream_fn("\n")
            log_fn(f"  turn {turn} API ERROR: {err_s}")
            errors.append(f"turn {turn} API error: {err_s}")
            if (
                not retried_json_500
                and ("invalid arguments" in err_s or "repair failed" in err_s)
                and turn < max_turns
            ):
                retried_json_500 = True
                messages.append({
                    "role": "user",
                    "content": (
                        "Your previous tool call failed JSON parsing. Retry with shorter verbatim quotes, "
                        "no unescaped double quotes inside strings, and valid JSON arguments."
                    ),
                })
                continue
            break
        dt = time.monotonic() - t_call
        write_ev({
            "turn": turn,
            "role": "assistant",
            "dt": round(dt, 1),
            "prompt_toks": toks,
            "tok_s": tps,
            "thinking": thinking,
            "content": content,
            "tool_calls": tcs,
        })
        if stream_fn and backend == "ollama":
            log_fn(f"--- [{name}] turn {turn}/{max_turns} done | {dt:.1f}s | toks={toks} | {tps} tok/s ---")
            if not thinking and not content and not tcs:
                log_fn("  [model] (empty response)")
        else:
            log_fn(f"--- [{name}] turn {turn}/{max_turns} | {dt:.1f}s | toks={toks} | {tps} tok/s ---")
            if thinking:
                log_fn(f"  [thinking] {thinking}")
            if content:
                log_fn(f"  [model] {content}")
            elif not tcs:
                log_fn("  [model] (empty response)")
        if isinstance(toks, int) and context > 0 and toks >= int(context * 0.80):
            warn = f"WARNING: prompt_toks={toks} reached {100*toks/context:.0f}% of num_ctx={context}; older messages risk truncation!"
            log_fn("  " + warn)
            errors.append(warn)
        if backend == "ollama":
            am = {"role": "assistant", "content": content}
            if tcs:
                am["tool_calls"] = tcs
        else:
            am = {"role": "assistant", "content": content or None, **({"tool_calls": tcs} if tcs else {})}
        messages.append(am)

        if not tcs:
            recovered = _extract_json_submission(content)
            if recovered is not None:
                check = validate_submit(recovered)
                if check.get("accepted"):
                    log_fn("  [recovery] Parsed complete JSON submission from plain-text assistant message.")
                    write_ev({"turn": turn, "role": "tool", "name": "submit_result", "args": recovered, "result": {"accepted": True, "recovered_from_text": True}})
                    break
                no_tool_streak += 1
                if no_tool_streak >= 3:
                    errors.append(f"turn {turn}: stopped after {no_tool_streak} no-tool-call turns (plain-text submit blocked)")
                    break
                log_fn(f"  [recovery blocked] Plain-text JSON held back: {check.get('error')}")
                write_ev({"turn": turn, "role": "tool", "name": "submit_result", "args": recovered, "result": {**check, "recovered_from_text": False}})
                messages.append({
                    "role": "user",
                    "content": (
                        f"REJECTED — your plain-text JSON was NOT saved. {check.get('error')} "
                        f"Candidate URLs: {check.get('unread_primary_urls', [])}. "
                        "Call the fetch_url tool right now."
                    ),
                })
                continue
            no_tool_streak += 1
            if no_tool_streak >= 3:
                log_fn(f"  turn {turn}: stopping after {no_tool_streak} consecutive turns with no tool call.")
                errors.append(f"turn {turn}: stopped after {no_tool_streak} no-tool-call turns")
                break
            if turn < max_turns:
                if last_rejection_msg:
                    nudge = (
                        f"REJECTED — submit_result was NOT accepted and nothing was saved. "
                        f"{last_rejection_msg}"
                    )
                elif "already" in content.lower() and "submit" in content.lower():
                    nudge = (
                        "NO — submit_result has NOT been accepted yet (it was rejected or malformed). "
                        "Call the submit_result tool right now with valid JSON arguments."
                    )
                else:
                    nudge = "Call a tool or submit_result with the final JSON object."
                messages.append({"role": "user", "content": nudge})
                continue
            break
        no_tool_streak = 0

        for tc in tcs:
            tool_calls += 1
            fn = tc["function"]["name"]
            raw_args = tc["function"].get("arguments") or {}
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception as exc:
                args = {}
                result = {"error": f"Invalid JSON arguments: {exc}"}
                fn_err = True
            else:
                fn_err = False
                if fn == "list_saved_evidence":
                    result = handle_list_saved()
                elif fn == "search_web":
                    last_rejection_msg = ""
                    result = handle_search(args)
                elif fn == "fetch_url":
                    last_rejection_msg = ""
                    result = handle_fetch(args)
                elif fn == "fetch_urls":
                    last_rejection_msg = ""
                    result = handle_fetch_many(args)
                elif fn == "submit_result":
                    result = validate_submit(args)
                else:
                    result = {"error": f"Unknown tool: {fn}"}
                    fn_err = True

            if fn_err or (isinstance(result, dict) and "error" in result):
                errors.append(f"turn {turn} {fn}: {str(result.get('error', result))}")
            log_fn(f"  -> {fn}({_summarize_tool_args(fn, args)})")
            res_text = json.dumps(result, ensure_ascii=False)
            log_fn(f"  <- {fn}: {_summarize_tool_result(fn, result)}")
            write_ev({"turn": turn, "role": "tool", "name": fn, "args": args, "result": result})
            if backend == "ollama":
                messages.append({"role": "tool", "content": res_text})
            else:
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", f"call_{turn}_{tool_calls}"),
                    "name": fn,
                    "content": res_text,
                })
            if submitted is not None:
                break
        if submitted is not None:
            break

    raw_submitted = submitted
    raw_provenance = tag_submission(
        raw_submitted,
        fetched_pages,
        fetched_pdfs,
        seen_snippets,
        firm,
        search_dates=seen_search_dates,
    )
    clean_pass_meta = {"enabled": False}
    if clean_pass and isinstance(raw_submitted, dict):
        log_fn(f"  [clean_pass] Running Stage 2 structured JSON cleanup on {backend}:{model}...")
        cleaned, clean_pass_meta = clean_submission_with_llm(
            contact,
            raw_submitted,
            raw_provenance,
            backend=backend,
            model=model,
            context=context,
            timeout=min(timeout, 180),
        )
        log_fn(
            f"  [clean_pass] ok={clean_pass_meta.get('ok')} dt={clean_pass_meta.get('dt')}s "
            f"tok_s={clean_pass_meta.get('tok_s', 0)}"
            + (f" err={clean_pass_meta.get('error')}" if clean_pass_meta.get("error") else "")
        )
        if clean_pass_meta.get("ok"):
            submitted = cleaned
            provenance = tag_submission(
                submitted,
                fetched_pages,
                fetched_pdfs,
                seen_snippets,
                firm,
                search_dates=seen_search_dates,
            )
        else:
            provenance = raw_provenance
    else:
        provenance = raw_provenance
    elapsed = round(time.monotonic() - t0, 1)
    ps = provenance["provenance_summary"]
    log_fn(
        f"  DONE {name}: status={submitted.get('status') if submitted else 'NO_SUBMIT'} "
        f"emp={submitted.get('current_employer') if submitted else ''} "
        f"title={submitted.get('current_title') if submitted else ''} "
        f"conf={submitted.get('confidence') if submitted else ''} "
        f"past={len(submitted.get('past_roles') or []) if submitted else 0} "
        f"edu={len(submitted.get('education') or []) if submitted else 0} "
        f"basis={ps.get('basis_kind')} bar={ps.get('meets_confirmation_bar')} "
        f"quotes={ps.get('verified_quotes')}/{ps.get('verified_quotes', 0) + ps.get('unmatched_quotes', 0)} "
        f"calls={tool_calls} paid={paid_used} {elapsed}s"
    )
    return {
        "contact": contact,
        "submitted": submitted,
        "raw_submitted": raw_submitted,
        "provenance": provenance,
        "raw_provenance": raw_provenance,
        "clean_pass_meta": clean_pass_meta,
        "tool_calls": tool_calls,
        "paid_searches": paid_used,
        "elapsed_s": elapsed,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("ollama", "studio"), default="ollama")
    parser.add_argument("--model", default="gemma4:e2b")
    parser.add_argument("--context", type=int, default=16384)
    parser.add_argument("--max-turns", type=int, default=40)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--think", dest="think", action="store_true", default=True)
    parser.add_argument("--no-think", dest="think", action="store_false")
    parser.add_argument("--clean-pass", dest="clean_pass", action="store_true", default=True)
    parser.add_argument("--no-clean-pass", dest="clean_pass", action="store_false")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--fresh-fetch", dest="fresh_fetch", action="store_true", default=True, help="Re-fetch fetchable URLs live when --live is set (default on).")
    parser.add_argument("--use-cache", dest="fresh_fetch", action="store_false", help="Serve cached HTML/PDF bodies instead of re-fetching live.")
    parser.add_argument("--max-paid", type=int, default=0)
    parser.add_argument("--per-contact", type=int, default=0)
    parser.add_argument("--only", nargs="+", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    out_dir = ROOT / "banker-agent" / args.output
    sess_dir = out_dir / "sessions"
    log_path = out_dir / "progress.log"
    out_dir.mkdir(parents=True, exist_ok=True)
    sess_dir.mkdir(parents=True, exist_ok=True)
    log_path.write_text("", encoding="utf-8")

    def log_fn(msg):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def stream_fn(text):
        print(text, end="", flush=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(text)

    roster = load_roster()
    selected = [roster[n] for n in args.only if n in roster]
    if not selected:
        parser.error("No matching bankers found in archive roster.")
    log_fn(f"Selected {len(selected)} bankers for {args.backend}:{args.model} (live={args.live}): {[c['name'] for c in selected]}")

    ledger = Ledger(ROOT, live=args.live, cap=args.max_paid, per_person=args.per_contact)
    if args.live and args.max_paid > 0:
        already_spent = ledger.spent()
        ledger.cap = already_spent + args.max_paid
        log_fn(f"Ledger starting spent={already_spent}, cap={ledger.cap} (+{args.max_paid} new max), per_person={args.per_contact}")

    if args.backend == "ollama":
        ollama_unload_all()

    results = []
    try:
        total = len(selected)
        for idx, c in enumerate(selected, 1):
            if args.live and args.per_contact > 0:
                ledger.per_person = ledger.spent(c["id"]) + args.per_contact
            results.append(
                run_banker(
                    c,
                    ledger,
                    backend=args.backend,
                    model=args.model,
                    context=args.context,
                    max_turns=args.max_turns,
                    per_contact_paid=args.per_contact if args.live else 0,
                    live=args.live,
                    sess_dir=sess_dir,
                    log_fn=log_fn,
                    stream_fn=stream_fn,
                    label=f"[BANKER {idx}/{total}]",
                    think=args.think,
                    timeout=args.timeout,
                    clean_pass=args.clean_pass,
                    fresh_fetch=args.fresh_fetch,
                )
            )
            (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        if args.backend == "ollama":
            ollama_unload_all()

    log_fn(f"All {len(results)} bankers complete. Saved {out_dir / 'results.json'}")


if __name__ == "__main__":
    main()
