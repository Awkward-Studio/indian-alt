"""Run a local-only Pi session against saved evidence without campaign locks or live tools."""

import argparse
import json
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

from .evidence import Source
from .pi_session import ROOT, ToolBridge, build_report, run_pi_session
from .research import Case, Ledger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--studio", action="store_true", help="Use the already loaded LM Studio Qwen 9B"
    )
    parser.add_argument("--only", help="Replay just one pilot contact by exact name")
    args = parser.parse_args()
    studio = args.studio
    model = "qwen/qwen3.5-9b" if studio else "qwen3:4b"
    archive = ROOT / "banker-agent"
    dest = Path(
        mkdtemp(prefix="offline-studio-" if studio else "offline-4b-", dir=archive)
    )
    print(dest)
    with closing_ledger(dest) as db:
        for run, name in [
            ("10", "Mayank Sangani"),
            ("30-hosted-v2", "Karan Sharma"),
            ("10", "Gautam Shah"),
            ("30-hosted-v2", "Vibhor Jain"),
            ("30-hosted-v2", "Varun Gupta"),
            ("30-hosted", "Srikanth Kannan"),
        ]:
            if args.only and name != args.only:
                continue
            folder = archive / f"pi-session-{run}-qwen9b"
            record = next(
                json.loads(p.read_text())
                for p in folder.glob("????????-????-*.json")
                if json.loads(p.read_text())["contact"]["name"] == name
            )
            case = Case(record["contact"], db, {}, cold_start=True)
            case.sources = [Source(**x) for x in record["evidence"]]
            case.published_dates = record.get("published_dates", {})
            if name == "Vibhor Jain":
                # Replay actual cached HTML only, preserving original URLs and timestamps.
                from .pi_session import enrich_case_from_archive
                from .research import history

                _, pages = history(ROOT, case.c["id"])
                case.pages = {
                    url: pages[url] for url in sorted(pages) if pages[url][1] == "ok"
                }
                for url in case.pages:
                    case.offer(url, "Saved evidence")
                enrich_case_from_archive(case, ROOT)
            bridge = ToolBridge(case, max_paid_per_contact=0)
            start = monotonic()
            key = dest / case.c["id"]
            out = run_pi_session(
                key.with_suffix(".sqlite3"),
                bridge,
                backend="studio" if studio else "ollama",
                model=model,
                instance=model if studio else "",
                context_window=12288 if studio else 16384,
                max_turns=16,
                max_tokens=1024 if studio else 384,
            )
            report = build_report(bridge, out, 0, model_name=model)
            report["elapsed_seconds"] = round(monotonic() - start, 1)
            key.with_suffix(".json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2)
            )
            print(
                name,
                report["completion_origin"],
                report["status"],
                report["title"],
                out.get("toolCalls"),
                report["elapsed_seconds"],
                out.get("errorMessage"),
            )


@contextmanager
def closing_ledger(dest):
    db = Ledger(dest, live=False)
    with closing(db.db):
        yield db


if __name__ == "__main__":
    main()
