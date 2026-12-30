"""Retain explicit professional listings even when a staff page is unavailable."""

import re
from urllib.parse import urlsplit

from .attribution import ROLE, title_key
from .evidence import Source, directed, norm, usable
from .lead_review import labels_for, prior_reference, spans


def publisher(url):
    host = urlsplit(url).hostname.split(".")
    return ".".join(
        host[-3:] if ".".join(host[-2:]) in ("co.in", "co.uk", "com.au") else host[-2:]
    )


def claims(c, sources):
    groups = {}
    name = re.escape(c["name"])
    for i, s in enumerate(sources, 1):
        if not usable(s.url) or not directed(s, c["name"]):
            continue
        text = s.text
        found = spans(c, text[:500])
        if not found:
            for m in re.finditer(
                r"(?<!\w)"
                + name
                + r"(?: serves as the | is (?:the |a )?| Email & Phone Number \| | – | - | Get Contact Email )(?P<title>"
                + ROLE.pattern
                + r")(?: at | @ |, | - )(?P<org>[^|…;.]{2,80})",
                text,
                flags=re.IGNORECASE,
            ):
                org = re.split(
                    r"(?i),| based in | where | view | leadership | contact information| email id |\s+[-–]\s+",
                    m["org"],
                )[0].strip()
                if norm(org) not in labels_for(c):
                    continue
                if re.search(
                    r"(?i)former|previous|until|retired|departed|ended|resigned", text
                ):
                    continue
                found.append({"title": m["title"], "employer": org, "quote": m[0]})
        for x in found:
            if (
                x["title"] not in x["quote"]
                or x["quote"] not in text
                or not re.search(
                    r"\b(?:director|associate|president|partner|founder|manager|analyst|officer|principal|head|md|vp|avp|svp|ceo)\b",
                    x["title"],
                    re.IGNORECASE,
                )
            ):
                continue
            key = (norm(x["employer"]), title_key(x["title"]))
            group = groups.setdefault(
                key, {"title": x["title"], "employer": x["employer"], "proof": {}}
            )
            group["proof"].setdefault(publisher(s.url), {"id": i, "quote": x["quote"]})
    return sorted(groups.values(), key=lambda x: -len(x["proof"]))


def apply(row):
    c = row["contact"]
    sources = [Source(**item) for item in row["evidence"]]
    candidates = claims(c, sources)
    row["role_candidates"] = candidates
    if row["status"] in ("review", "conflict"):
        return
    if not candidates:
        if row["status"] == "lead":
            row.update(
                title="",
                basis="No complete title could be tied to this person and firm within a single job entry. Check the original profile.",
            )
        return
    best = candidates[0]
    previous = prior_reference(c, sources, best) or any(
        directed(s, c["name"])
        and re.search(
            r"(?i)\b(?:prior to joining|previously|formerly|left|former employer)\b.{0,110}\b"
            + re.escape(best["employer"])
            + r"\b",
            s.text,
        )
        for s in sources
    )
    if previous:
        row.update(
            status="conflict",
            title="",
            basis="Evidence describes prior employment. Check the possible move.",
        )
        return
    if len({title_key(x["title"]) for x in candidates if len(x["proof"]) >= 2}) > 1:
        row.update(
            status="conflict",
            title="",
            basis="Publishers disagree on the complete title.",
        )
        return
    ids = [x["id"] for x in best["proof"].values()]
    status = "corroborated" if len(ids) >= 2 else "title_lead"
    row.update(
        status=status,
        title=best["title"],
        employer=best["employer"],
        sources=ids,
        basis=f"{len(ids)} publisher(s) explicitly link name, firm and title. Verify current employment and possible syndication.",
    )


def observation(row):
    from datetime import UTC, datetime

    if row["status"] != "corroborated" or row.get("automatic_update") is not False:
        return None
    checked = dict(row, status="lead")
    apply(checked)
    if any(checked[k] != row[k] for k in ("status", "sources", "employer", "title")):
        return None
    c = row["contact"]
    s = row["evidence"][row["sources"][0] - 1]
    return {
        "contact_id": c["id"],
        "name": c["name"],
        "firm": c["firm"],
        "field": "designation",
        "proposed": row["title"],
        "source": s["url"],
        "excerpt": s["text"],
        "observed_at": datetime.fromtimestamp(s["timestamp"], UTC).isoformat(),
    }
