"""The only component allowed to read public sites or reserve Brave requests."""

import json
import re
import sqlite3
import time
import zlib
from contextlib import closing
from urllib.parse import urlsplit

import requests
from decouple import config

from contacts.services.directory_store import Store

from ..directory_browser import render, shell
from ..directory_web import public_url, rank, read_resource
from .evidence import (
    Source,
    clean,
    contains,
    domain,
    extract_published_date,
    full_html_text,
    html_evidence,
    norm,
    owns,
    pdf_evidence,
    usable,
)

DAY = 86400


def key(query):
    return " ".join(sorted(norm(query).split()))


def history(root, person):
    """Import raw receipts only. Ignore model outputs, exported decisions and replay copies."""
    now = time.time()
    queries, pages = {}, {}
    for path in sorted(root.glob("*/research.sqlite3")):
        if path.parent.name.startswith(("benchmark-", "replay-", "unseen-upgrade-")):
            continue
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='steps'"
            ).fetchone():
                continue
            for kind, k, t, raw in db.execute(
                "SELECT kind,key,started,result FROM steps WHERE person=? AND kind IN ('search','read')",
                (person,),
            ):
                if kind == "search":
                    data = json.loads(raw) if raw else {}
                    t = data.get("original_time", t)
                    if t > queries.get(k, (-1,))[0]:
                        hits = data.get("hits", [])
                        queries[k] = (
                            t,
                            hits if 0 <= now - t < (7 * DAY if hits else DAY) else [],
                        )
                elif usable(k):
                    row = db.execute(
                        "SELECT stamp,source,payload FROM snapshots WHERE lookup=? AND kind IN ('page','pdf') ORDER BY stamp DESC LIMIT 1",
                        (k,),
                    ).fetchone()
                    if (
                        row
                        and 0 <= now - row[0] < (7 * DAY if row[1] == "ok" else 3600)
                        and row[0] > pages.get(k, (-1,))[0]
                    ):
                        pages[k] = row
    return queries, pages


