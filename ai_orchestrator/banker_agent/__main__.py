"""Banker research on a saved roster. No paid requests unless explicitly budgeted."""

import argparse
import fcntl
import json
import os
import re
from contextlib import closing

from contacts.services.directory_store import ROOT

from ..directory_page_cache import team_archive
from .agent import run
from .discovery import discover
from .model import local_model
from .report import export
from .research import Case, Ledger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--roster",
        choices=["five", "twenty", "campaign", "discovery-five"],
        default="campaign",
    )
    parser.add_argument("--backend", choices=["ollama", "studio"], default="ollama")
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--max-paid", type=int, default=0)
    parser.add_argument("--per-contact", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--discover", action="store_true")
    a = parser.parse_args()
    if (
        not 1 <= a.batch_size <= 50
        or a.max_paid < 0
        or a.per_contact < 0
        or (a.max_paid and not a.live)
    ):
        parser.error(
            "Batch size must be 1–50 and budgets nonnegative. Paid requests require --live."
        )
    os.umask(0o077)
    folder = {
        "five": "research-five-dec29",
        "twenty": "banker-pilot-20-v1",
        "campaign": "banker-campaign-v1",
        "discovery-five": "discovery-five",
    }[a.roster]
    raw = json.loads((ROOT / folder / "roster.json").read_text())
    roster = raw if isinstance(raw, list) else raw["ready"]
    if len({r["id"] for r in roster}) != len(roster) or any(
        not re.fullmatch(r"[a-zA-Z0-9-]+", r["id"]) for r in roster
    ):
        raise ValueError("Invalid roster IDs")
    if a.discover:
        a.roster += "-discovery"
    dest = (
        ROOT
        / "banker-agent"
        / f"{a.roster}-{'live' if a.live else 'offline'}-{a.backend}"
    )
    dest.mkdir(parents=True, exist_ok=True)
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        todo = []
        for c in roster:
            path = dest / (c["id"] + ".json")
            if path.exists() and json.loads(path.read_text())["contact"] != c:
                raise ValueError("Roster changed")
            if not a.resume or not path.exists():
                todo.append((c, path))
        if not a.report_only and todo:
            teams = team_archive(ROOT)
            ledger = Ledger(ROOT, live=a.live, cap=a.max_paid, per_person=a.per_contact)
            studio = a.backend == "studio"
            model = "qwen/qwen3.8-27b" if studio else "qwen3:4b"
            with closing(ledger.db), local_model(ledger, model, studio) as ask:
                for c, path in todo[: a.batch_size]:
                    report = (discover if a.discover else run)(
                        Case(c, ledger, teams, limit=5 if a.discover else 10), ask
                    )
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False))
                    tmp.replace(path)
                    print(
                        c["name"],
                        report["status"],
                        report["stop"],
                        report["model_calls"],
                        report["paid"],
                        flush=True,
                    )
        export(dest, roster, discovery=a.discover)


if __name__ == "__main__":
    main()
