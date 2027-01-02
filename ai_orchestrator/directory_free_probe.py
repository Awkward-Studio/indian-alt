"""Small, sequential SearXNG probe using the existing five-person pilot scope."""
import argparse
import fcntl
import json
import os

import requests

from contacts.services.directory_store import ROOT, Store
from .directory_sources import linkedin_profiles
from .directory_discovery import mentions

ROUTES = (("local", "bing"), ("hosted", "duckduckgo"))


def probe(store, side, engine, query):
    if (side, engine) not in ROUTES or any(c in query for c in "!！"):
        raise ValueError("Invalid probe")
    scope = "free-engine:" + engine
    key = json.dumps([side, engine, query])
    cached = store.get("free-probe", key, 7 * 86400)
    if cached:
        return json.loads(cached[2]), "cached"
    if store.delay("blocked") or store.delay(scope):
        return [], "paused"
    if store.remaining <= 0:
        return [], "budget"
    base = store.endpoint(side)
    if side not in store.engines:
        response = requests.get(base + "/config", timeout=10, allow_redirects=False)
        if response.status_code != 200:
            store.pause("blocked", 900)
            return [], f"config HTTP {response.status_code}"
        enabled = {e["name"] for e in response.json()["engines"] if e.get("enabled")}
        if engine not in enabled:
            return [], "disabled"
        store.engines[side] = [engine]
    store.pace("free-probe", 20)
    if store.delay("blocked") or store.delay(scope):
        return [], "paused"
    try:
        data = store.fetch(side, query, cache_search=False)
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        store.pause(scope, 1800)
        return [], str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    errors = data.get("unresponsive_engines", [])
    if errors:
        store.pause(scope, 1800)
    rows = [{"url": r["url"], "title": r.get("title") or "",
             "description": r.get("content") or r.get("description") or ""}
            for r in data["results"] if isinstance(r.get("url"), str)]
    if not errors:
        store.put("free-probe", key, side, json.dumps(rows).encode())
    return rows, str(errors) if errors else "live"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    os.umask(0o077)
    reports = json.loads((ROOT/"brave-five-pi-v1/review.json").read_text())
    store = Store("auto", limit=5)
    with (ROOT/".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for i, report in enumerate(reports[:5]):
            c = report["contact"]
            side, engine = ROUTES[i % 2]
            query = report["queries"][0]["query"]
            rows, status = probe(store, side, engine, query)
            profiles = linkedin_profiles(c["name"], c["firm"], rows)
            named = sum(mentions(r["title"]+" "+r["description"], c["name"]) for r in rows)
            print(i+1, side, engine, status, "hits", len(rows), "named", named,
                  "profiles", len(profiles["profiles"]), "candidate", bool(profiles["candidate"]), flush=True)
        print("Search calls", store.calls)


if __name__ == "__main__":
    main()
