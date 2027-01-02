"""Private, review-only decision and source register."""

import json
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .evidence import Source, directed, grade, owns


def observation(r):
    """Build a minimal contact review record from a single reproducible page."""
    if r.get("schema_version")==2:
        from .pi_session import _build_agent_meta, validated_report
        if r["status"] not in ("review","corroborated") or not validated_report(r):
            return None
        if r.get("disagreement_type") == "employer_move" and r.get("employer"):
            return None
        c=r["contact"]
        for sid in r["sources"]:
            s=r["evidence"][sid-1]
            if not s["url"].startswith("https://") or not s["timestamp"] or r["title"] not in s["text"][:1600]:
                continue
            return dict(contact_id=c["id"],name=c["name"],firm=c["firm"],field="designation",
                        proposed=r["title"],source=s["url"],excerpt=s["text"][:1600],
                        observed_at=datetime.fromtimestamp(s["timestamp"],UTC).isoformat(),agent_meta=_build_agent_meta(r))
        return None
    if r["status"] == "corroborated":
        from .title_review import observation as corroborated

        return corroborated(r)
    if r["status"] != "review" or r.get("automatic_update") is not False:
        return None
    c = r["contact"]
    all_sources = [Source(**x) for x in r["evidence"]]
    full = SimpleNamespace(
        employer=r["employer"], title=r["title"], sources=r["sources"]
    )
    if grade(c, all_sources, full)[0] != "review":
        return None
    claim = SimpleNamespace(employer=r["employer"], title=r["title"], sources=[1])
    for i in r["sources"]:
        if not 1 <= i <= len(r["evidence"]):
            return None
        s = Source(**r["evidence"][i - 1])
        if grade(c, [s], claim)[0] != "review" or claim.title not in s.text:
            continue
        move = not owns(s.url, c["firm"])
        return {
            "contact_id": c["id"],
            "name": c["name"],
            "firm": c["firm"],
            "observed_at": datetime.fromtimestamp(s.timestamp, UTC).isoformat(),
            "field": "bank" if move else "designation",
            "proposed": "" if move else claim.title,
            "source": s.url,
            "excerpt": s.text,
        }
    return None


def profile_lead(r):
    """Return an indexed individual LinkedIn profile without requesting it."""
    items = r["evidence"]
    if "profile_source" in r:
        index = r["profile_source"]
        if (
            r.get("profile_ambiguous")
            or type(index) is not int
            or not 1 <= index <= len(items)
        ):
            return "", ""
        items = [items[index - 1]]
    for item in items:
        source = Source(**item)
        url = urlsplit(source.url)
        if (
            (url.hostname or "").split(".")[-2:] == ["linkedin", "com"]
            and url.path.startswith("/in/")
            and directed(source, r["contact"]["name"])
        ):
            return source.url, source.text
    return "", ""


def export(dest, roster, *, discovery=False):
    book = Workbook()
    book.remove(book.active)
    counts = Counter()
    observations = []

    def table(name, headers, widths):
        sheet = book.create_sheet(name)
        sheet.append(headers)
        sheet.freeze_panes = "B2"
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        return sheet

    if discovery:
        found = table(
            "Discovery",
            [
                "Banker",
                "Recorded firm",
                "Strongest evidence",
                "Indexed profile (unverified)",
                "Profile snippet",
                "Source",
                "Passage",
                "Hits returned",
                "Page attempts",
                "Readable pages",
                "Paid searches",
                "Stop",
            ],
            [24, 30, 22, 54, 75, 58, 85, 14, 14, 14, 14, 28],
        )
    summary = table(
        "Research",
        [
            "Banker",
            "Recorded employer",
            "Evidence level",
            "Candidate employer",
            "Candidate title",
            "Source IDs",
            "Basis",
            "Stop",
            "Model calls",
            "Paid",
        ],
        [24, 25, 21, 26, 35, 12, 46, 20, 12, 10],
    )
    source = table(
        "Evidence",
        ["Banker", "ID", "Source", "URL", "PDF page", "Passage"],
        [25, 8, 13, 58, 12, 100],
    )
    actions = table(
        "Actions",
        [
            "Banker",
            "Action",
            "Target",
            "Reason",
            "Validation",
            "Planner title",
            "Second title",
            "Quoted passage",
            "Independent check",
        ],
        [25, 14, 48, 58, 35, 32, 32, 62, 60],
    )
    if discovery:
        from .discovery import profile_match, shared_profile_ids

        cases = {}
        for c in roster:
            path = dest / (c["id"] + ".json")
            if path.exists():
                data = json.loads(path.read_text())
                cases[c["id"]] = SimpleNamespace(
                    c=c, sources=[Source(**s) for s in data["evidence"]]
                )
        shared = shared_profile_ids(cases.values())
    for c in roster:
        path = dest / (c["id"] + ".json")
        if not path.exists():
            continue
        r = json.loads(path.read_text())
        if r["contact"] != c:
            raise ValueError("Mismatched report")
        counts[r["status"]] += 1
        if discovery:
            r["profile_source"], r["profile_ambiguous"] = profile_match(
                cases[c["id"]], shared
            )
            reads = [t for t in r["trace"] if t["action"] == "read"]
            best = next((r["evidence"][i - 1] for i in r["sources"]), {})
            found.append(
                [
                    c["name"],
                    c["firm"],
                    r["status"],
                    *profile_lead(r),
                    best.get("url"),
                    best.get("text"),
                    sum(t.get("hits", 0) for t in r["trace"]),
                    len(reads),
                    sum(t.get("result") == "ok" for t in reads),
                    r["paid"],
                    r["stop"],
                ]
            )
        elif record := observation(r):
            observations.append(record)
        summary.append(
            [
                c["name"],
                c["firm"],
                r["status"],
                r["employer"],
                r["title"],
                ", ".join(map(str, r["sources"])),
                r["basis"],
                r["stop"],
                r["model_calls"],
                r["paid"],
            ]
        )
        for i, s in enumerate(r["evidence"], 1):
            source.append(
                [c["name"], i, s["kind"], s["url"], s["page"] or "", s["text"]]
            )
        for t in r["trace"]:
            actions.append(
                [
                    c["name"],
                    t["action"],
                    t.get("url") or t.get("query"),
                    t.get("reason"),
                    t.get("result") or t.get("validation"),
                    t.get("title"),
                    (t.get("audit") or {}).get("title"),
                    (t.get("audit") or {}).get("quote"),
                    (t.get("audit") or t.get("approval") or {}).get("reason"),
                ]
            )
    for sheet in book:
        sheet.auto_filter.ref = sheet.dimensions
        for i, row in enumerate(sheet):
            sheet.row_dimensions[i + 1].height = 76 if i else 30
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
                cell.font = Font(
                    name="Calibri",
                    size=11,
                    bold=not i,
                    color="FFFFFF" if not i else "163447",
                )
                cell.fill = PatternFill(
                    "solid",
                    fgColor="12384E" if not i else ("EFF6F5" if i % 2 else "FFFFFF"),
                )
                cell.alignment = Alignment(vertical="center", wrap_text=True)
    tmp = dest / "review.tmp"
    book.save(tmp)
    tmp.replace(dest / "review.xlsx")
    tmp = dest / "observations.tmp"
    tmp.write_text(json.dumps(observations, ensure_ascii=False, indent=2))
    tmp.replace(dest / "observations.review.json")
    print(dict(counts))
