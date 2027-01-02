"""Compare extraction on fixed public search receipts, without any live provider."""
from contextlib import closing
import json
import os
import sqlite3
import sys
import time
import zlib

from contacts.services.directory_store import ACTIVE, ROOT
from .directory_brave import Memory, MissingReceipt, run
from .directory_page_cache import team_archive
from .directory_verification import audit, write_review


def local_only(event, args):
    if event == "socket.connect" and args[1] != ("127.0.0.1", 11434):
        raise RuntimeError("Only local inference is permitted")
    if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
        raise RuntimeError("External resolution disabled")


def corpus(root):
    paths = [root / f"brave-economy-{i}-v1-browser" for i in range(1, 6)]
    paths += [root / "brave-ten-v12"]
    paths += [root / "unseen-live-five" / f"case-{i}" for i in range(1, 6)]
    people = [r["contact"] for path in paths for r in json.loads((path / "review.json").read_text())]
    searches = {c["id"]: [] for c in people}
    if len(people) != 20 or len(searches) != 20:
        raise ValueError("Expected twenty distinct contacts")
    paths.extend(sorted(root.glob("priority-current-*")))
    pages = {}
    for dbfile in sorted(root.glob("**/research.sqlite3")):
        if any(part.startswith(("benchmark-", "banker-campaign-", "unseen-upgrade-")) for part in dbfile.parts):
            continue
        with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            if dbfile.parent in paths:
                for person, key, stamp, raw in db.execute(
                        "SELECT person,key,started,result FROM steps WHERE kind='search' ORDER BY started"):
                    if person in searches and raw:
                        data = json.loads(raw)
                        if "hits" in data:
                            searches[person].append((key, data.get("original_time", stamp), data["hits"]))
            for kind, url, stamp, raw in db.execute(
                    "SELECT kind,lookup,stamp,payload FROM snapshots WHERE kind IN ('page','pdf') AND source='ok'"):
                if stamp > pages.get((kind, url), (0,))[0]:
                    pages[kind, url] = stamp, raw
    return people, searches, pages


class Archive(Memory):
    """Present all historical results once per person. Only selected URLs can return bytes."""
    economy = True
    adaptive = True
    pi_led = True
    paid_limit = 0
    reused = True
    search_error = None

    def __init__(self, root):
        super().__init__(root)
        self.extractions = set()

    def once(self, kind, key, fn, limit=None):
        if kind in ("facts", "extract"):
            self.extractions.add((kind, key))
        return super().once(kind, key, fn, limit)

    def search(self, query):
        merged = []
        for key, stamp, hits in self.receipts:
            self.once("search", key, lambda: dict(hits=hits, reused=True, original_time=stamp))
            merged.extend(hits)
        return merged

    def page(self, url, reader, *, kind="page"):
        def fetch():
            saved = self.team_cache.get(url) if kind == "page" else None
            saved = saved or self.archive.get((kind, url))
            if not saved:
                return dict(state="not archived", bytes=0)
            stamp, data = saved
            with self.db:
                self.db.execute("INSERT INTO snapshots VALUES (?,?,?,?,?)", (kind, url, stamp, "ok", data))
            return dict(state="ok", bytes=len(zlib.decompress(data)), original_time=stamp)
        try:
            result = self.once("read", url, fetch, 10)
        except RuntimeError as exc:
            if str(exc) == "read limit":
                return "budget", b""
            raise
        page = self.get(kind, url, float("inf"))
        if page:
            self.page_stamps[url] = page[0]
        return result["state"], page[2] if page else b""


