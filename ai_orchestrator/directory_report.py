"""Render a private, offline review table from directory_sync JSON."""
import json
from contacts.services.education_evidence import education_hold, education_holds, REASONS
import os
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import urlsplit


def link(url, label):
    if urlsplit(url).scheme != "https":
        return escape(label)
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(label)}</a>'


def profile_summary(report):
    profiles = report.get("linkedin", {})
    parts = []
    if profiles.get("ambiguous"):
        parts.append("<strong>Multiple LinkedIn candidates. Check identity.</strong>")
    if report.get("profile_change_review"):
        parts.append("<strong>Check employer history against the headline.</strong>")
    for p in profiles.get("profiles", []):
        parts.append("<strong>" + link(p["url"], "LinkedIn • " + p["match"]) + "</strong>")
        for key, values in p["fields"].items():
            parts.append(escape(key.title()+" • "+" / ".join(values)))
        parts.append("<details><summary>Public search excerpts</summary>" +
                     "<hr>".join(escape(s) for s in p["snippets"]) + "</details>")
    return parts


def document_summary(report):
    docs = report.get("documents", {})
    lines = []
    for item in docs.get("evidence", []):
        page = item["page"]
        url = item["url"] + (f"#page={page}" if page else "")
        label = item["kind"].title() + (f" • page {page}" if page else "") + " • " + item["basis"]
        lines.append(link(url,label) + "<br>" + escape(item["excerpt"]))
    checks = [link(c["url"], c["kind"] + " • " + c.get("status","deferred"))
              for c in docs.get("candidates", [])]
    if checks:
        lines.append("<details><summary>Document checks</summary>"+"<br>".join(checks)+"</details>")
    return lines


def render(rows):
    body = []
    for row in rows:
        contact = row["contact"]
        page = row.get("page", {})
        summary = []
        if row.get("possible_spelling"):
            lead = row["possible_spelling"]
            summary.append("Possible spelling only — " + link(lead["url"], lead["name"]))
        if "selected" in row:
            report = row["selected"]
            page = {}
            summary.extend(profile_summary(report))
            identity = report.get("identity")
            if identity:
                summary.append("<strong>Identity • " + escape(identity["status"]) + "</strong>")
                for source in identity["sources"]:
                    summary.append(link(source["url"], source["basis"]))
            for lead in report.get("change_leads", []):
                summary.append(link(lead["url"], "Possible employer change • " + lead["match"]) +
                               "<br>" + escape(lead["excerpt"]))
            for lead in report.get("related", []):
                summary.append(link(lead["url"], "Third-party lead for review") + "<br>" + escape(lead["excerpt"]))
            for lead in report.get("snippet_leads", []):
                summary.append(link(lead["url"], escape(lead["kind"]) + " • unverified") +
                               "<br>" + escape(lead["excerpt"]))
            summary.extend(document_summary(report))
            if report.get("title_conflict"):
                summary.append("<strong>Conflicting job titles • check sources</strong>")
                review = report.get("title_review", {})
                for url, title in review.get("employer", {}).items():
                    summary.append(link(url, title))
                for item in review.get("alternatives", []):
                    summary.append(link(item["url"], item["excerpt"]))
            if report["conflict"]:
                summary.append("<strong>Profile conflict • check identity</strong>")
            for lead in education_holds(report):
                summary.append("<strong>Education held</strong> " + escape(REASONS[lead["reason"]])
                               + "<br>" + link(lead["url"], lead["excerpt"]))
            for field, fact in report.get("grounded", {}).items():
                if field == "education" and education_hold(fact["value"], fact["excerpt"]):
                    continue
                summary.append("<strong>" + escape(field.title()) + "</strong> " +
                               link(fact["url"], fact["value"]) + "<details><summary>Source text</summary>" +
                               escape(fact["excerpt"]) + "</details>")
            for check in report["checks"]:
                if check["status"] != "ok":
                    summary.append(link(check["url"], "Page unavailable • " + check["status"]))
            if not report.get("grounded"):
                summary.append("No accepted title or education")
        if page:
            summary.append(link(page["url"], "Employer page"))
            if page.get("named_heading"):
                summary.append("Name matched")
                if page.get("preview"):
                    summary.append(escape(page["preview"][0]))
            else:
                summary.append("No heading match" if page.get("http") == 200 else
                               "Unavailable " + str(page.get("http", "")))
            if row.get("profile_corroborated"):
                summary.append(link(page["profile_links"][0], "Matching LinkedIn link"))
        employers = {value.casefold() for e in row.get("evidence", [])
                     for value in e["candidate_fields"].get("employer", [])}
        if len(employers) > 1:
            summary.append("<strong>Different employer names across sources</strong>")
        candidates = []
        for e in row.get("evidence", []):
            url = e["url"]
            label = e.get("firm_support", "unchecked").replace("_", " ")
            fields = [f'<b>{escape(k.replace("_", " "))}</b> {escape(", ".join(v))}'
                      for k, v in e["candidate_fields"].items()
                      if k != "start_date" or all(re.search(r"\b(?:19|20)\d{2}\b", d) for d in v)]
            candidates.append("<p>" + "<br>".join([link(url, urlsplit(url).hostname or "Source"), escape(label), *fields]) + "</p>")
        body.append("<tr><td><strong>" + escape(contact["name"]) + "</strong><br>" +
                    escape(contact["firm"]) + "<br>" + escape(row["status"].replace("_", " ")) +
                    "</td><td>" + ("<br>".join(summary) or "No supported page") +
                    "</td><td><details><summary>" + str(len(candidates)) + " sources</summary>" +
                    "".join(candidates) + "</details></td></tr>")
    return """<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<title>Contact research</title><style>body{font:16px/1.5 system-ui;margin:4% auto;width:92%;max-width:1150px;color:#183333}
table{width:100%;border-collapse:collapse;table-layout:fixed}td,th{padding:14px;text-align:left;vertical-align:top;
border-bottom:1px solid #ccdada;overflow-wrap:anywhere}th{background:#143d3c;color:white}a,summary{color:#006e68;cursor:pointer}
tr:nth-child(even){background:#f4f8f7}b{text-transform:capitalize}</style>
<h1>Contact research</h1><p>Private review copy. Each source may refer to a different person.
Public profile snippets and document mentions require review. Check the identity and effective dates before applying any changes.</p>
<table><thead><tr><th>Contact and status</th><th>LinkedIn and supporting evidence</th><th>Unverified search results</th></tr></thead>
<tbody>""" + "".join(body) + "</tbody></table>"


if __name__ == "__main__":
    path = Path(sys.argv[1])
    html = render(json.loads(path.read_text()))
    with open(os.open(path.with_suffix(".html"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        out.write(html)
