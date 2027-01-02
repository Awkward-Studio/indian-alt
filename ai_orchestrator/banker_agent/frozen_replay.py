"""Immutable Pi run inputs. This module never constructs a live Case or Ledger."""

import argparse
import hashlib
import json
import re
import sqlite3
import statistics
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from contacts.services.directory_store import ROOT

from .evidence import Source

ARCHIVE = ROOT / "banker-agent"
DEFAULT_SNAPSHOT = ARCHIVE / "benchmarks" / "frozen-20261230-v1"
DEFAULT_EXPECTATIONS = ARCHIVE / "benchmarks" / "expectations-v1.json"
SCHEMA = 1


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def save_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as file:
        path.chmod(0o600)
        file.write(canonical(value))


def _read(path):
    return json.loads(path.read_bytes())


def _copy(source, dest):
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if source.suffix == ".sqlite3":
        # Include committed WAL transactions without copying transient SQLite files.
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            with closing(sqlite3.connect(dest)) as target:
                db.backup(target)
    else:
        dest.write_bytes(source.read_bytes())
    dest.chmod(0o600)


def _receipts(path, ids):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for person in sorted(ids) for r in db.execute(
            "SELECT person, kind, key, started, result FROM steps WHERE person=? ORDER BY started,kind,key",
            (person,),
        )]


def _capture_run(folder, out):
    artifacts = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("A snapshot cannot follow linked artifacts")
        if not path.is_file() or path.name.endswith(("-wal", "-shm", "-journal", ".tmp", ".lock")):
            continue
        target = out / path.relative_to(folder)
        _copy(path, target)
        artifacts[path.relative_to(folder).as_posix()] = digest(target.read_bytes())
    contacts = {}
    for f in sorted(out.glob("*.json")):
        data = _read(f)
        if not isinstance(data, dict) or not {"contact","session","evidence"} <= data.keys():
            continue
        key = data["contact"]["id"]
        if key != f.stem or not re.fullmatch(r"[a-zA-Z0-9_-]+",key) or key in contacts:
            raise ValueError("Invalid or duplicated case in " + folder.name)
        contacts[key] = {
            "source_count": len(data["evidence"]),
            "input_hash": digest(canonical([data["contact"], data["evidence"]])),
            "database": f"sessions/{key}.sqlite3" in artifacts,
            "transcript": bool(data["session"].get("transcript")),
            "jsonl": f"sessions/{key}.transcript.jsonl" in artifacts,
            "last_modified": datetime.fromtimestamp((folder/f.name).stat().st_mtime,UTC).isoformat(),
        }
    sessions = {p.stem for p in (out / "sessions").glob("*.sqlite3")}
    return {
        "contacts": contacts,
        "unexported_sessions": sorted(sessions - contacts.keys()),
        "staging": "staging-observations.json" in artifacts,
        "budget": "budget.json" in artifacts,
        "pages": len(list((out/"pages").glob("*.json"))),
        "artifacts": artifacts,
    }


def freeze(base=ARCHIVE, dest=DEFAULT_SNAPSHOT):
    """Copy each historical run intact. A partial export is counted as partial."""
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"input"
        stage.mkdir(mode=0o700)
        runs = {}
        ids = set()
        for folder in sorted(base.glob("pi-session-*")):
            if folder.is_dir() and not folder.is_symlink() and (folder/"sessions").is_dir():
                run = _capture_run(folder, stage/folder.name)
                runs[folder.name] = run
                ids.update(run["contacts"])
                ids.update(run["unexported_sessions"])
        if not ids:
            raise ValueError("No saved Pi sessions found")
        receipts = _receipts(base.parent/"banker-loop-v1"/"research.sqlite3",ids)
        extra = {}
        if receipts is not None:
            save_json(stage/"ledger.json",receipts)
            extra["ledger.json"] = digest(canonical(receipts))
        for audit in sorted(base.glob("autonomous-evidence-audit-*.md")):
            if not audit.is_symlink():
                _copy(audit, stage/audit.name)
                extra[audit.name] = digest((stage/audit.name).read_bytes())
        manifest = {"schema":SCHEMA, "captured_utc":datetime.now(UTC).isoformat(),
                    "runs":runs, "shared":extra,"ledger_receipts": None if receipts is None else len(receipts)}
        save_json(stage/"manifest.json",manifest)
        stage.rename(dest)
    return manifest


def verify_snapshot(snapshot):
    manifest = _read(snapshot/"manifest.json")
    if manifest.get("schema") != SCHEMA:
        raise ValueError("Unsupported snapshot schema")
    expected = dict(manifest["shared"])
    for name,run in manifest["runs"].items():
        expected.update({f"{name}/{k}":v for k,v in run["artifacts"].items()})
    actual = {}
    for path in snapshot.rglob("*"):
        if path.is_symlink():
            raise ValueError("Linked file inside frozen snapshot")
        if path.is_file() and path != snapshot/"manifest.json":
            actual[path.relative_to(snapshot).as_posix()] = digest(path.read_bytes())
    if actual != expected:
        raise ValueError("Frozen evidence is missing, changed, or has extra files")
    return manifest