class QueryArchive(Archive):
    """Run the campaign planner against exact query receipts without provider access."""
    planner_model = "qwen3:4b"
    person_limit = 2

    def prior_hits(self, key):
        matches = [(stamp, hits) for q, stamp, hits in self.receipts if q == key]
        return max(matches, key=lambda row: row[0])[1] if matches else None

    def search(self, query):
        key = " ".join(query.casefold().split())
        matches = [(stamp, hits) for q, stamp, hits in self.receipts if q == key]
        if not matches:
            raise MissingReceipt(query)
        stamp, hits = max(matches, key=lambda row: row[0])
        result = self.once("search", key, lambda: dict(hits=hits, reused=True, original_time=stamp))
        return result["hits"]


def pilot_corpus(root):
    """Test the live roster, including its replacement, using saved evidence only."""
    pilot = root / "banker-pilot-20-v1"
    people = json.loads((pilot / "roster.json").read_text())["ready"]
    _, searches, pages = corpus(root)
    searches = {c["id"]: searches.get(c["id"], []) for c in people}
    if len(searches) != 20 or len(people) != 20:
        raise ValueError("Expected twenty unique pilot contacts")
    with closing(sqlite3.connect((pilot / "research.sqlite3").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for person, key, stamp, raw in db.execute(
                "SELECT person,key,started,result FROM steps WHERE kind='search' AND result IS NOT NULL"):
            row = json.loads(raw)
            if "hits" in row and person in searches:
                searches[person].append((key, row.get("original_time", stamp), row["hits"]))
    return people, searches, pages


def benchmark(dest, root=ROOT, *, exact=False, pilot=False):
    if pilot and not exact:
        raise ValueError("Pilot evaluation requires exact query matching")
    people, searches, pages = pilot_corpus(root) if pilot else corpus(root)
    cache = team_archive(root)
    results = []
    dest.mkdir(mode=0o700, exist_ok=True)
    for i, contact in enumerate(people, 1):
        path = dest / f"case-{i:02d}"
        m = QueryArchive(path) if exact else Archive(path)
        m.archive = pages
        m.team_cache = cache
        m.receipts = searches[contact["id"]]
        token = ACTIVE.set(m)
        try:
            started = time.monotonic()
            r, = run(m, [contact])
            r["visited"] = sorted(m.page_stamps)
            if not exact:
                r["queries"] = [dict(action="archive", query=q, count=len(h), reused=True)
                                for q, _, h in m.receipts]
                if r["selected"].get("stop_reason") == "paid cap":
                    r["selected"]["stop_reason"] = "archive exhausted"
            audit(path, [r], isolated=True)
            r["model_steps"] = len(m.extractions)
            results.append(r)
            (path/"review.json").write_text(json.dumps([r], ensure_ascii=False))
            print(i, len(r["read_trace"]), r["model_steps"], r["verification"]["current_position"]["state"],
                  round(time.monotonic()-started, 1), flush=True)
        finally:
            ACTIVE.reset(token)
            m.db.close()
    write_review(dest, results)
    return results



def compare_runs(before, after):
    """Pair receipts by identity and report evidence coverage, not inferred accuracy."""
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    def read(folder):
        rows = [json.loads(p.read_text())[0] for p in sorted(folder.glob("case-*/review.json"))]
        return {r["contact"]["id"]: r for r in rows}

    baseline, current = read(before), read(after)
    if len(baseline) != 20 or baseline.keys() != current.keys():
        raise ValueError("Unpaired contacts")
    book = load_workbook(after/"verification.xlsx")
    summary = book.create_sheet("Results", 0)
    book.active = 0
    summary.append(["Banker", "Recorded firm", "Current firm evidence", "Designation evidence",
                    "Review decision", "Education or credentials", "Previous employers", "Main source"])
    checks = book.create_sheet("Before and after", 1)
    checks.append(["Banker", "Archived queries", "Hits", "Before", "After", "Page attempts before",
                   "Page attempts after", "Extraction steps before", "Extraction steps after"])
    for key, new in current.items():
        old = baseline[key]
        if new["contact"] != old["contact"] or new["queries"] != old["queries"]:
            raise ValueError("Search evidence changed")
        v, c = new["verification"], new["contact"]
        pos = v["current_position"]
        confirmed = pos["state"] in ("Employer page", "Check designation") or (
            v["status"] == "employer transition" and pos["firm"])
        bios = v.get("biographies", [])
        credentials = list(dict.fromkeys(value for fact in bios for value in fact["education"]))
        earlier = list(dict.fromkeys(value for fact in bios for value in fact["history"]))
        for finding in v["findings"]:
            if finding["kind"] == "dated appointment":
                credentials.extend("Profile lead only • "+s for s in finding.get("credentials", []))
        label = pos["state"]
        source = pos["source"] or next((f["url"] for f in v["findings"]), "")
        if label == "Check designation":
            label = "Disputed title • "+v["timeline"]["reason"]
        elif label == "Check identity and firm":
            label = "Review move and conflicting profiles"
        elif label == "Check new firm":
            label = "Review employer change"
        elif v["status"] == "historical PDF":
            label = "Historical role only • check identity"
        elif v["status"] == "dated appointment":
            label = "Historical appointment only • check identity"
        elif v["status"] == "full name required":
            label = "Full name missing • no search"
        elif not any(q["count"] for q in new["queries"]):
            label = "No archived results"
        summary.append([c["name"], c["firm"], pos["firm"] if confirmed else "",
                        pos["designation"] if confirmed else "", label,
                        " • ".join(credentials), " • ".join(earlier), source])
        checks.append([c["name"], len(new["queries"]), sum(q["count"] for q in new["queries"]),
                       old["verification"]["status"], v["status"], len(old["read_trace"]),
                       len(new["read_trace"]), old["model_steps"], new["model_steps"]])
    totals = [sum(row[i] for row in list(checks.values)[1:]) if i in (1,2,5,6,7,8) else "" for i in range(9)]
    totals[0] = "All contacts"
    checks.append(totals)
    checks.append(["Method", "", "", "One evidence pool per person", "Local models and archived pages only",
                   "Missing URLs count as attempts", "No live searches", "Distinct extraction steps",
                   "Retries within one step are not counted"])
    for sheet, widths in [(summary, [25,29,29,35,44,47,40,46]), (checks,[24,16,12,26,26,19,19,20,20])]:
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(widths))}21"
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        for i, row in enumerate(sheet.rows, 1):
            sheet.row_dimensions[i].height = 38 if i == 1 else 72
            for cell in row:
                bg = "143B48" if i == 1 else "EDF6F8" if i%2 else "FFFFFF"
                if sheet == summary and i > 1 and cell.column == 5:
                    bg = "D8F3E6" if cell.value == "Employer page" else "FFF1D9"
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    if cell.column == 8 and cell.value.startswith("https://"):
                        cell.hyperlink = cell.value
                cell.fill = PatternFill("solid", fgColor=bg)
                cell.font = Font(bold=i == 1 or cell.column == 1, color="FFFFFF" if i == 1 else "143B48")
                cell.alignment = Alignment(wrap_text=True, vertical="center")
    book.save(after/"comparison.xlsx")
    return totals


if __name__ == "__main__":
    os.umask(0o077)
    sys.addaudithook(local_only)
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exact", action="store_true", help="Only return matching queries to Pi")
    parser.add_argument("--pilot", action="store_true", help="Match exact queries against saved live pilot receipts")
    args = parser.parse_args()
    if args.pilot:
        from .directory_pilot_report import compare_pilot
        dest = ROOT / "benchmark-pilot-final"
        benchmark(dest, exact=True, pilot=True)
        compare_pilot(ROOT, dest)
        sys.exit(0)
    dest = ROOT / ("benchmark-20-queries" if args.exact else "benchmark-20-checked")
    benchmark(dest, exact=args.exact)
    if not args.exact and (ROOT / "benchmark-20").is_dir():
        print(compare_runs(ROOT / "benchmark-20", ROOT / "benchmark-20-checked"))
