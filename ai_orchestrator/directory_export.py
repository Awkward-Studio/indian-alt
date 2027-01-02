"""Export a minimal review file. Do not send raw search hits or model guesses."""
import json
from contacts.services.education_evidence import education_hold
import os
import sys
from pathlib import Path


def proposals(records):
    for record in records:
        selected = record.get("selected", {})
        if record.get("search_incomplete") or selected.get("conflict") or record["status"] in ("profile_conflict", "error", "pending"):
            continue
        c = record["contact"]
        base = dict(contact_id=c["id"], name=c["name"], firm=c["firm"],
                    observed_at=selected.get("observed_at") or record["checked_at"])
        leads = selected.get("change_leads", [])
        if leads:
            lead = leads[0]
            yield dict(base, field="bank", proposed="", source=lead["url"],
                       excerpt=f'{lead["match"]} • {lead["excerpt"]}')
        for key, field in (("title","designation"), ("education","education")):
            item = selected.get("grounded", {}).get(key)
            if item and key == "education" and education_hold(item["value"], item["excerpt"]):
                continue
            if item and not (key == "title" and (leads or selected.get("title_conflict"))):
                yield dict(base, field=field, proposed=item["value"], source=item["url"], excerpt=item["excerpt"])


def export(records, path):
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w") as f:
        json.dump(list(proposals(records)), f, indent=2, ensure_ascii=False)
    tmp.replace(path)


if __name__ == "__main__":
    source = Path(sys.argv[1])
    export(json.loads(source.read_text()), source.with_suffix(".review.json"))