class OfflineLedger:
    live = False

    def spent(self, _person):
        return 0

    def remaining_paid(self, _person):
        return 0


def restore(folder, record, date):
    """Only attach case-local, successfully opened pages from the same run."""
    sources = [Source(**entry) for entry in record["evidence"]]
    trace = record["trace"]
    pages = {}
    opened = {step["url"] for step in trace if step.get("action")=="read" and step.get("result")=="ok"}
    for url in sorted(opened):
        path = folder/"pages"/(digest(url.encode())[:24]+".json")
        if path.is_file():
            page = _read(path)
            if page["url"] != url:
                raise ValueError("Full-page URL mismatch")
            stamps = {s.timestamp for s in sources if s.url==url and s.kind in ("page","pdf")}
            if not stamps or page["timestamp"] in stamps:
                pages[url] = page
    queries = {step["query"]:None for step in trace if step.get("action")=="search"}
    return SimpleNamespace(c=record["contact"].copy(), sources=sources, full_pages=pages,
                           pages={}, opened=opened, ledger=OfflineLedger(), limit=0,
                           routes={}, trace=list(trace), queries=queries, used=set(queries),
                           as_of=date)


def records(snapshot=DEFAULT_SNAPSHOT):
    """Yield separate observations for repeated contacts across model runs."""
    metadata = verify_snapshot(snapshot)
    for run, spec in metadata["runs"].items():
        for key, facts in spec["contacts"].items():
            record = _read(snapshot/run/(key+".json"))
            if record["contact"]["id"]!=key or digest(canonical([record["contact"],record["evidence"]]))!=facts["input_hash"]:
                raise ValueError("Invalid frozen identity or evidence register")
            yield run,record,restore(snapshot/run,record,facts["last_modified"][:10])


def check_expectation(ev, expected):
    """Evaluate one v2 assessment dict against one expectations-v1 entry."""
    rule = expected["rule"]
    want_title = expected.get("title", "")
    want_emp = expected.get("employer", "")
    if rule == "warn":
        ok = ev["status"] == "review" and ev["title"] == want_title and bool(ev["title_discrepancies"])
    elif rule == "conflict":
        ok = ev["status"] == "conflict" and not ev["title"]
    elif rule == "move":
        ok = (
            ev["status"] == "review"
            and ev["disagreement_type"] == "employer_move"
            and ev["employer"] == want_emp
            and (not want_title or ev["title"] == want_title)
        )
    elif rule == "hold":
        ok = not ev["title"] or ev["status"] in ("lead", "unresolved", "conflict")
    elif rule == "listing":
        ok = ev["status"] == "review" and ev["title"] == want_title
    elif rule == "secondary":
        ok = ev["status"] == "corroborated" and ev["title"] == want_title
    elif rule == "single":
        ok = ev["status"] == "title_lead" and ev["title"] == want_title
    elif rule == "stale":
        ok = ev["status"] == "conflict" and "stale" in (ev.get("recency_assessment") or "").lower()
    elif rule == "identity":
        ok = (ev.get("identity_assessment") or {}).get("status") == "ambiguous" and not ev["title"]
    else:
        return False, f"unknown rule {rule}"
    detail = f"status={ev['status']} title={ev['title']!r} dispute={ev['disagreement_type']!r}"
    return ok, detail


def _percentile(values, pct):
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((len(ordered) - 1) * pct)))
    return ordered[idx]


def _run_model(snapshot, run, sess):
    model = str((sess or {}).get("model") or "").strip()
    if model:
        return model
    log = Path(snapshot) / run / "progress.log"
    if log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.search(r"Starting Pi session \(([^)]+)\)", line)
            if match:
                return match.group(1).strip()
    return "unknown"


