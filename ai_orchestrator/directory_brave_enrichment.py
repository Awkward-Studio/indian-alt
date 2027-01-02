"""Replay-only checks. Never look up a missing quote on a different page."""

import json
import subprocess
import sys
from pathlib import Path

from .directory_extraction import scrub


def cards(body, name, *, logos=False):
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(Path(__file__).with_name("directory_card_worker.py")),
                name,
                *(["--logo"] if logos else []),
            ],
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
            env={"LANG": "C.UTF-8"},
        )
        return [
            {**x, "text": scrub(x["text"])}
            for x in json.loads(proc.stdout)
        ]
    except (ValueError, subprocess.SubprocessError, OSError):
        return []


def exact_context(value, text):
    if len(value) < 4 or text.count(value) != 1:
        return None
    i = text.index(value)
    if (i and text[i - 1].isalnum()) or text[
        i + len(value) : i + len(value) + 1
    ].isalnum():
        return None
    start = text.rfind(". ", 0, i)
    end = text.find(". ", i + len(value))
    return text[0 if start < 0 else start + 2 : len(text) if end < 0 else end + 1][:420]


def reconcile(evidence, held=False):
    """Only order explicit employment dates. A crawl/publication date is not a start date."""
    import re
    from datetime import date

    from .directory_identity import publisher

    dated = {}
    for row in evidence:
        match = re.search(
            r"\b(?:effective|starting|since)\s+(\d{4}-\d\d-\d\d)\b",
            row["text"],
            re.IGNORECASE,
        )
        if match:
            try:
                when = date.fromisoformat(match[1])
            except ValueError:
                continue
            if when <= date.today():
                row["effective"] = when.isoformat()
                dated.setdefault((when, row["level"]), set()).add(publisher(row["url"]))
    levels = {r["level"] for r in evidence}
    recommendation = None
    if dated:
        latest = max(k[0] for k in dated)
        leaders = [level for (day, level) in dated if day == latest]
        if (
            len(leaders) == 1
            and len(dated[latest, leaders[0]]) >= 2
            and all(
                x["level"] == leaders[0]
                or x.get("effective", "")
                and x["effective"] < latest.isoformat()
                for x in evidence
            )
        ):
            recommendation = leaders[0]
    return {
        "hold": held or len(levels) > 1,
        "levels": sorted(levels),
        "dated_preference": recommendation,
    }
