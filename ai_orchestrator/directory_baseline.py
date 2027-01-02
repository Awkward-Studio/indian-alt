"""Replay an existing directory audit in isolation. No CRM or inference access."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import hashlib
import json
from importlib.metadata import version
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from contacts.services.directory_store import Store
from .directory_audit import replay
from .directory_evidence import grounded, passages
from .directory_extraction import MODEL, Output


@contextmanager
def offline():
    # Only for this standalone test process. Fail even if a caller catches the error.
    def denied(*args, **kwargs):
        raise AssertionError("Unexpected network request during replay")

    with patch("socket.getaddrinfo", side_effect=denied) as dns, patch(
        "socket.socket.connect", side_effect=denied
    ) as connect, patch("ai_orchestrator.directory_sync.directory", side_effect=denied) as crm:
        yield
        if dns.called or connect.called or crm.called:
            raise AssertionError("Replay attempted external access")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def measure(records, audit, store):
    if store.mode != "offline":
        raise ValueError("A dedicated offline store is required")
    if not records or len(records) != len(audit):
        raise ValueError("Missing or mismatched reference rows")
    counts = Counter()
    drift = []
    for i, (row, old, new) in enumerate(zip(records, audit, replay(records, store=store), strict=True)):
        person = row["contact"]
        if (person["name"], person["firm"]) != (old["name"], old["firm"]):
            raise ValueError(f"Audit order mismatch at row {i + 1}")
        before = old.get("selected", {})
        after = new.get("selected", {})
        identity = after.get("identity", {})
        counts["people"] += 1
        counts["verified"] += int(bool(identity.get("verified")))
        counts["candidates"] += int(bool(after.get("linkedin", {}).get("candidate")))
        counts["missing_queries"] += new.get("missing_queries", 0)
        changes = []
        if "linkedin" in before:
            prior = before["linkedin"].get("candidate")
            current = after.get("linkedin", {}).get("candidate")
            counts["reference_candidates"] += int(bool(prior))
            if prior != current:
                changes.append("candidate")
        if old.get("raw_hits") != new.get("raw_hits"):
            changes.append("hits")
        if before.get("identity", {}).get("status") != identity.get("status"):
            changes.append("identity")
        if before.get("identity", {}).get("verified") != identity.get("verified"):
            changes.append("verification")
        if "fields" in before and "fields" in after and list(passages(before).items()) != list(passages(after).items()):
            changes.append("packet")
        elif "extraction" in before and "fields" in after and new["status"] == "passages":
            # Never apply a historical source number to reordered passages.
            answer = Output.model_validate(before["extraction"])
            fields = grounded(after, answer.model_dump())
            if row.get("selected", {}).get("change_leads"):
                fields.pop("title", None)
            after["grounded"] = fields
            new["status"] = "grounded" if fields else "model_abstained"
        if before.get("grounded", {}) != after.get("grounded", {}):
            changes.append("fields")
        if new["status"] != old["status"]:
            changes.append("status")
        if changes:
            drift.append({"row": i + 1, "changes": changes})
        counts["status." + new["status"]] += 1
        for field in after.get("grounded", {}):
            counts["field." + field] += 1
    return {"counts": dict(counts), "drift": drift}


def baseline(checkpoint, audit):
    source = checkpoint.parent / "research.sqlite3"
    with TemporaryDirectory() as tmp, offline():
        target = Path(tmp) / source.name
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
        hashes = {key: digest(path) for key, path in (
            ("checkpoint", checkpoint), ("reference", audit), ("snapshot_copy", target)
        )}
        files = Path(__file__).parent
        sources = [*files.glob("directory_*.py"), files / "banker_research.py",
                   files / "banker_pages.py", files.parent / "requirements-agent-pilot.txt",
                   files.parent / "requirements.txt"]
        sources.extend(files.parent / "contacts/services" / name
                       for name in ("directory_store.py", "profile_discovery.py", "education_evidence.py"))
        hashes["code"] = hashlib.sha256(json.dumps(
            {p.name: digest(p) for p in sources}, sort_keys=True
        ).encode()).hexdigest()
        records = json.loads(checkpoint.read_bytes())
        result = measure(records, json.loads(audit.read_bytes()),
                         Store("offline", Path(tmp), limit=0))
        return {
            "sha256": hashes,
            "pipeline": sorted({r.get("pipeline", "unknown") for r in records}),
            "configured_model": MODEL,
            "inference": "recorded outputs only",
            "packages": {p: version(p) for p in ("pydantic-ai-slim", "pymupdf", "beautifulsoup4")},
            **result,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("audit", type=Path)
    args = parser.parse_args()
    report = baseline(args.checkpoint, args.audit)
    print(json.dumps(report, indent=2))
    raise SystemExit(int(bool(report["drift"])))