def evaluate(snapshot=DEFAULT_SNAPSHOT, expectations_path=DEFAULT_EXPECTATIONS):
    """Replay every frozen investigation read-only and compute P9.2 quality metrics."""
    from .pi_session import _assessment

    expected_rows = _read(Path(expectations_path)) if Path(expectations_path).is_file() else []
    exp_map = {(e["run"], e["id"]): e for e in expected_rows}

    by_status = Counter()
    by_dispute = Counter()
    by_identity = Counter()
    by_run = defaultdict(lambda: {
        "model": "",
        "investigations": 0,
        "accepted": 0,
        "fallbacks": 0,
        "expectation_passed": 0,
        "expectation_failed": 0,
        "expectation_errors": 0,
        "tool_calls": [],
        "contact_ids": [],
    })
    distinct = set()
    all_calls = []
    passed = failed = errors = 0
    accepted_total = fallback_total = 0
    total_sources = unique_groups = 0
    unsupported_dates = namesake_leaks = 0
    cases_out = []
    model_cache = {}

    for run, record, case in records(snapshot):
        sess = record.get("session") or {}
        if run not in model_cache:
            model_cache[run] = _run_model(snapshot, run, sess)
        model = str(sess.get("model") or model_cache[run])
        accepted = bool(sess.get("accepted"))
        calls = int(sess.get("tool_calls") or 0)
        cid = case.c["id"]
        distinct.add(cid)
        all_calls.append(calls)
        accepted_total += int(accepted)
        fallback_total += int(not accepted)
        rb = by_run[run]
        rb["model"] = model
        rb["investigations"] += 1
        rb["accepted"] += int(accepted)
        rb["fallbacks"] += int(not accepted)
        rb["tool_calls"].append(calls)
        rb["contact_ids"].append(cid)

        try:
            ev = _assessment(case.c, case.sources, case.full_pages)
        except Exception as exc:
            errors += 1
            rb["expectation_errors"] += 1
            cases_out.append({
                "run": run, "contact_id": cid, "name": case.c.get("name", ""),
                "model": model, "ok": False, "error": f"{type(exc).__name__}: {exc}",
            })
            continue

        by_status[ev["status"]] += 1
        if ev["disagreement_type"]:
            by_dispute[ev["disagreement_type"]] += 1
        ident = (ev.get("identity_assessment") or {}).get("status") or "unknown"
        by_identity[ident] += 1
        total_sources += len(ev["evidence_register"])
        unique_groups += len(ev["evidence_groups"])
        if ident in ("ambiguous", "unknown") and (ev["education_leads"] or ev["past_work"]):
            namesake_leaks += 1
        if ev.get("newest_year_mentioned") is not None:
            as_of_years = {
                t["date"][:4]
                for row in ev["evidence_register"]
                for t in row.get("role_dates") or []
                if t.get("kind") == "as_of" and t.get("date")
            }
            if str(ev["newest_year_mentioned"]) not in as_of_years:
                unsupported_dates += 1

        exp = exp_map.get((run, cid))
        ok = True
        detail = ""
        if exp:
            ok, detail = check_expectation(ev, exp)
            if ok:
                passed += 1
                rb["expectation_passed"] += 1
            else:
                failed += 1
                rb["expectation_failed"] += 1
        cases_out.append({
            "run": run,
            "contact_id": cid,
            "name": case.c.get("name", ""),
            "model": model,
            "accepted": accepted,
            "tool_calls": calls,
            "status": ev["status"],
            "employer": ev["employer"],
            "title": ev["title"],
            "identity": ident,
            "disagreement_type": ev["disagreement_type"],
            "discrepancies": len(ev["title_discrepancies"]),
            "education_leads": len(ev["education_leads"]),
            "past_work": len(ev["past_work"]),
            "expected_rule": exp["rule"] if exp else "",
            "ok": ok,
            "detail": detail,
        })

    return {
        "schema_version": 1,
        "snapshot": str(snapshot),
        "total_investigations": len(cases_out),
        "distinct_contacts": len(distinct),
        "expectation_passed": passed,
        "expectation_failed": failed,
        "expectation_errors": errors,
        "accepted_finishes": accepted_total,
        "fallback_outcomes": fallback_total,
        "by_status": dict(sorted(by_status.items())),
        "disagreement_types": dict(sorted(by_dispute.items())),
        "identity_statuses": dict(sorted(by_identity.items())),
        "total_sources": total_sources,
        "unique_evidence_groups": unique_groups,
        "duplicate_sources_grouped": total_sources - unique_groups,
        "unsupported_dates_count": unsupported_dates,
        "namesake_edu_leaks": namesake_leaks,
        "tool_calls_median": statistics.median(all_calls) if all_calls else 0,
        "tool_calls_p90": _percentile(all_calls, 0.9),
        "automatic_updates": 0,
        "by_run": dict(sorted(by_run.items())),
        "cases": cases_out,
    }


def main():
    from .model_routing import compare_model_runs

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "verify", "evaluate", "models"])
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--expectations", type=Path, default=DEFAULT_EXPECTATIONS)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    if args.action in ("evaluate", "models"):
        report = evaluate(args.snapshot, args.expectations)
        payload = report if args.action == "evaluate" else compare_model_runs(report)
        if args.out:
            args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = args.out.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(args.out)
        if args.action == "evaluate":
            print(
                f"Evaluated {report['total_investigations']} investigations "
                f"({report['distinct_contacts']} distinct): "
                f"{report['expectation_passed']} pass, {report['expectation_failed']} fail, "
                f"{report['expectation_errors']} error"
            )
            print("Statuses:", json.dumps(report["by_status"]))
            print("Disagreements:", json.dumps(report["disagreement_types"]))
            print("Duplicates grouped:", report["duplicate_sources_grouped"], "Unsupported dates:", report["unsupported_dates_count"], "Namesake leaks:", report["namesake_edu_leaks"])
        else:
            print(json.dumps(payload, indent=2))
        return
    manifest = freeze(dest=args.snapshot) if args.action == "freeze" else verify_snapshot(args.snapshot)
    for name, row in manifest["runs"].items():
        print(name, len(row["contacts"]), "reports,", len(row["unexported_sessions"]), "unexported,", row["pages"], "pages")
    print("Manifest SHA256", digest(canonical(manifest)))


if __name__=="__main__":
    main()
