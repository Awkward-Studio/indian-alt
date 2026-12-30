"""Local review export. Nothing here applies a change to the directory."""

import json
from collections import Counter
from datetime import datetime, timezone
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .evidence import usable


def draft_note(draft):
    return {
        "draft": "Both orderings agree."
        if len(draft["votes"]) > 1
        else "Only one eligible option.",
        "unstable": "Ordering changed the selected query.",
        "stop": "The model requested a stop.",
        "invalid_citation": "The citation was outside the supplied evidence.",
        "invalid_query": "The model edited the proposed search.",
        "missed_publisher": "An official publisher option was available.",
        "hold": "Manual review or no new eligible query.",
    }[draft["decision"]]


def validate(results):
    """Check cross-field invariants before replacing either private export."""
    from .next_checks import gap

    seen = set()
    for row in results:
        identifier = row["contact"]["id"]
        if identifier in seen:
            raise ValueError("Repeated contact in identity export")
        seen.add(identifier)
        if row["automatic_update"] is not False or row["paid"] != 0:
            raise ValueError("Identity replay must be read-only and offline")
        if row["title"] and (
            row["status"] not in {"page_match", "move_review"}
            or row["fields"]["designation"]["state"] != "listed"
            or row["fields"]["recency"]["state"] != "dated_listing"
            or row["fields"]["designation"]["value"] != row["title"]
        ):
            raise ValueError("Unverified title in agreed field")
        if row["status"] == "identity_hold" and (
            row["profile_source"]
            or row["education"]
            or row["history"]
            or row["headline_claims"]
        ):
            raise ValueError("Disputed identity carries profile details")
        fields = list(row["fields"].values())
        if any(f["value"] and not f["quote"] for f in fields):
            raise ValueError("Field value lacks a quotation")
        citations = [f for f in fields if f["quote"]]
        if row.get("page"):
            citations.append(row["page"])
        for key in (
            "history",
            "education",
            "documents",
            "headline_claims",
            "timing_leads",
        ):
            citations.extend(row[key])
        for fact in citations:
            i = fact["source"]
            if (
                type(i) is not int
                or not 1 <= i <= len(row["evidence"])
                or not fact["quote"]
                or fact["quote"] not in row["evidence"][i - 1]["text"]
            ):
                raise ValueError("Invalid identity report citation")
        draft = row.get("draft")
        if draft:
            if draft["sent"] is not False or draft["paid"] != 0:
                raise ValueError("Unexpected send or spend in offline draft")
            if draft["query"] and (
                gap(row) in {"manual_review", "review_evidence"}
                or draft["decision"] != "draft"
                or not draft["votes"]
            ):
                raise ValueError("A held record cannot propose a search")
            if draft["source"] is not None and (
                type(draft["source"]) is not int
                or draft["source"] < 1
                or draft["source"] not in {f["source"] for f in fields if f["quote"]}
                or not draft["query"]
                or not draft["votes"]
                or any(v.get("evidence") != draft["source"] for v in draft["votes"])
            ):
                raise ValueError("Draft references evidence outside the review")


def matched_rows(results, baseline):
    """Only compare models that received the same contacts and saved passages."""
    validate(baseline)
    old = {r["contact"]["id"]: r for r in baseline}
    if len(results) != len(old):
        raise ValueError("Different cohort sizes")
    for row in results:
        prior = old.get(row["contact"]["id"])
        if (
            not prior
            or prior["contact"] != row["contact"]
            or prior["evidence"] != row["evidence"]
        ):
            raise ValueError("Different comparison inputs")
        if ("draft" in row) != ("draft" in prior):
            raise ValueError("Different planning modes")
        yield prior, row


