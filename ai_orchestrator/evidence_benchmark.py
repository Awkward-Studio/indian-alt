"""Paired offline extraction experiment. The application owns all retrieval and validation."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from .directory_extraction import Output, gemma, packet, scrub
from .directory_sync import ROOT, MODEL, api, resident
from .banker_research import clean
from contacts.services.profile_discovery import candidates, search

BASE = ROOT / "paired"
LUNA = "gpt-6-luna"


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(path)


def capture(records):
    for i, row in enumerate(records):
        path = BASE / f"search-{i}.json"
        if path.exists():
            continue
        name, firm = row["contact"]["name"], row["contact"]["firm"]
        sources = {}
        for query in row["queries"]:
            added = 0
            for result in search(query):
                u = urlsplit(result.get("url", ""))
                if u.scheme != "https" or not u.hostname:
                    continue
                if "linkedin.com" in u.hostname and not candidates([result], name, firm):
                    continue
                text = scrub(clean(result.get("title")) + " | " + clean(result.get("description"))[:360])
                if not re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I):
                    continue
                url = u._replace(query="", fragment="").geturl()
                if url not in sources:
                    sources[url] = text
                    added += 1
                if added == 2:
                    break
            time.sleep(1.1)
        save(path, sources)
        print(i, len(sources), flush=True)


def luna(prompt):
    with tempfile.TemporaryDirectory() as directory:
        schema = Path(directory) / "output.json"
        schema.write_text(json.dumps(Output.model_json_schema()))
        args = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
                "--no-subagents", "-s", "read-only", "--web-search", "disabled",
                "-m", LUNA, "--json", "--output-schema", str(schema)]
        for feature in ("shell_tool", "unified_exec", "apps", "plugins", "browser_use"):
            args.extend(["--disable", feature])
        proc = subprocess.run(args + ["-"], input=prompt, cwd=directory, capture_output=True,
                              text=True, timeout=120)
        if proc.returncode:
            raise RuntimeError("CLI failed: " + proc.stderr[-240:])
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        items = [e["item"] for e in events if "item" in e]
        if any(i["type"] not in ("agent_message", "reasoning") for i in items):
            raise RuntimeError("Unexpected CLI action")
        messages = [i["text"] for i in items if i["type"] == "agent_message" and i.get("text")]
        return Output.model_validate_json(messages[-1])


def infer(rows, backend, filtered=False):
    predict = {"gemma": gemma, "luna": luna}[backend]
    primary = json.loads((BASE / "primary.json").read_text())
    if backend == "gemma" and resident():
        raise RuntimeError("Ollama must be idle")
    try:
        for i,row in enumerate(rows):
            path = BASE / f"search-{i}.json"
            for _ in range(150):
                if path.exists():
                    break
                time.sleep(2)
            raw = json.loads(path.read_text())
            arms = [("raw", raw), ("plus", {**raw, **primary[i]})]
            if filtered:
                arms = [("filtered", primary[i])] if primary[i] else []
            for arm, sources in arms:
                output = BASE / f"{backend}-{arm}-{i}.json"
                if output.exists():
                    continue
                prompt = packet(row, sources)
                if not sources:
                    answer = Output(title="", title_source=0, education="", education_source=0)
                elif arm == "plus" and not primary[i]:
                    answer = Output.model_validate_json((BASE / f"{backend}-raw-{i}.json").read_text())
                else:
                    answer = predict(prompt)
                save(output, answer.model_dump())
                print(backend, arm, i, flush=True)
    finally:
        if backend == "gemma":
            api("generate", model=MODEL, keep_alive=0, stream=False)


def main():
    os.umask(0o077)
    BASE.mkdir(exist_ok=True)
    rows = json.loads((ROOT / "twenty-results.json").read_text())
    assert len(rows) == 20 and all(len(r["queries"]) == 5 for r in rows)
    if sys.argv[1] == "capture":
        capture(rows)
    else:
        infer(rows, sys.argv[1], "--filtered" in sys.argv)


if __name__ == "__main__":
    main()
