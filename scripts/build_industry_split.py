"""Build the proposed client mapping. Run from indian-alt with the source workbooks in ../data/mappings."""
from collections import Counter, defaultdict
from pathlib import Path
import re
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

root = Path(__file__).resolve().parents[2]
combined = "Consumer & Agriculture"


def key(name):
    return " ".join(name.replace("_x000D_", " ").split())


def source(file, sheet):
    return list(load_workbook(root / "data/mappings" / file, read_only=True, data_only=True)[sheet].values)[1:]


def resolve(row, choices):
    if len(choices) == 1:
        return next(iter(choices))
    # Four repeated names span different sectors. Use the recorded activity.
    sector = {
        "Not given": "Care Delivery & Digital Health" if "Hospitals" in row[1] else "Power & Fuels",
        "Not disclosed": "Education & Training" if "Education" in row[1] else "Property & Construction",
        "Project Green": "Automotive & Mobility" if row[1] == "Electric Vehicle" else "Food & Beverages",
        "Project Sapphire/ Smartivity": "Care Delivery & Digital Health" if row[1] == "Hospitals" else "Engineering & Manufacturing",
    }[key(row[0])]
    return next(x for x in choices if x[1] == sector)


def classify(row, old, sector):
    if old != combined:
        return old, "Prior classification unresolved" if old == "Please confirm" else ""
    details = " ".join(filter(None, row[1:3])).lower()
    inputs = re.search(r"seed|fertili|irrigation|agri.?input|insecti|farming|agritech", details)
    food = sector == "Food & Beverages"
    if inputs:
        return "Agriculture", "Confirm mixed activity" if food else ""
    if sector == "Agriculture & Inputs":
        return "Agriculture", "Check branded sales vs production" if re.search("consum|food|process", details) else ""
    if food:
        if re.search("process|agri|dairy|produce|pulp|ingredient|farm|milling", details):
            return "Consumer", "Check processor, grower or finished brand"
        if not re.search("brand|beverage|fmcg|snack|retail|d2c|packaged", details):
            return "Consumer", "Verify finished goods"
    return "Consumer", ""


def build():
    baseline = source("02 - Deal Industries and Sectors.xlsx", "Deals")
    rows = source("Subsector Consolidation - All Mappings.xlsx", "All deals")
    mapping = defaultdict(set)
    for name, industry, sector in baseline:
        mapping[key(name)].add((industry, sector))
    book = Workbook()
    report = book.active
    report.title = "Industry report"
    report.append(["Industry", "Before", "Proposed", "Needs review"])
    deals = book.create_sheet("Deals")
    deals.append(["Deal", "Industry", "Sector", "Recorded subsector", "Recorded industry", "Review",
                  "Prior industry", "Deal ID", "Catalog path", "Prior review flags"])
    before, after, review, joined = Counter(), Counter(), Counter(), Counter()
    ids = [r[8] for r in rows]
    assert all(ids) and len(set(ids)) == len(rows) == len(baseline)
    for row in rows:
        name = key(row[0])
        old, sector = resolve(row, mapping[name])
        joined[name, old, sector] += 1
        industry, reason = classify(row, old, sector)
        deals.append([name, industry, sector, row[1], row[2], reason, old, row[8], row[3], row[7]])
        before[old] += 1
        after[industry] += 1
        review[industry] += bool(reason)
    assert joined == Counter((key(n), i, s) for n, i, s in baseline)
    assert not after[combined] and before[combined] == after["Consumer"] + after["Agriculture"]
    for industry in sorted(before.keys() | after.keys()):
        report.append([industry, before[industry], after[industry], review[industry]])
    report.append(["All deal IDs", len(rows), sum(after.values()), sum(review.values())])
    report.append(["IDs added or lost", 0, 0])
    report.append(["Proposal only. Use Deals → Review before applying changes."])
    report.append(["Industry and sector come from 02. Subsector and ID come from All deals."])
    for sheet, widths in [(report,[46,16,16,20]), (deals,[42,32,37,44,35,46,32,41,44,64])]:
        sheet.freeze_panes = "B2"
        sheet.sheet_view.showGridLines = False
        for i, width in enumerate(widths,1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        for cells in sheet:
            for c in cells:
                if c.data_type == "f":
                    c.data_type = "s"
                if c.row == 1:
                    c.font = Font(color="FFFFFF",bold=True)
                    c.fill = PatternFill("solid",fgColor="163550")
                elif sheet == deals and c.column == 6 and c.value:
                    c.fill = PatternFill("solid",fgColor="FFE2B8")
                elif c.row % 2 == 0:
                    c.fill = PatternFill("solid",fgColor="EFF6F6")
    deals.auto_filter.ref = deals.dimensions
    output = root / "data/mappings" / "Industry mapping - Consumer and Agriculture.xlsx"
    book.save(output)
    assert [r[7] for r in source(output.name, "Deals")] == ids
    print(len(ids), after, review)


if __name__ == "__main__":
    build()
