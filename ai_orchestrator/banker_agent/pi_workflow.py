"""Bounded document selection and crash-safe state for a single Pi investigation."""

import hashlib
import json
import os
import re
import time
from dataclasses import asdict
from urllib.parse import urlsplit

from .assessment import VERSION
from .evidence import Source, contains, owns
from .next_checks import signature

MAX_TURNS = 200


def rank_route(case, url):
    """Prefer the subject's own biography, then employer directories and named reports."""
    label = case.routes[url]
    path = urlsplit(url).path
    named = contains(label, case.c["name"]) or contains(path, case.c["name"])
    official = owns(url, case.c["firm"])
    team = re.search(r"team|management|people|leadership|professionals|partners", path, re.I)
    category = (0 if named and official else 1 if official and team else 2 if named
                else 3 if official else 4 if team else 5)
    return category, url not in case.pages, len(url), url


_BIO_SIGNALS = re.compile(
    r"(?i)\b(?:prior\s+to|former(?:ly)?|previously|worked\s+with|career\s+highlights|"
    r"experience|joined|years\s+of|chartered\s+accountant|company\s+secretary|"
    r"mba|iim|iit|cfa|education|specializ(?:e|es)|expertise|based\s+out\s+of)\b"
)
_GRID_NOISE = re.compile(r"(?i)\b(?:know\s+more|read\s+more|envelope\s+linkedin|view\s+profile)\b")


def window(text, term, width, offset=None):
    """Return an honest window around the richest bio match (or exact continuation offset)."""
    start = 0
    if offset is not None:
        start = max(0, min(int(offset), len(text)))
    elif term:
        matches = list(re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I))
        if matches:
            if len(matches) == 1:
                best = matches[0]
            else:
                def _score(m):
                    ahead = text[m.start():m.start() + 550]
                    bio_hits = {x.lower() for x in _BIO_SIGNALS.findall(ahead)}
                    bridge = 4 if re.search(r"(?i)\b(?:prior\s+to|former(?:ly)?|previously|worked\s+with)\b", ahead[:360]) else 0
                    noise = len(_GRID_NOISE.findall(ahead[:180]))
                    return bridge + len(bio_hits) * 2 - noise * 3

                best = max(matches, key=lambda m: (_score(m), -m.start()))
            lead_in = min(180, width // 4) if len(matches) > 1 else width // 4
            start = min(max(0, best.start() - lead_in), max(0, len(text) - width))
    end = min(len(text), start+width)
    return dict(text=text[start:end], start=start, end=end, full_length=len(text),
                truncated=bool(start or end < len(text)), next_offset=end if end < len(text) else None)


def content(case, source):
    page = case.full_pages.get(source.url) if source.kind == "page" else None
    # Multi-page PDF source IDs represent one specific page. Do not switch page numbers.
    if page and len(page["text"]) > len(source.text) and contains(page["text"], case.c["name"]):
        return page["text"]
    return source.text


def source_key(source):
    return hashlib.sha256(json.dumps(asdict(source), sort_keys=True).encode()).hexdigest()


def fingerprint(case):
    """Invalidate an assessment if receipts, payloads, or the subject changed."""
    items = [
        case.c,
        sorted(case.queries.items()),
        sorted((u, stamp, state, hashlib.sha256(raw or b"").hexdigest())
               for u, (stamp, state, raw) in case.pages.items()),
        sorted((s.kind, s.url, s.text, s.timestamp, s.page) for s in case.sources),
    ]
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


def save_state(bridge):
    path = bridge.checkpoint
    if path is None:
        return
    case = bridge.case
    data = dict(assessment_version=VERSION, contact=case.c, evidence_digest=fingerprint(case),
                sources=[asdict(s) for s in case.sources], full_pages=case.full_pages,
                trace=case.trace, browser_reads=case.browser_reads, opened=sorted(case.opened), routes=case.routes,
                read_source_ids=sorted(bridge.read_source_ids), accepted=bridge.accepted_result,
                checked=bridge.checked, inspected=sorted(bridge.inspected),
                active_sources=sorted(bridge.active_sources),
                **{k: getattr(bridge, k) for k in bridge.counters})
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        json.dump(data, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def restore_state(bridge, sqlite_path, resume):
    """Reconcile receipts before reusing a transcript. Source IDs cannot be renumbered."""
    path = bridge.checkpoint = sqlite_path.with_suffix(".investigation.json")
    case = bridge.case
    bridge.active_sources = {source_key(s) for s in case.sources}
    old = json.loads(path.read_text()) if path.exists() else None
    if old and old["contact"]["id"] != case.c["id"]:
        raise ValueError("Investigation belongs to another contact")
    if old:
        # A fresh assessment must not reset the live budget.
        bridge.new_reads = old["new_reads"]
        bridge.new_searches = old.get("new_searches", 0)
        case.browser_reads = old.get("browser_reads", 0)
    compatible = bool(resume and old and old.get("assessment_version") == VERSION
                      and old["contact"] == case.c
                      and set(old.get("active_sources", [])) <= bridge.active_sources)
    if compatible:
        restored = [Source(**s) for s in old["sources"]]
        incoming = case.sources
        if set(incoming) <= set(restored):
            case.sources = restored
            compatible = old["evidence_digest"] == fingerprint(case)
            if not compatible:
                case.sources = incoming
        else:
            compatible = False
    if compatible:
        case.full_pages = old["full_pages"]
        case.trace = old["trace"]
        case.opened = set(old["opened"])
        for url, label in old["routes"].items():
            case.offer(url, label)
        for url in case.opened:
            case.routes.pop(url, None)
        for k in bridge.counters:
            setattr(bridge, k, old[k])
        bridge.read_source_ids = set(old["read_source_ids"])
        bridge.checked = old.get("checked")
        bridge.inspected = {tuple(x) for x in old.get("inspected", [])}
        bridge.accepted_result = old["accepted"]
        bridge.seen_queries = {signature(q) for q in case.queries}
    elif sqlite_path.exists():
        # Keep the old Pi database intact for inspection, including its WAL.
        archive = sqlite_path.parent / (sqlite_path.stem + ".archive-" + str(time.time_ns()))
        archive.mkdir(mode=0o700)
        for p in (path, sqlite_path, *[sqlite_path.with_name(sqlite_path.name+s) for s in ("-wal", "-shm")]):
            if p.exists():
                p.replace(archive / p.name)
    save_state(bridge)
    return compatible
