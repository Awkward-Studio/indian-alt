"""Reusable employer routes derived from the latest cached HTML, never personnel facts."""
import re
import sqlite3
import zlib
from contextlib import closing
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from contacts.services.profile_discovery import words
from .banker_research import DOMAINS
from .directory_web import brands, candidate, public_url, rank

LEGAL = {"ltd", "pvt", "private", "limited", "llp", "inc", "llc", "plc"}


def canonical(firm):
    tokens = words(firm)
    while tokens and tokens[-1] in LEGAL:
        tokens.pop()
    return " ".join(tokens)


def search_firm(firm):
    """Keep distinguishing names and avoid reducing a legal entity to a single brand."""
    firm = re.sub(r"\s+\([^()]+\)$", "", firm).strip()
    brand = canonical(firm)
    tokens = words(firm)
    if len(brand.split()) == 1 and len(tokens) > 1:
        expanded = {"pvt": "private", "ltd": "limited"}
        return " ".join(expanded.get(token, token) for token in tokens)
    return brand


def known_domain(firm):
    key = canonical(firm)
    for label, domain in DOMAINS.items():
        if key in (canonical(label), canonical(label) + " capital"):
            return domain
    return None


# Observed public entry points for firms whose brands differ from their domains.
ENTRY = {"avataar venture partners": "https://www.avataar.vc/",
         "x b4 advisory": "https://www.x-b4.com/teams"}


def employer_site(url, company):
    entry = ENTRY.get(canonical(company))
    return candidate(url, company, urlsplit(entry).hostname.removeprefix("www.") if entry else known_domain(company))


def signature(soup):
    labels = [x.get("content", "") for x in soup.select('meta[property="og:site_name"]')]
    if soup.title:
        labels.append(soup.title.get_text(" ", strip=True))
    # A short introduction can identify a directory whose title is just "Team".
    paragraphs = [p.get_text(" ", strip=True) for p in soup.select("p,footer")]
    for text in paragraphs:
        match = re.match(r"^([\w &.-]{3,70}) is (?:a|an|the) ", text)
        if match:
            labels.append(match[1])
    intro = " ".join(paragraphs[:3])[:1200] + " " + " ".join(paragraphs[-3:])[-1200:]
    return " ".join(words(" ".join(labels) + " " + intro))[:3000]


def branded(firm, url, text):
    label = urlsplit(url).hostname.removeprefix("www.").split(".")[0].replace("-", "")
    tokens = canonical(firm).split()
    if not tokens:
        return False
    if len(label) >= 5 and label == "".join(tokens):
        return True
    # Require an independent brand mention for shortened or expanded labels.
    pattern = r"(?<!\w)" + r"\s*".join(map(re.escape, tokens)) + r"(?!\w)"
    return bool(re.search(pattern, text))


def refresh(store):
    """Index each new snapshot once. A failed refresh supersedes old routes."""
    with closing(sqlite3.connect(store.path, timeout=15)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS employer_routes(
            url TEXT PRIMARY KEY, label TEXT, branding TEXT, snapshot INTEGER)""")
        db.execute("CREATE INDEX IF NOT EXISTS employer_label ON employer_routes(label)")
        db.execute("CREATE TABLE IF NOT EXISTS employer_cursor_v3(id INTEGER PRIMARY KEY, last INTEGER)")
        db.execute("INSERT OR IGNORE INTO employer_cursor_v3 VALUES(1,0)")
        cursor = db.execute("SELECT last FROM employer_cursor_v3 WHERE id=1").fetchone()[0]
        for rowid, url, state, data in db.execute(
                "SELECT rowid,lookup,source,payload FROM snapshots WHERE kind='page' AND rowid>? ORDER BY rowid",
                (cursor,)):
            cursor = rowid
            if not public_url(url):
                continue
            if state != "ok":
                db.execute("DELETE FROM employer_routes WHERE url=?", (url,))
                continue
            label = urlsplit(url).hostname.removeprefix("www.").split(".")[0].replace("-", "")
            text = signature(BeautifulSoup(zlib.decompress(data), "html.parser"))
            db.execute("INSERT OR REPLACE INTO employer_routes VALUES(?,?,?,?)", (url,label,text,rowid))
        db.execute("UPDATE employer_cursor_v3 SET last=? WHERE id=1", (cursor,))


def routes(store, firm, name, domain):
    labels = brands(firm) | brands(canonical(firm))
    if domain:
        labels.add(domain.split(".")[0].replace("-", ""))
    if not labels:
        return []
    refresh(store)
    with closing(sqlite3.connect(store.path)) as db:
        rows = db.execute("SELECT url,branding FROM employer_routes WHERE label IN (" +
                          ",".join("?" for _ in labels) + ")", tuple(labels))
        return sorted(url for url, text in rows if rank(url, name) < 3
                      and candidate(url, firm, domain) and (domain or branded(firm, url, text)))
