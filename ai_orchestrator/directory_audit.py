"""Offline stage replay of private directory checkpoints, with optional local Gemma."""
import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path

from contacts.services.directory_store import ACTIVE, Store
from .directory_sync import ROOT, eligible, public_firm, resident, MODEL, api
from .directory_discovery import cached_hits, mentions
from .banker_research import build_agents, extract_snippets, review
from .directory_sources import professional_text, ranked_sources
from .directory_web import public_url
from contacts.services.profile_discovery import profile_url
from urllib.parse import urlsplit
from .directory_evidence import collect, extract, passages
from .directory_extraction import gemma


def snippet_review(store, row, hits, extractor):
    """Offline extraction from every distinct, person-matched public excerpt."""
    name = row["name"]
    packets = []
    seen = set()
    for hit in ranked_sources(name, row["recorded_firm"], hits):
        raw = hit.get("url")
        url = profile_url(raw) or public_url(raw or "")
        if not url:
            continue
        title = professional_text(hit.get("title"))
        if urlsplit(url).hostname.endswith("linkedin.com"):
            if not profile_url(url) or not mentions(title,name):
                continue
        text = title+" | "+professional_text(hit.get("content") or hit.get("description"))
        if not mentions(text,name):
            continue
        start = max(0,text.casefold().find(name.casefold())-140)
        item = (url,text[start:start+800])
        if item not in seen:
            seen.add(item)
            packets.append(item)
    key = json.dumps([MODEL,"p11",name,packets],ensure_ascii=False)
    cached = store.get("candidate_facts",key,float("inf"))
    if cached:
        return json.loads(cached[2])
    result = dict(claims=[],sources=[p[0] for p in packets],rejected=0)
    extract_snippets(result,name,[p[1] for p in packets],extractor)
    output = review(result)
    output["unique_excerpts"] = len(packets)
    if "extraction_error" not in output:
        store.put("candidate_facts",key,MODEL,json.dumps(output).encode())
    return output


def replay(records, predict=None, store=None, extractor=None):
    store = store or Store()
    token = ACTIVE.set(store)
    output = []
    try:
        for row in records:
            c = row["contact"]
            result = dict(name=c["name"], firm=c["firm"])
            output.append(result)
            if not eligible(c) or not public_firm(c):
                result.update(status="check_input")
                continue
            urls = set(row.get("discovered_urls", []))
            urls.update(e["url"] for e in row.get("evidence", []))
            hits, missing = cached_hits(store, row.get("queries", []))
            if extractor is not None:
                result["snippet_review"] = snippet_review(store,row,hits,extractor)
            result.update(raw_hits=len(hits), missing_queries=len(missing))
            urls.update(h["url"] for h in hits if isinstance(h.get("url"),str))
            previous = row.get("selected", {})
            urls.update(c["url"] for c in previous.get("checks", []))
            sources = collect(c["name"], c["firm"], urls, c.get("profile"), hits=hits,
                              retained=[e["url"] for e in row.get("evidence", [])])
            if previous.get("change_leads"):
                sources["change_leads"] = previous["change_leads"]
            result.update(urls=len(urls), selected=sources, status="no_candidate_page")
            if sources["conflict"] or row.get("status") == "profile_conflict":
                result["status"] = "profile_conflict"
            elif passages(sources):
                result["status"] = "passages"
                if predict:
                    extract(row, sources, predict)
                    if previous.get("change_leads"):
                        sources.get("grounded", {}).pop("title", None)
                    result["status"] = "grounded" if sources.get("grounded") else "model_abstained"
            elif sources["checks"]:
                states = {x["status"] for x in sources["checks"]}
                result["status"] = ("no_scoped_fields" if "ok" in states else
                                    "missing_snapshot" if "not_cached" in states else "page_unavailable")
        return output
    finally:
        ACTIVE.reset(token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--gemma", action="store_true")
    parser.add_argument("--all-snippets",action="store_true",help="Also extract unverified claims from saved searches with local Gemma")
    parser.add_argument("--cache-dir", type=Path, default=ROOT,
                        help="Existing isolated directory containing research.sqlite3")
    args = parser.parse_args()
    if not (args.cache_dir/"research.sqlite3").is_file():
        parser.error("Snapshot database missing")
    os.umask(0o077)
    rows = json.loads(args.checkpoint.read_text())
    ROOT.mkdir(mode=0o700, exist_ok=True)
    with (ROOT/".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (args.gemma or args.all_snippets) and resident():
            raise RuntimeError("Ollama must be idle")
        try:
            extractor = build_agents(MODEL)[1] if args.all_snippets else None
            output = replay(rows, gemma if args.gemma else None, Store("offline", args.cache_dir, 0), extractor)
        finally:
            if (args.gemma or args.all_snippets) and any(m["name"] == MODEL for m in resident()):
                api("generate", model=MODEL, keep_alive=0, stream=False)
    path = args.cache_dir / (args.checkpoint.stem + (".snippets" if args.all_snippets else "") + (".gemma" if args.gemma else "") + ".audit.json")
    path.write_text(json.dumps(output, indent=2))
    print(Counter(r["status"] for r in output), path)


if __name__ == "__main__":
    main()
