"""Private, replayable directory evidence. No paid provider or default engines."""
import json
import os
import sqlite3
import time
import zlib
from contextlib import closing
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests
from decouple import config

ROOT = Path(__file__).resolve().parents[2] / "private_directory_sync"
ACTIVE = ContextVar("directory_store", default=None)
FREE = ("duckduckgo", "bing", "mwmbl", "duckduckgo web")


class MissingSnapshot(RuntimeError):
    pass


class Store:
    def __init__(self, mode="offline", root=ROOT, limit=30):
        if mode not in ("offline", "local", "hosted", "auto"):
            raise ValueError(mode)
        self.mode = mode
        self.remaining = limit
        self.calls = 0
        self.events = []
        self.page_stamps = {}
        self.engines = {}
        root.mkdir(exist_ok=True, mode=0o700, parents=True)
        self.path = root / "research.sqlite3"
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots(
                    kind TEXT, lookup TEXT, stamp REAL, source TEXT, payload BLOB);
                CREATE INDEX IF NOT EXISTS by_key ON snapshots(kind,lookup,stamp);
                CREATE TABLE IF NOT EXISTS waits(scope TEXT PRIMARY KEY, until REAL);
            """)

    def put(self, kind, key, source, data):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)",
                       (kind, key, time.time(), source, zlib.compress(data)))

    def get(self, kind, key, ttl):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT stamp,source,payload FROM snapshots WHERE kind=? AND lookup=? "
                             "ORDER BY stamp DESC LIMIT 1", (kind, key)).fetchone()
        if row and (self.mode == "offline" or time.time() - row[0] < ttl):
            return row[0], row[1], zlib.decompress(row[2])

    def pause(self, scope, seconds):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO waits VALUES(?,?) ON CONFLICT(scope) DO UPDATE SET "
                       "until=max(until,excluded.until)", (scope, time.time()+seconds))

    def delay(self, scope):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT until FROM waits WHERE scope=?", (scope,)).fetchone()
        return max(0, row[0]-time.time()) if row else 0

    def pace(self, scope, interval):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT until FROM waits WHERE scope=?", (scope,)).fetchone()
            start = max(time.time(), row[0] if row else 0)
            db.execute("INSERT OR REPLACE INTO waits VALUES(?,?)", (scope, start+interval))
        time.sleep(max(0, start-time.time()))

    def endpoint(self, side):
        urls = [config(k, default="").rstrip("/") for k in ("SEARXNG_BASE_URL","SEARXNG_FALLBACK_URL")]
        for url in urls:
            u = urlsplit(url)
            local = u.hostname in ("localhost","127.0.0.1","::1","searxng")
            if (local == (side == "local") and u.hostname and not u.username and not u.query
                    and (u.scheme == "https" or (local and u.scheme == "http"))):
                return url
        raise RuntimeError("SearXNG endpoint not configured")

    def fetch(self, side, query, *, cache_search=True):
        base = self.endpoint(side)
        if self.remaining <= 0:
            raise RuntimeError("Search budget exhausted")
        if side not in self.engines:
            r = requests.get(base+"/config", timeout=10, allow_redirects=False)
            r.raise_for_status()
            available = {e["name"] for e in r.json()["engines"] if e.get("enabled")}
            self.engines[side] = [e for e in FREE if e in available][:2]
        engines = [e for e in self.engines[side] if not self.delay("free-engine:" + e)]
        if not engines:
            raise RuntimeError("No enabled keyless engines")
        self.pace("search", 6)
        self.calls += 1
        self.remaining -= 1
        r = requests.get(base+"/search", params=dict(q=query, format="json", language="en-IN",
                         engines=",".join(engines)), timeout=20, allow_redirects=False)
        if r.status_code != 200:
            wait = r.headers.get("Retry-After","")
            try:
                seconds = int(wait) if wait.isdigit() else parsedate_to_datetime(wait).timestamp()-time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = 0
            self.pause("blocked", max(seconds, 900 if r.status_code in (403,429) else 120))
            raise RuntimeError(f"SearXNG HTTP {r.status_code}, paused")
        data = r.json()
        if not isinstance(data.get("results"), list):
            raise RuntimeError("Invalid SearXNG response")
        data["requested_engines"] = engines
        for error in data.get("unresponsive_engines", []):
            if error and error[0] in engines:
                self.pause("free-engine:" + error[0], 1800)
        if cache_search:
            self.put("search", query, side, json.dumps(data).encode())
        return data

    def search(self, query):
        q = " ".join(query.split())
        if not q or "!" in q or "！" in q:
            raise ValueError("Unsafe search syntax")
        hit = self.get("search", q, 7*86400)
        if hit:
            stamp, side, raw = hit
            data = json.loads(raw)
            if not data["results"] and self.mode != "offline" and time.time()-stamp > 3600:
                hit = None
        if not hit:
            if self.mode == "offline":
                raise MissingSnapshot("Search missing from local cache")
            if self.delay("blocked"):
                raise RuntimeError("Search cooldown active")
            sides = ["local","hosted"] if self.mode == "auto" else [self.mode]
            for side in sides:
                try:
                    data = self.fetch(side, q)
                    break
                except requests.ConnectionError:
                    if side == sides[-1]:
                        raise
            stamp = time.time()
        errors = data.get("unresponsive_engines", [])
        rows = [dict(x, description=x.get("content") or x.get("description") or "")
                for x in data["results"] if isinstance(x.get("url"), str)]
        self.events.append(dict(query=q, provider=side, cached=bool(hit), stamp=stamp,
                                hits=len(rows), errors=errors, engines=data["requested_engines"]))
        if errors and not hit:
            # Even a partial result can indicate a blocked upstream engine.
            self.pause("blocked", 900)
        if errors and not rows:
            raise RuntimeError("No usable engine response")
        return rows

    def page(self, url, reader, *, kind="page"):
        hit = self.get(kind, url, 7*86400)
        if hit and (self.mode=="offline" or hit[1]=="ok" or time.time()-hit[0]<3600):
            self.page_stamps[url] = hit[0]
            return hit[1], hit[2]
        if self.mode=="offline":
            return "not_cached", b""
        host = urlsplit(url).hostname.removeprefix("www.")
        if self.delay("blocked:"+host):
            return "cooldown", b""
        self.pace("host:"+host, 3)
        state, body = reader(url)
        self.put(kind, url, state, body)
        self.page_stamps[url] = time.time()
        if state in ("403","429"):
            self.pause("blocked:"+host, 3600)
        return state, body
