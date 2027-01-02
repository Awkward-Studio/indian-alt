"""Prepare or run a resumable, review-only banker directory campaign."""
import argparse
from collections import Counter
import fcntl
import json
import os
import re

from contacts.services.directory_store import ACTIVE, ROOT
from .directory_brave import Memory, run
from .directory_employers import canonical, search_firm
from .directory_sync import directory, eligible, public_firm
from .directory_team import ambiguous
from .directory_page_cache import team_archive
from .directory_verification import audit, write_review


def prepare(rows):
    people = sorted((r for r in rows if r["type"] == "BANKER"), key=lambda c: c["id"])
    keys = Counter((canonical(c["name"]), search_firm(c["firm"])) for c in people)
    profiles = Counter(c.get("profile") for c in people if c.get("profile"))
    ready, held = [], []
    for c in people:
        name, firm = c["name"], c["firm"]
        reason = ""
        if not eligible(c) or ambiguous(name) or re.search(
                r"\b(?:representatives?|diligence|not|unavailable|required|unidentified|generic|desk|"
                r"personnel|finance|management|operations|bank|advisors|consultants|capital|deals|reception)\b"
                r"|\bcapital[A-Z]{3,}\b", name, re.I):
            reason = "check full name"
        elif (not public_firm(c) or not search_firm(firm) or canonical(name) == canonical(firm)
              or re.search(r"^(?:not |xyz\b|unknown\b|unavailable\b)|_x000D_", firm, re.I)):
            reason = "check employer"
        elif keys[canonical(name), search_firm(firm)] > 1 or profiles[c.get("profile")] > 1:
            reason = "duplicate identity"
        if reason:
            held.append(dict(id=c["id"], name=name, firm=firm, reason=reason))
        else:
            ready.append(dict(id=c["id"], name=name, firm=firm, profile=c.get("profile")))
    return dict(ready=ready, held=held)


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    tmp.replace(path)


def preview(root, data):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    names = Counter(c["name"].casefold() for c in data["ready"])
    for key, title in [("ready", "Search preview"), ("held", "Needs review")]:
        sheet = book.create_sheet(title)
        sheet.append(["Banker", "Recorded employer", "First query" if key == "ready" else "Hold reason",
                      "Identity check", "Contact ID"])
        for c in data[key]:
            note = "Profile on file" if c.get("profile") else ""
            if key == "ready" and names[c["name"].casefold()] > 1:
                note = "Same name across firms"
            sheet.append([c["name"], c["firm"], c.get("reason") or
                          f'"{c["name"]}" "{search_firm(c["firm"])}"', note, c["id"]])
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
        for j, width in enumerate([30, 42, 62, 28, 40], 1):
            sheet.column_dimensions[get_column_letter(j)].width = width
        for i, cells in enumerate(sheet.rows, 1):
            for cell in cells:
                cell.data_type = "s"
                cell.alignment = Alignment(wrap_text=True, vertical="center")
                cell.fill = PatternFill("solid", fgColor="143B48" if i == 1 else "EDF6F8" if i%2 else "FFFFFF")
                cell.font = Font(bold=i == 1, color="FFFFFF" if i == 1 else "143B48")
            sheet.row_dimensions[i].height = 40
    book.save(root / "directory-preview.xlsx")


def execute(root, contacts, cap, batch, per_contact, *, skip_failed=False):
    store = Memory(root)
    store.economy = store.adaptive = store.browser = store.pi_led = store.pi = True
    store.planner_model = "qwen3:4b"
    store.paid_limit = cap
    store.cache_root = ROOT
    store.team_cache = team_archive(ROOT)
    token = ACTIVE.set(store)
    reports = []
    try:
        if store.once("roster", "v1", lambda: contacts) != contacts:
            raise ValueError("Frozen campaign roster changed")
        done = {row[0] for row in store.db.execute("SELECT person FROM steps WHERE kind='completed' AND result IS NOT NULL")}
        failed = {person for (person,) in store.db.execute(
            "SELECT DISTINCT person FROM steps WHERE result IS NULL "
            "OR (kind='search' AND json_extract(result,'$.error') IS NOT NULL)")} - done
        if failed:
            save(root / "interrupted.json", [c for c in contacts if c["id"] in failed])
            if not skip_failed:
                raise RuntimeError("Inspect interrupted.json before resuming with --skip-failed")
        for c in contacts:
            if c["id"] in done or c["id"] in failed:
                continue
            if len(reports) >= batch:
                break
            store.person = c["id"]
            pending = store.db.execute("SELECT result FROM steps WHERE person=? AND kind='pending'",
                                       (c["id"],)).fetchone()
            if pending:
                report = json.loads(pending[0])
            else:
                remaining = cap - store.spent()
                previous = store.spent(person=c["id"])
                if remaining <= 0 and not previous:
                    break
                store.person_limit = min(per_contact, previous + max(0, remaining))
                report, = run(store, [c])
                if report.get("blocked") or any(q.get("error") for q in report["queries"]):
                    raise RuntimeError("Provider stopped the batch. Inspect saved receipts before resuming.")
                report["visited"] = sorted(store.page_stamps)
                with store.db:
                    store.db.execute("INSERT INTO steps VALUES (?, 'pending', 'v1', strftime('%s','now'), ?)",
                                     (c["id"], json.dumps(report)))
            reports.append(report)
        if reports:
            audit(root, reports, isolated=True)
            part = root / f"review-{len(done)+1:05d}"
            part.mkdir(exist_ok=True, mode=0o700)
            write_review(part, reports)
            save(part / "review.json", reports)
            # Only mark the batch complete after every export is durable.
            with store.db:
                store.db.executemany(
                    "INSERT INTO steps VALUES (?, 'completed', 'v1', strftime('%s','now'), ?)",
                    [(r["contact"]["id"], json.dumps(part.name)) for r in reports])
                store.db.executemany("DELETE FROM steps WHERE person=? AND kind='pending'",
                                     [(r["contact"]["id"],) for r in reports])
        return dict(completed=len(done)+len(reports), total=len(contacts), paid_or_reserved=store.spent(),
                    batch_completed=len(reports), interrupted=len(failed))
    finally:
        ACTIVE.reset(token)
        store.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true", help="Freeze the read-only roster, no public requests")
    modes.add_argument("--live", action="store_true", help="Process one batch of the frozen roster")
    parser.add_argument("--skip-failed", action="store_true", help="Leave interrupted records out without resending")
    parser.add_argument("--max-paid", type=int, help="Cumulative Brave request cap including earlier batches")
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--per-contact", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    if args.live and (not args.max_paid or args.max_paid < 1 or not 1 <= args.batch_size <= 50):
        parser.error("Specify a positive cumulative --max-paid and --batch-size 1 to 50")
    os.umask(0o077)
    root = ROOT / "banker-campaign-v1"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    roster = root / "roster.json"
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.prepare:
            if (root / "research.sqlite3").exists():
                parser.error("Campaign already started. Resume with --live.")
            data = prepare(directory())
            save(roster, data)
            preview(root, data)
            save(root / "query-preview.json", [
                dict(id=c["id"], query=f'"{c["name"]}" "{search_firm(c["firm"])}"') for c in data["ready"]])
            print(len(data["ready"]), "eligible", Counter(r["reason"] for r in data["held"]))
            return
        if not roster.exists():
            parser.error("Run --prepare first")
        data = json.loads(roster.read_text())
        print(execute(root, data["ready"], args.max_paid, args.batch_size, args.per_contact, skip_failed=args.skip_failed))


if __name__ == "__main__":
    main()