class Ledger(Store):
    """Share the original loop's durable paid counter, including interrupted sends."""

    def __init__(self, root, *, live=False, cap=0, per_person=1):
        super().__init__(
            "hosted" if live else "offline", root / "banker-loop-v1", limit=0
        )
        self.root, self.live, self.cap, self.per_person = root, live, cap, per_person
        self.db = sqlite3.connect(self.path)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS steps(person TEXT,kind TEXT,key TEXT,started REAL,result TEXT,PRIMARY KEY(person,kind,key))"""
        )

    def spent(self, person=None):
        sql = "SELECT count(*) FROM steps WHERE kind='search' AND coalesce(json_extract(result,'$.reused'),0)=0"
        return self.db.execute(
            sql if person is None else sql + " AND person=?",
            () if person is None else (person,),
        ).fetchone()[0]

    def remaining_paid(self, person):
        return (
            max(0, min(self.cap - self.spent(), self.per_person - self.spent(person)))
            if self.live
            else 0
        )

    def search(self, person, query, freshness=None):
        token = config("BRAVE_SEARCH_API_KEY", default="")
        if not token or self.delay("brave_blocked"):
            raise RuntimeError("Brave unavailable or cooling down")
        if freshness and freshness != "any" and freshness not in ("pd", "pw", "pm", "py"):
            raise ValueError(f"Unsupported freshness window: {freshness}")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not self.remaining_paid(person):
                raise RuntimeError("No paid allowance")
            old = self.db.execute(
                "SELECT key,result FROM steps WHERE kind='search' AND person=?",
                (person,),
            )
            if any(raw is None or key(q) == key(query) for q, raw in old):
                raise RuntimeError("Duplicate or interrupted request")
            self.db.execute(
                "INSERT INTO steps VALUES(?, 'search', ?, ?, NULL)",
                (person, query, time.time()),
            )
        self.pace("brave", 1.25)
        params = {
            "q": query,
            "country": "IN",
            "search_lang": "en",
            "count": 15,
            "text_decorations": 0,
        }
        if freshness and freshness != "any":
            params["freshness"] = freshness
        response = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={"X-Subscription-Token": token, "Accept": "application/json"},
            params=params,
            allow_redirects=False,
            timeout=25,
        )
        if response.status_code != 200:
            if response.status_code == 429:
                wait = response.headers.get("Retry-After", "")
                self.pause("brave_blocked", int(wait) if wait.isdigit() else 60)
            raise RuntimeError(
                f"Brave returned {response.status_code}. Reservation retained."
            )
        hits = [
            {
                "url": u,
                "title": clean(h.get("title") or ""),
                "description": clean(h.get("description") or ""),
                **({"age": str(h["age"])[:60]} if h.get("age") else {}),
                **({"page_age": str(h["page_age"])[:40]} if h.get("page_age") else {}),
            }
            for h in response.json().get("web", {}).get("results", [])
            if (u := public_url(h.get("url") or "")) and usable(u)
        ]
        with self.db:
            self.db.execute(
                "UPDATE steps SET result=? WHERE person=? AND kind='search' AND key=?",
                (json.dumps({"hits": hits}), person, query),
            )
        return hits


def blocked_body(body):
    return bool(re.search(
        rb"(?i)<(?:title|h1)[^>]*>\s*(?:request rejected|access denied|request blocked|captcha|just a moment(?:\.{3})?)\s*<|the requested url was rejected",
        body[:8192],
    ))


class Case:
    def __init__(self, c, ledger, teams, limit=10, *, cold_start=False):
        if not re.fullmatch(r"[\w .’'-]{3,100}", c["name"]) or not norm(c["name"]):
            raise ValueError("Invalid subject name")
        self.c, self.ledger, self.limit = c, ledger, limit
        self.sources = []
        self.full_pages = {}
        self.hit_ages = {}
        self.published_dates = {}
        self.refresh_pages = False
        self.browser_reads = 0
        self.browser_limit = 0  # enabled explicitly by the Pi bridge
        self.reserve_browser = None
        self.routes = {}
        self.opened = set()
        self.trace = []
        self.cold_start = cold_start
        if cold_start:
            self.queries, self.pages, self.used = {}, {}, set()
            return
        self.queries, self.pages = history(ledger.root, c["id"])
        self.used = {key(q) for q in self.queries}
        for url, (stamp, payload) in teams.items():
            if owns(url, c["firm"]) and stamp > self.pages.get(url, (-1,))[0]:
                self.pages[url] = (stamp, "ok", payload)
        for q, (stamp, hits) in sorted(self.queries.items(), key=lambda x: -x[1][0]):
            self.add_hits(hits, stamp)
        host = c.get("domain") or domain(c["firm"])
        if host:
            self.offer("https://" + host + "/", "Recorded employer")
        for url in self.pages:
            if owns(url, c["firm"]) or rank(url, c["name"]) <= 1:
                self.offer(url, "Archived page")

    def offer(self, url, label):
        if not usable(url) or url in self.opened:
            return
        host = urlsplit(url).hostname
        if any(
            host == d or host.endswith("." + d)
            for d in (
                "linkedin.com",
                "facebook.com",
                "rocketreach.co",
                "zoominfo.com",
                "contactout.com",
                "instagram.com",
                "youtube.com",
            )
        ):
            return
        if url in self.pages or self.ledger.live:
            self.routes.setdefault(url, label[:120])

    def add_hits(self, hits, stamp):
        for h in hits:
            u = public_url(h.get("url", ""))
            if not usable(u):
                continue
            text = clean(h.get("title", "") + " " + (h.get("description") or ""))
            age = h.get("page_age") or h.get("age")
            if age and u not in self.hit_ages:
                self.hit_ages[u] = str(age)[:40]
            named = contains(text, self.c["name"])
            related = contains(text, self.c["firm"]) or owns(u, self.c["firm"])
            if (
                named
                and text
                and not any(s.url == u and s.text == text[:330] for s in self.sources)
            ):
                self.sources.append(Source("snippet", u, text[:330], stamp))
            if named or related or rank(u, self.c["name"]) <= 1:
                self.offer(u, text)

    def open(self, url):
        if url not in self.routes or url in self.opened:
            raise ValueError("Invalid page selection")
        cached = (not self.refresh_pages) and (url in self.pages)
        if not cached and (not self.ledger.live or self.limit <= 0):
            raise RuntimeError("Page allowance exhausted")
        self.routes.pop(url)
        self.opened.add(url)
        pdf = urlsplit(url).path.lower().endswith(".pdf")
        browser = None
        if cached:
            stamp, state, payload = self.pages[url]
            body = zlib.decompress(payload) if state == "ok" else b""
        else:
            self.limit -= 1

            def fetch(link):
                nonlocal browser
                status, data = read_resource(link, pdf=pdf)
                if status in ("401", "403") or (status == "ok" and not pdf and blocked_body(data)):
                    self.ledger.pause("blocked:" + urlsplit(link).hostname.removeprefix("www."), 3600)
                    return "access_blocked", b""
                if (status == "ok" and not pdf and self.browser_reads < self.browser_limit
                        and shell(link, data)):
                    self.browser_reads += 1
                    if self.reserve_browser:
                        self.reserve_browser()
                    if status == "ok":
                        self.ledger.put("raw_shell", link, "ok", data)
                    browser, rendered = render(link, data if status == "ok" else b"")
                    if browser == "rendered":
                        if blocked_body(rendered):
                            self.ledger.pause("blocked:" + urlsplit(link).hostname.removeprefix("www."), 3600)
                            return "access_blocked", b""
                        self.ledger.put("rendered", link, "ok", rendered)
                        return "ok", rendered
                return status, data

            if self.refresh_pages:
                if self.ledger.delay("blocked:" + urlsplit(url).hostname.removeprefix("www.")):
                    state, body = "cooldown", b""
                else:
                    state, body = fetch(url)
                stamp = time.time()
                if state not in ("ok", "access_blocked", "cooldown", "429") and url in self.pages and self.pages[url][1] == "ok":
                    stamp, state, payload = self.pages[url]
                    body = zlib.decompress(payload)
                    cached = True
                else:
                    if state == "ok":
                        self.ledger.put("pdf" if pdf else "page", url, state, body)
                        self.pages[url] = (stamp, state, zlib.compress(body))
                    elif url not in self.pages or state == "access_blocked":
                        self.ledger.put("pdf" if pdf else "page", url, state, body)
            else:
                state, body = self.ledger.page(
                    url, fetch,
                    kind="pdf" if pdf else "page",
                )
                stamp = self.ledger.page_stamps.get(url, time.time())
                snapshot = self.ledger.get("pdf" if pdf else "page", url, 7*DAY)
                if snapshot and snapshot[1] == state:
                    stamp = snapshot[0]
                    self.pages[url] = (stamp, state, zlib.compress(snapshot[2]))
            with self.ledger.db:
                self.ledger.db.execute(
                    "INSERT OR REPLACE INTO steps VALUES(?,'read',?,?,?)",
                    (self.c["id"], url, stamp, json.dumps({"state": state})),
                )
        if state in ("401", "403", "access_blocked") or (state == "ok" and not pdf and blocked_body(body)):
            state = "access_blocked"
            self.pages.pop(url, None)
        self.trace.append(
            {"action": "read", "url": url, "result": state, "cached": cached, "browser": browser}
        )
        if state != "ok":
            return
        if pdf:
            pages = pdf_evidence(body, self.c["name"])
            for i, text in pages:
                self.sources.append(Source("pdf", url, text, stamp, i))
            if pages:
                self.full_pages[url] = {
                    "url": url,
                    "kind": "pdf",
                    "timestamp": stamp,
                    "text": "\n\n".join(f"[Page {i}] {text}" for i, text in pages)[:20000],
                }
        else:
            text, links = html_evidence(body, url, self.c["name"])
            pub = extract_published_date(body)
            if pub:
                self.published_dates[url] = pub
            full = full_html_text(body)
            if full:
                self.full_pages[url] = {
                    "url": url,
                    "kind": "page",
                    "timestamp": stamp,
                    **({"published_at": pub} if pub else {}),
                    "text": full,
                }
            if text:
                self.sources.append(Source("page", url, text, stamp))
            # Only follow discovered links from the employer's own domain (or links naming the banker)
            # so third-party directories like pmsbazaar/screener never explode the crawl queue.
            if owns(url, self.c["firm"]):
                for link in links[:12]:
                    self.offer(link, "Employer site link")
            else:
                slug = "-".join(norm(self.c["name"]).split())
                for link in links:
                    if slug and slug in link.lower():
                        self.offer(link, "Named profile link")

    def query(self, text):
        # The agent supplies the actual professional search terms, including new employers.
        text = " ".join(text.split())
        if not re.fullmatch(r"""[\w &.,"'’:/()-]{3,150}""", text) or re.search(
            r"(?i)\d{5}|https?:|\b(phone|email|mobile|address|password|dob|salary)\b",
            text,
        ):
            raise ValueError("Unsafe query")
        if not re.search(r"[a-zA-Z]", text) or re.search(
            r"(?i)\b(?:student|school|family|daughter|spouse|home|personal|private number|birthday|contact details)\b",
            text,
        ):
            raise ValueError("Outside professional scope")
        if not contains(text, self.c["name"]):
            text = '"' + self.c["name"] + '" ' + text
        if len(text) > 150:
            raise ValueError("Query too long after adding the full name")
        if not key(text) or key(text) in self.used:
            raise ValueError("Already tried")
        return text
