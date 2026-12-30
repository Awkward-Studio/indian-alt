"""List the pilot's actual Pi Durable submissions without starting inference."""

import csv
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from contacts.services.directory_store import ROOT


def activity(dest):
    rows = []
    for db in sorted(
        (dest / "inference").glob("*.sqlite3"), key=lambda p: p.stat().st_mtime
    ):
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            if not conn.execute(
                "select 1 from sqlite_master where name='submissions'"
            ).fetchone():
                continue
            for sid, request, status in conn.execute(
                "select id,request_id,status from submissions"
            ):
                path = db.with_suffix(".json")
                data = json.loads(path.read_text()) if path.exists() else {}
                original = data.get("request", {})
                fields = original.get("prompt", "").splitlines()
                name = ""
                for line in fields:
                    if line.startswith("{"):
                        name = json.loads(line).get("name", "")
                        break
                saved = (
                    data.get("requestId") == request and data.get("submissionId") == sid
                )
                rows.append(
                    [
                        datetime.fromtimestamp(db.stat().st_mtime)
                        .astimezone()
                        .isoformat(timespec="seconds"),
                        name,
                        original.get("schema", {}).get("title", ""),
                        original.get("model", ""),
                        status,
                        "yes" if saved else "no",
                        request,
                        sid,
                        db.name,
                    ]
                )
    tmp = dest / "activity.tmp"
    with tmp.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "DB modified",
                "Banker",
                "Decision",
                "Model",
                "Pi status",
                "Validated receipt",
                "Request ID",
                "Submission ID within DB",
                "Database",
            ]
        )
        writer.writerows(rows)
    tmp.replace(dest / "activity.csv")
    return rows


if __name__ == "__main__":
    os.umask(0o077)
    for row in activity(ROOT / "banker-agent" / "autonomous-five"):
        print(*row[:6], row[6][:12])
