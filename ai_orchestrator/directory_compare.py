"""Compare Gemma and Luna on the same cached, scoped public passages."""
import argparse
import fcntl
import json
import os
from pathlib import Path

from .directory_evidence import grounded, passages
from .directory_extraction import packet, gemma, Output, MODEL
from .directory_sync import ROOT, resident, api
from .evidence_benchmark import luna, LUNA


def compare(rows, backend, path):
    predict = {"gemma": gemma, "luna": luna}[backend]
    model = MODEL if backend == "gemma" else LUNA
    prior = json.loads(path.read_text()) if path.exists() else []
    results = []
    for r in rows:
        b = r.get("selected")
        if not b or r["status"] == "profile_conflict" or b["conflict"] or not passages(b):
            continue
        prompt = packet(dict(name=r["name"], recorded_firm=r["firm"]), passages(b))
        cached = next((v for v in prior if v["prompt"] == prompt and v["model"] == model), None)
        answer = Output.model_validate(cached["answer"]) if cached else predict(prompt)
        fields = grounded(b, answer.model_dump())
        if b.get("change_leads"):
            fields.pop("title", None)
        results.append(dict(name=r["name"], model=model, prompt=prompt, answer=answer.model_dump(),
                            fields=fields))
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(results, indent=2))
        temp.replace(path)
        print(backend, len(results), list(fields), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("backend", choices=["gemma","luna"])
    args = parser.parse_args()
    os.umask(0o077)
    rows = json.loads(args.audit.read_text())
    with (ROOT/".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        local = args.backend == "gemma"
        if local and resident():
            raise RuntimeError("Ollama must be idle")
        try:
            compare(rows, args.backend, ROOT / f"{args.audit.stem}.{args.backend}.json")
        finally:
            if local and any(m["name"] == MODEL for m in resident()):
                api("generate", model=MODEL, keep_alive=0, stream=False)


if __name__ == "__main__":
    main()
