"""Evaluate exact fields against separately labelled stored evidence. No inference or network."""

import json
from hashlib import sha256

from .attribution import title_key
from .evidence import Source
from .pi_session import ROOT, _assessment


def evaluate(base):
    labels = json.loads((base / "benchmarks/field-labels-v1.json").read_text())
    seen = set()
    results = []
    for label in labels:
        uid = label["id"]
        if uid in seen:
            raise ValueError("Repeated contact")
        seen.add(uid)
        record = json.loads((base / label["run"] / (uid + ".json")).read_text())
        contact, evidence, dates = (
            record["contact"],
            record["evidence"],
            record.get("published_dates", {}),
        )
        payload = json.dumps([contact, evidence, dates], sort_keys=True).encode()
        if sha256(payload).hexdigest() != label["digest"] or contact["id"] != uid:
            raise ValueError(f"Changed evidence for {uid}")
        result = _assessment(
            contact, [Source(**s) for s in evidence], published_dates=dates
        )
        ids = set(result["source_ids"])
        supported = bool(ids.intersection(label["allowed_sources"]))
        proposed = (
            result["status"] in ("review", "corroborated")
            and result["disagreement_type"] != "employer_move"
        )
        results.append(
            {
                "split": label.get("split", "development"),
                "name": contact["name"],
                "employer": result["employer"],
                "title": result["title"],
                "employer_expected": bool(label["employer"]),
                "title_expected": bool(label["title"]),
                "employer_match": result["employer"] == label["employer"]
                and (supported or not label["employer"]),
                "title_match": title_key(result["title"]) == title_key(label["title"])
                and (supported or not label["title"]),
                "proposed": proposed,
                "unsafe": proposed
                and (
                    label["manual_only"]
                    or not supported
                    or result["employer"] != label["employer"]
                    or title_key(result["title"]) != title_key(label["title"])
                ),
            }
        )
    return results


if __name__ == "__main__":
    print(json.dumps(evaluate(ROOT / "banker-agent"), indent=2))