def write(dest, results, *, baseline=None):
    validate(results)
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers, widths):
        ws = book.create_sheet(name)
        ws.freeze_panes = "C2" if name == "Manual review" else "B2"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_title_rows = "1:1"
        ws.sheet_view.zoomScale = 85
        ws.sheet_view.showGridLines = False
        for i, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = width

        def add(*values):
            ws.append(
                [
                    ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v
                    for v in values
                ]
            )
            head = ws.max_row == 1
            ws.row_dimensions[ws.max_row].height = (
                46 if head else (32 if name == "Overview" else 84)
            )
            for cell in ws[ws.max_row]:
                link = False
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    if cell.value.startswith(("https://", "http://")) and usable(
                        cell.value
                    ):
                        cell.hyperlink = cell.value
                        link = True
                cell.alignment = Alignment(wrap_text=True, vertical="center")
                cell.fill = PatternFill(
                    "solid",
                    fgColor="134754"
                    if head
                    else ("EAF5F4" if cell.row % 2 == 0 else "FFFFFF"),
                )
                cell.font = Font(
                    name="Calibri",
                    size=11,
                    bold=head,
                    color="FFFFFF" if head else ("0069A0" if link else "183645"),
                )

                if not head and cell.value in {
                    "conflict",
                    "identity_hold",
                    "disputed",
                    "duration_mismatch",
                    "Conflicting",
                    "former_reference",
                }:
                    cell.fill = PatternFill("solid", fgColor="FCE5DA")
                    cell.font = Font(name="Calibri", bold=True, size=11, color="8A391A")
                elif not head and cell.value in {
                    "headline_lead",
                    "possible_move",
                    "different_title_scope",
                    "unstable",
                }:
                    cell.fill = PatternFill("solid", fgColor="FFF1C8")
                    cell.font = Font(name="Calibri", bold=True, size=11, color="704800")

        add(*headers)
        return add

    summary = sheet(
        "Overview",
        [
            "Cohort",
            "People",
            "Employer-linked leads incl. pages",
            "Named roles on firm pages",
            "Role leads for review",
            "Agreed firm and title",
            "Past jobs",
            "Paid queries",
            "Indexed profiles",
            "Education leads",
            "Matching isolated reads",
        ],
        [44, 12, 23, 21, 19, 19, 15, 14, 16, 16, 17],
    )
    review = sheet(
        "Manual review",
        [
            "Name",
            "Recorded firm",
            "Decision",
            "Candidate firm",
            "Role for review",
            "Agreed title",
            "Firm evidence",
            "Title evidence",
            "Timing",
            "Why",
            "Discovery",
            "Indexed profile lead",
            "Next check",
            "Record ID",
        ],
        [25, 26, 20, 26, 40, 26, 20, 20, 23, 48, 20, 44, 46, 36],
    )
    checks = sheet(
        "Field checks",
        [
            "Name",
            "Field",
            "Assessment",
            "Listed value or lead",
            "Why",
            "Quote",
            "Source ID",
            "URL",
            "Pi reading",
        ],
        [26, 18, 20, 36, 50, 62, 12, 48, 35],
    )
    evidence = sheet(
        "Evidence",
        [
            "Name",
            "Evidence type",
            "Firm on page",
            "Title on page only",
            "Passage",
            "Source",
            "ID",
            "Captured UTC",
        ],
        [24, 22, 25, 35, 68, 50, 9, 21],
    )
    headlines = sheet(
        "Headline leads",
        [
            "Name",
            "Outcome",
            "Business in excerpt",
            "Role in excerpt",
            "Company match",
            "Exact passage",
            "Source ID",
            "URL",
            "Pi link assessment",
            "Other source IDs",
        ],
        [26, 22, 30, 36, 19, 68, 10, 50, 20, 16],
    )
    timing = sheet(
        "Timing leads",
        [
            "Name",
            "Role",
            "Employer",
            "Type",
            "Date in text",
            "What to check",
            "Timing passage",
            "Source ID",
            "URL",
            "Captured UTC",
        ],
        [23, 30, 26, 22, 18, 44, 64, 10, 46, 19],
    )
    if any("draft" in r for r in results):
        drafts = sheet(
            "Unsent checks",
            [
                "Name",
                "Gap",
                "Action",
                "Draft only • never sent",
                "Basis",
                "Model citation ID",
                "Case source IDs from field checks",
                "Selection check",
                "Paid queries",
            ],
            [26, 19, 18, 60, 54, 19, 24, 52, 13],
        )
    education = sheet(
        "Education leads",
        ["Name", "Institution lead", "Exact passage", "Profile", "ID"],
        [26, 40, 60, 50, 9],
    )
    timeline = sheet(
        "Past work",
        ["Name", "Employer lead", "From", "To", "Type", "Quote", "Source", "ID"],
        [24, 30, 16, 16, 14, 72, 52, 8],
    )
    audit = sheet(
        "Model proposals",
        [
            "Name",
            "Model",
            "First ID",
            "Relation",
            "Unverified firm",
            "Unverified title",
            "Model explanation",
            "Second ID",
            "Page verdict",
            "Second title",
            "Previous firm guess",
            "Isolated name",
            "Isolated title",
            "Matches entry",
        ],
        [25, 16, 12, 14, 30, 36, 54, 12, 16, 36, 30, 25, 36, 16],
    )
    for cohort in [None, *dict.fromkeys(r["cohort"] for r in results)]:
        group = [r for r in results if not cohort or r["cohort"] == cohort]
        summary(
            cohort or "All saved records",
            len(group),
            sum(r["discovery"] not in ("name_only", "unresolved") for r in group),
            sum(bool(r.get("page")) for r in group),
            sum(bool(r["fields"]["designation"]["value"]) for r in group),
            sum(bool(r["title"]) for r in group),
            sum(len(r["history"]) for r in group),
            sum(r["paid"] for r in group),
            sum(bool(r["profile_source"]) for r in group),
            sum(len(r["education"]) for r in group),
            sum(bool(r.get("transcription_match")) for r in group),
        )
    if any("draft" in r for r in results):
        for decision, count in Counter(
            r["draft"]["decision"] for r in results if "draft" in r
        ).items():
            summary("Unsent check / " + decision, count)
    for key in ("firm", "designation", "recency"):
        for state, count in Counter(r["fields"][key]["state"] for r in results).items():
            summary(f"{key.title()} / {state}", count)
    for label, n in Counter(r["status"] for r in results).items():
        summary(label, n)
    summary(
        "Manual review only. Page text and model guesses may be wrong or out of date."
    )
    for r in results:
        name = r["contact"]["name"]

        def source(i):
            return r["evidence"][i - 1]

        profile = r["profile_source"]
        review(
            name,
            r["contact"]["firm"],
            r["status"],
            r["fields"]["firm"]["value"],
            r["fields"]["designation"]["value"],
            r["title"],
            *(r["fields"][k]["state"] for k in ("firm", "designation", "recency")),
            r["basis"],
            r["discovery"],
            source(profile)["url"] if profile else "",
            r["next_step"],
            r["contact"]["id"],
        )
        audit_read = r["field_read"] or {}
        for key, proposal in (
            ("identity", "person"),
            ("firm", "organization"),
            ("designation", "designation"),
            ("recency", "time_basis"),
        ):
            field = r["fields"][key]
            idx = field["source"]
            checks(
                name,
                key,
                field["state"],
                field["value"],
                field["reason"],
                field["quote"],
                idx,
                source(idx)["url"] if idx else "",
                audit_read.get(proposal, ""),
            )
        for claim in r["headline_claims"]:
            i = claim["source"]
            headlines(
                name,
                "Conflicting"
                if r["status"] == "conflict"
                else "Unverified"
                if claim["model_link"] == "transcribed"
                else "Reference only"
                if claim["model_link"] == "not_requested"
                else "Withheld",
                claim["employer"],
                claim["title"],
                "Related label" if claim["alias"] else "Name match",
                claim["quote"],
                i,
                source(i)["url"],
                claim["model_link"],
                ", ".join(map(str, claim["other_sources"])),
            )
        for cue in r["timing_leads"]:
            i = cue["source"]
            why = {
                "duration_mismatch": "The displayed tenure and capture date differ. Check for stale data.",
                "since": "Reported start only. Confirm the role is still held.",
                "as_of": "Dated directory statement. Check the employer's own listing.",
                "open_range": "The period is open in this source. Its last update is unknown.",
                "claims_current": "The source says currently without an effective date.",
            }
            timing(
                name,
                cue["title"],
                cue["employer"],
                cue["kind"],
                cue["date"],
                why[cue["kind"]],
                cue["quote"],
                i,
                source(i)["url"],
                datetime.fromtimestamp(source(i)["timestamp"], timezone.utc)
                .date()
                .isoformat(),
            )
        if "draft" in r:
            draft = r["draft"]
            drafts(
                name,
                draft["gap"],
                draft.get("decision", "hold"),
                draft["query"],
                draft["why"],
                draft["source"] or ("None provided" if draft["query"] else ""),
                ", ".join(map(str, draft["case_sources"])),
                draft_note(draft),
                draft["paid"],
            )
        for doc in r["documents"]:
            idx = doc["source"]
            evidence(
                name,
                "PDF page " + str(doc["page"]),
                "",
                doc["title"],
                doc["quote"],
                source(idx)["url"],
                idx,
                datetime.fromtimestamp(source(idx)["timestamp"], timezone.utc).strftime(
                    "%Y-%m-%d %H:%M"
                ),
            )
        page = r.get("page", {})
        for i in dict.fromkeys(
            [
                page.get("source"),
                (r.get("second") or {}).get("index"),
                r.get("dispute"),
                *(
                    idx
                    for claim in r["headline_claims"]
                    for idx in [claim["source"], *claim["other_sources"]]
                ),
                *r["sources"],
                profile,
                *(field["source"] for field in r["fields"].values()),
                *(
                    [r["raw"]["source"]]
                    if r["raw"] and 1 <= r["raw"]["source"] <= len(r["evidence"])
                    else []
                ),
            ]
        ):
            if not i:
                continue
            s = source(i)
            card = page if i == page.get("source") else {}
            evidence(
                name,
                "Conflicting role"
                if i == r.get("dispute")
                else "Disputed identity"
                if r["status"] == "identity_hold"
                else s["kind"],
                card.get("employer", ""),
                card.get("title", ""),
                card.get("quote", s["text"]),
                s["url"],
                i,
                datetime.fromtimestamp(s["timestamp"], timezone.utc).strftime(
                    "%Y-%m-%d %H:%M"
                ),
            )
        for e in r["education"]:
            education(
                name,
                e["institution"],
                e["quote"],
                source(e["source"])["url"],
                e["source"],
            )
        for e in r["history"]:
            timeline(
                name,
                e["employer"],
                e["start"],
                e["end"],
                e["kind"],
                e["quote"],
                source(e["source"])["url"],
                e["source"],
            )
        a, b = r["raw"] or {}, r["second"] or {}
        audit(
            name,
            r["model"],
            a.get("source"),
            a.get("relation"),
            a.get("employer"),
            a.get("title"),
            a.get("reason"),
            b.get("index"),
            b.get("disposition"),
            b.get("title"),
            b.get("previous"),
            (r.get("focused") or {}).get("person"),
            (r.get("focused") or {}).get("title"),
            r.get("transcription_match"),
        )
    if baseline is not None:
        compare = sheet(
            "Model comparison",
            [
                "Banker",
                "Assessment",
                "Baseline model",
                "Baseline state",
                "Baseline value",
                "Source ID",
                "Trial model",
                "Trial state",
                "Trial value",
                "Source ID",
                "Change",
            ],
            [25, 18, 21, 22, 40, 12, 23, 22, 40, 12, 16],
        )
        for prior, current in matched_rows(results, baseline):

            def values(item, field):
                if field == "Unsent check":
                    draft = item["draft"]
                    return [
                        item["model"],
                        draft["decision"],
                        draft["query"],
                        draft["source"],
                    ]
                fact = item["fields"][field]
                return [item["model"], fact["state"], fact["value"], fact["source"]]

            names = list(current["fields"])
            if "draft" in current:
                names.append("Unsent check")
            for field in names:
                before, after = values(prior, field), values(current, field)
                change = (
                    "State"
                    if before[1] != after[1]
                    else "Value"
                    if before[2] != after[2]
                    else "Citation"
                    if before[3] != after[3]
                    else "Same"
                )
                compare(current["contact"]["name"], field, *before, *after, change)
    overview = book["Overview"]
    overview.row_dimensions[overview.max_row].height = 58
    for ws in book.worksheets[1:]:
        ws.auto_filter.ref = ws.dimensions
    with TemporaryDirectory(dir=dest) as tmp:
        from pathlib import Path

        path = Path(tmp)
        book.save(path / "review.xlsx")
        (path / "results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2)
        )
        for filename in ("results.json", "review.xlsx"):
            (path / filename).chmod(0o600)
            (path / filename).replace(dest / filename)
