"""Read public employer pages first, then use a capped search for missing listings."""

import json, os, re, time, fcntl
from dataclasses import asdict
from contacts.services.directory_store import ROOT
from .archive_review import DEST
from .research import Ledger, Case
from .evidence import owns, norm, firm
from .attribution import adjacent
from ..directory_web import rank

OUT = DEST.parent / "production-review-30"


def roster():
    entries = {}
    for path in [
        "banker-campaign-v1/roster.json",
        "twenty-results.json",
        "holdout20.json",
        "fresh50.json",
        "phase2/results.json",
        "research-five-dec29/roster.json",
        "discovery-five/roster.json",
        "banker-pilot-20-v1/roster.json",
    ]:
        data = json.loads((ROOT / path).read_text())
        for r in data if isinstance(data, list) else data["ready"]:
            c = r.get("contact", r)
            entries[norm(c["name"]), norm(c["firm"])] = dict(
                id=c["id"], name=c["name"], firm=c["firm"]
            )
    for p in json.loads((DEST / "inputs.json").read_text()):
        c = entries.get((norm(p["name"]), norm(p["firm"])))
        if (
            c
            and p["sources"]
            and re.fullmatch(r"[A-Za-z .'-]+", c["name"])
            and len(c["name"].split()) >= 2
        ):
            yield c, p["sources"]


def eligible(u, c):
    return owns(u, c["firm"]) and not re.search(
        r"/(alumni|news|press|events|deals|blog|media|articles|careers)/|\.pdf", u, re.I
    )


def read(case):
    for _ in range(4):
        c = case.c
        urls = sorted(
            (u for u in case.routes if eligible(u, c) and rank(u, c["name"]) <= 2),
            key=lambda u: (rank(u, c["name"]), len(u), u),
        )
        if not urls or not case.limit:
            break
        case.open(urls[0])
        if any(adjacent(c["name"], s) for s in case.sources):
            break


def main():
    os.umask(0o077)
    OUT.mkdir(exist_ok=True)
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = Ledger(ROOT, live=True, cap=35, per_person=2)
        people = list(roster())
        print(len(people), "contacts, cumulative paid", db.spent(), flush=True)
        for paid in (False, True):
            for c, sources in people:
                path = OUT / (c["id"] + ".json")
                if path.exists() and (
                    not paid or json.loads(path.read_text())["matched"]
                ):
                    continue
                if paid and db.spent() >= 35:
                    break
                case = Case(c, db, {}, limit=6)
                for _, u, _ in sources:
                    if eligible(u, c):
                        case.offer(u, "archived")
                if paid:
                    if not db.remaining_paid(c["id"]):
                        continue
                    short = firm(re.sub(r"\(.*?\)", "", c["firm"]))
                    try:
                        q = case.query(
                            f'"{c["name"]}" "{short}" team investment banking'
                        )
                    except ValueError:
                        continue
                    hits = db.search(c["id"], q)
                    case.add_hits(hits, time.time())
                read(case)
                pages = [s for s in case.sources if s.kind == "page"]
                matched = any(adjacent(c["name"], s) for s in pages)
                old = json.loads(path.read_text()) if path.exists() else {}
                row = dict(
                    contact=c,
                    matched=matched,
                    pages=old.get("pages", []) + [asdict(s) for s in pages],
                    trace=old.get("trace", []) + case.trace,
                )
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(row, ensure_ascii=False))
                tmp.replace(path)
                print(c["name"], len(pages), matched, db.spent(), flush=True)


if __name__ == "__main__":
    main()
