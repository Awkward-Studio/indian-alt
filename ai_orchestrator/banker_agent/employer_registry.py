"""Reusable employer knowledge registry and reviewer feedback fixture exporter."""

import json
import os
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from contacts.services.directory_store import ROOT

from .attribution import employer_key
from .evidence import norm, owns

DEFAULT_REGISTRY = ROOT / "banker-agent" / "employer-registry.json"


def _empty_entry(firm_name):
    return {
        "firm": firm_name,
        "aliases": [],
        "domains": [],
        "team_pages": [],
        "extraction_notes": [],
        "successful_queries": [],
        "last_verified": "",
        "confirmed_count": 0,
        "observed_count": 0,
        "feedback_counts": {},
    }


def _add_unique(items, value, limit=20):
    text = str(value or "").strip()
    if text and text not in items and len(items) < limit:
        items.append(text)


def build_registry(reports=(), reviewed_proposals=()):
    """Build employer registry separating reviewer-confirmed facts from agent observations."""
    entries = {}
    feedback_totals = defaultdict(Counter)

    def ensure(firm_name):
        key = employer_key(firm_name)
        if not key:
            return None
        if key not in entries:
            entries[key] = _empty_entry(firm_name)
        return entries[key]

    for proposal in reviewed_proposals:
        meta = proposal.get("agent_meta") or {}
        fb = meta.get("reviewer_feedback") or {}
        decision = fb.get("decision")
        if decision not in ("accept", "correct", "reject"):
            continue
        firm_name = proposal.get("firm") or ""
        entry = ensure(firm_name)
        if not entry:
            continue
        key = employer_key(firm_name)
        label = fb.get("reason") or decision
        feedback_totals[key][label] += 1
        if decision in ("accept", "correct"):
            entry["confirmed_count"] += 1
            reviewed_at = str(proposal.get("reviewed_at") or "")
            if reviewed_at > entry["last_verified"]:
                entry["last_verified"] = reviewed_at
            src = str(proposal.get("source") or "")
            if src.startswith("https://") and owns(src, firm_name):
                host = (urlsplit(src).hostname or "").removeprefix("www.")
                _add_unique(entry["domains"], host)
                if any(tok in urlsplit(src).path.lower() for tok in ("team", "people", "leadership", "management", "partner")):
                    _add_unique(entry["team_pages"], src)

    for report in reports:
        # Unverified model outputs never increment confirmed_count or last_verified.
        if report.get("schema_version") != 2:
            continue
        identity = (report.get("identity_assessment") or {}).get("status")
        if identity != "confirmed":
            continue
        firm_name = report.get("employer") or (report.get("contact") or {}).get("firm") or ""
        entry = ensure(firm_name)
        if not entry:
            continue
        recorded = (report.get("contact") or {}).get("firm") or ""
        if recorded and norm(recorded) != norm(firm_name):
            _add_unique(entry["aliases"], recorded)
        entry["observed_count"] += 1
        ev_list = report.get("evidence") or []
        for sid in report.get("sources") or []:
            if not isinstance(sid, int) or not 1 <= sid <= len(ev_list):
                continue
            src = str(ev_list[sid - 1].get("url") or "")
            if src.startswith("https://") and owns(src, firm_name):
                host = (urlsplit(src).hostname or "").removeprefix("www.")
                _add_unique(entry["domains"], host)
                path = urlsplit(src).path.lower()
                if any(tok in path for tok in ("team", "people", "leadership", "management", "partner")):
                    _add_unique(entry["team_pages"], src)
        for step in report.get("trace") or []:
            if step.get("action") == "search" and step.get("query") and step.get("result") not in ("0 results", ""):
                if owns(entry["domains"][0] if entry["domains"] else "", firm_name) or any(
                    d in str(step.get("query") or "") for d in entry["domains"]
                ):
                    _add_unique(entry["successful_queries"], step["query"], limit=10)

    for key, counts in feedback_totals.items():
        entries[key]["feedback_counts"] = dict(sorted(counts.items()))

    return {
        "schema_version": 1,
        "generated_utc": datetime.now(UTC).isoformat(),
        "employers": dict(sorted(entries.items())),
    }


def save_registry(registry, path=DEFAULT_REGISTRY):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        json.dump(registry, out, ensure_ascii=False, indent=2, sort_keys=True)
    tmp.replace(path)
    return path


def load_registry(path=DEFAULT_REGISTRY):
    path = Path(path)
    if not path.is_file():
        return {"schema_version": 1, "employers": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def lookup_employer(registry, firm_name):
    """Return read-only hints for a firm name or alias. Never skips banker verification."""
    target = employer_key(firm_name)
    if not target:
        return None
    employers = (registry or {}).get("employers") or {}
    if target in employers:
        return employers[target]
    needle = norm(firm_name)
    for entry in employers.values():
        if any(norm(a) == needle for a in entry.get("aliases") or []):
            return entry
    return None


def export_feedback_fixtures(proposals):
    """Convert reviewer-decided proposals into regression fixtures without mutating history."""
    fixtures = []
    for item in proposals:
        meta = item.get("agent_meta") or {}
        fb = meta.get("reviewer_feedback") or {}
        decision = fb.get("decision")
        if decision not in ("accept", "correct", "reject"):
            continue
        fixtures.append({
            "contact_id": str(item.get("contact_id") or ""),
            "name": str(item.get("name") or ""),
            "firm": str(item.get("firm") or ""),
            "field": str(item.get("field") or ""),
            "original_proposed": str(item.get("proposed") or ""),
            "reviewer_decision": decision,
            "reviewer_reason": str(fb.get("reason") or ""),
            "saved_value": str(item.get("saved") or ""),
            "source": str(item.get("source") or ""),
            "reviewed_at": str(item.get("reviewed_at") or ""),
            "note": str(item.get("note") or ""),
        })
    return fixtures
