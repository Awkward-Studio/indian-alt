"""Scoped evidence from publicly accessible documents, events and deal coverage."""
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .directory_discovery import AGGREGATORS, mentions
from .directory_employers import canonical, known_domain
from .directory_identity import publisher, relationship
from .directory_sources import professional_text
from .directory_web import candidate, public_url, read_resource

EVENT = re.compile(r"\b(?:conference|speakers?|agenda|summit|panelists?|panellists?|moderator|forum|webinar|keynote|podcasts?|symposium)\b",re.I)
DEAL = re.compile(r"\b(?:transactions?|advised|acquires?|acquisition|merger|divestment|mandate|deals?|raises?|fundraise|placement|IPO|advisor to|press release|investment round)\b",re.I)
BIO = re.compile(r"\b(?:leadership|biography|appointments?|appointed|joins|board of directors|annual report|prospectus|alumni)\b",re.I)


def pdf_text(body):
    if not body.startswith(b"%PDF-") or len(body)>10_000_000:
        return dict(status="invalid_pdf", pages=[])
    try:
        proc = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("directory_pdf_worker.py"))],
                              input=body, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=10, env={"LANG":"C.UTF-8"}, check=True)
        return json.loads(proc.stdout)
    except (ValueError, subprocess.SubprocessError, OSError):
        return dict(status="parse_failed", pages=[])


def resource_url(raw):
    if not isinstance(raw,str):
        return None
    if raw.startswith("http://"):
        raw = "https://" + raw[7:]
    # Preserve encoded spaces in report filenames, never accept encoded separators.
    check = public_url(raw)
    if not check or publisher(check) in AGGREGATORS | {"linkedin.com","youtube.com"}:
        return None
    return check


def documents(name, firm, hits, retained=()):
    """Consider every result. Rank exact personal references above firm-level files."""
    selected = {}
    brand = canonical(firm)
    retained = {resource_url(u) for u in retained}
    for hit in [*hits, *({"url":u} for u in sorted(filter(None,retained)))]:
        url = resource_url(hit.get("url"))
        if not url:
            continue
        path = urlsplit(url).path.lower()
        pdf = path.endswith(".pdf")
        text = professional_text((hit.get("title") or "")+" "+(hit.get("content") or hit.get("description") or ""))
        descriptor = path.replace("-"," ").replace("_"," ")+" "+text
        kind = ("conference" if EVENT.search(descriptor) else "transaction" if DEAL.search(descriptor)
                else "biography" if BIO.search(descriptor) else "report" if pdf else "")
        if not kind:
            continue
        person = mentions(text,name)
        employer = bool(candidate(url,firm,known_domain(firm)))
        firm_text = bool(brand and mentions(text,brand))
        if not (person or (pdf and employer and firm_text) or url in retained):
            continue
        score = 4*person + 2*firm_text + employer
        if url not in selected or score > selected[url]["score"]:
            selected[url] = dict(url=url,kind=kind,pdf=pdf,score=score,
                                 snippet=text[:500] if person else "")
    return sorted(selected.values(),key=lambda x:(-x["score"],x["url"]))


def material(store, row):
    url = row["url"]
    pdf = row["pdf"]
    state, body = store.page(url,lambda u:read_resource(u,pdf=pdf),kind="pdf" if pdf else "page")
    if not body:
        return state, []
    if pdf:
        content = pdf_text(body)
        return content["status"],content["pages"]
    soup = BeautifulSoup(body,"html.parser")
    for tag in soup.select("script,style,nav,aside,footer,form"):
        tag.decompose()
    return "ok",[soup.get_text(" ",strip=True)]


DATE = re.compile(r"\b(?:[0-3]?\d[ ,.-]+)?(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
                  r"(?:[ ,.-]+[0-3]?\d)?[ ,.-]+(?:19|20)\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b",re.I)


def career_mentions(name, firm, excerpt):
    """Only adjacent role phrases. A mention date is not an employment period."""
    prefix = re.escape(name) + r"(?!\w)"
    role = (r"(?:(?:senior|executive|assistant|associate|managing|growth|investment|banking|vice|"
            r"regional|group|chief|financial|co|and|&|corporate|finance|general|deputy|head)\s+){0,5}"
            r"(?:president|director|partner|analyst|manager|officer|founder|CEO|VP|AVP|MD)")
    match = re.search(r"(?<!\w)" + prefix + r"(?:[, –:-]+(?:as |is an? )?)(" + role + r")\b",
                      excerpt,re.I)
    result = {}
    if match:
        result["role_mention"] = match[1]
    date = DATE.search(excerpt)
    if date:
        result["date_mention"] = date[0]
    degree = re.search(r"(?<!\w)" + prefix + r" (?:holds|earned|received|completed|graduated) [^.!?]{4,135}",excerpt,re.I)
    if degree:
        result["education_mention"] = degree[0]
    result["firm_mention"] = bool(firm and mentions(excerpt,canonical(firm)))
    return result


def investigate(store, name, firm, hits, limit=5, retained=()):
    """Record all candidates and page-level evidence. No automatic current-role updates."""
    rows = documents(name,firm,hits,retained)
    records = []
    seen = set()
    pending = 0
    for d in rows:
        url = d["url"]
        cached = store.get("pdf" if d["pdf"] else "page",url,7*86400)
        if not cached and store.mode != "offline":
            if pending >= limit:
                d["status"]="deferred"
                continue
            pending += 1
        state,pages = material(store,d)
        d.update(status=state,pages_read=len(pages))
        for number,raw in enumerate(pages,1):
            text = professional_text(raw)
            for m in re.finditer(r"(?<!\w)"+re.escape(name)+r"(?!\w)",text,re.I):
                snippet = text[max(0,m.start()-135):m.end()+250].strip()
                key = (url, number, snippet)
                if not snippet:
                    continue
                if key in seen:
                    continue
                seen.add(key)
                relation = relationship(snippet,name,firm)
                records.append(dict(url=url,kind=d["kind"],page=number if d["pdf"] else None,
                                    excerpt=snippet,basis=relation or "name only",
                                    **career_mentions(name,firm,snippet)))
                if len(records)>=150:
                    return dict(candidates=rows,evidence=records,truncated=True)
    return dict(candidates=rows,evidence=records,truncated=False)
