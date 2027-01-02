"""Compare a completed live pilot with offline decisions on the same roster."""
import json
import sqlite3
from contextlib import closing

from .directory_sources import linkedin_profiles
from .directory_web import public_url


def supported(row):
    v = row["verification"]
    p = v["current_position"]
    return bool(p["firm"] and p["source"] and (
        p["state"] in {"Employer page", "Check designation"} or
        v["status"] == "employer transition"))


def followup_delta(path, person, queries):
    if len(queries) < 2 or queries[-1].get("unavailable"):
        return None
    links = []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for q in queries:
            key = " ".join(q["query"].casefold().split())
            raw, = db.execute("SELECT result FROM steps WHERE kind='search' AND person=? AND key=?",
                              (person, key)).fetchone()
            links.append({h["url"] for h in json.loads(raw)["hits"]})
    return len(links[1] - links[0])


def compare_pilot(root, dest):
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    live = root / "banker-pilot-20-v1"
    original = json.loads((live/"review-00001/review.json").read_text())
    revised = [json.loads(p.read_text())[0] for p in sorted(dest.glob("case-*/review.json"))]
    if (len(original) != 20 or len(revised) != 20 or
            [r["contact"] for r in original] != [r["contact"] for r in revised]):
        raise ValueError("Pilot roster mismatch")
    book = load_workbook(dest/"verification.xlsx")
    metrics = book.create_sheet("Pilot comparison", 0)
    review = book.create_sheet("Decisions", 1)
    book.active = 0
    metrics.append(["Measure", "Live pilot", "Offline replay", "Interpretation"])
    review.append(["Banker", "Firm on file", "Employer evidence", "Review state",
                   "Profile lead on original hits", "Profile lead on replay hits",
                   "Old follow-up", "New follow-up", "New query available", "Original profile source"])
    saved = book.create_sheet("Original profile evidence", 2)
    saved.append(["Banker", "Recorded employer", "Profile employer", "Match basis", "Other profiles",
                  "Evidence for manual review", "Headline", "Experience", "Role excerpts", "Profile source"])
    deltas = [[], []]
    leads = [0, 0]
    with closing(sqlite3.connect((live/"research.sqlite3").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for i,(before,after) in enumerate(zip(original, revised), 1):
            c = before["contact"]
            hits = [h for (raw,) in db.execute(
                "SELECT result FROM steps WHERE person=? AND kind='search' ORDER BY started", (c["id"],))
                    for h in json.loads(raw)["hits"]]
            profile = linkedin_profiles(c["name"], c["firm"], hits, c.get("profile"),
                                        before["selected"].get("links", [])).get("employment_lead") or {}
            if before["selected"].get("conflict"):
                profile = {}
            if profile:
                flags = ["Check identity and employer"]
                if profile["title_conflict"]:
                    flags.append("Titles disagree")
                if profile["historical"]:
                    flags.append("Possible prior role")
                if profile["alternative_profiles"]:
                    flags.append("Other people share this name")
                if profile["basis"] != "exact":
                    flags.append("Check legal entity")
                saved.append([c["name"], c["firm"], profile["employer"], profile["basis"],
                              profile["alternative_profiles"], " • ".join(flags), profile["headline"],
                              profile["experience"], "\n".join(profile["role_mentions"]), profile["url"]])
            v = after["verification"]
            current = v["profile_lead"] or {}
            pos = v["current_position"]
            for j,(r,lead,path) in enumerate([(before,profile,live),(after,current,dest/f"case-{i:02d}")]):
                if not supported(r) and lead and not lead["historical"]:
                    leads[j] += 1
                delta = followup_delta(path/"research.sqlite3", c["id"], r["queries"])
                if delta is not None:
                    deltas[j].append(delta)
            q = after["queries"]
            review.append([c["name"], c["firm"], pos["firm"] if supported(after) else "", pos["state"],
                           profile.get("basis"), current.get("basis"),
                           before["queries"][1]["query"] if len(before["queries"])>1 else "",
                           q[1]["query"] if len(q)>1 else "",
                           ("Missing" if q[1].get("unavailable") else "Saved") if len(q)>1 else "No follow-up",
                           profile.get("url")])
    for title,fn,note in [
        ("Employer evidence", supported, "Includes potential moves and disputed titles. Denominator is 20."),
        ("Firm and title supported", lambda r:r["verification"]["current_position"]["state"]=="Employer page",
         "No pending dispute or employer change."),
        ("Queries planned",lambda r:len(r["queries"]),"Includes missing receipts. No paid searches in replay."),
        ("Missing queries",lambda r:sum(bool(q.get("unavailable")) for q in r["queries"]),
         "No results available for evaluation. These are not zero-hit searches."),
        ("Search results reviewed",lambda r:sum(q.get("count") or 0 for q in r["queries"]),
         "Includes duplicates. Missing receipts reduce this count."),
        ("Review proposals", lambda r:bool(r.get("manual_resolution")), "No changes were applied.")]:
        metrics.append([title, sum(map(fn, original)), sum(map(fn, revised)),note])
    metrics.append(["Follow-ups with results available",*[len(x) for x in deltas],"Includes recorded empty responses."])
    metrics.append(["Follow-ups with no new links",*[x.count(0) for x in deltas],
                    "Only evaluated follow-ups count. A repeated URL may have an updated excerpt."])
    metrics.append(["Extra profile leads", *leads,
                    "New extractor applied to both evidence sets. These are review leads outside the employer-supported group."])
    for sheet,widths in [(metrics,[37,16,18,72]), (saved,[25,30,31,18,14,45,57,38,62,46]), (review,[26,31,31,29,22,22,55,55,19,50])]:
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
        for j,width in enumerate(widths,1):
            sheet.column_dimensions[get_column_letter(j)].width = width
        for i,row in enumerate(sheet.rows,1):
            sheet.row_dimensions[i].height = 48 if i == 1 else 65
            for cell in row:
                if isinstance(cell.value,str):
                    cell.data_type = "s"
                    if cell.column == 10 and public_url(cell.value):
                        cell.hyperlink = cell.value
                cell.alignment = Alignment(wrap_text=True,vertical="center")
                cell.font = Font(bold=i==1 or cell.column==1,color="FFFFFF" if i==1 else "143B48")
                cell.fill = PatternFill("solid",fgColor="143B48" if i==1 else "EDF6F8" if i%2 else "FFFFFF")
    book.save(dest/"pilot-comparison.xlsx")
    return list(metrics.values)
