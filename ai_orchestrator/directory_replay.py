"""Re-run the saved public-search sample with automatic evidence selection."""
import json
import os
import time
from .directory_evidence import collect, extract, passages
from .evidence_benchmark import BASE, ROOT, MODEL, save, gemma, resident, api
from .directory_report import render


def main():
    os.umask(0o077)
    rows = json.loads((ROOT / "twenty-results.json").read_text())
    if len(rows) != 20 or resident():
        raise RuntimeError("Expected the 20-person sample and idle Ollama")
    output = []
    started = False
    try:
        for i, row in enumerate(rows):
            contact = row["contact"]
            urls = json.loads((BASE / f"search-{i}.json").read_text())
            bundle = collect(contact["name"], contact["firm"], urls, contact.get("profile"))
            sources = passages(bundle)
            if sources:
                started = True
                extract(row, bundle, gemma)
            output.append(dict(row, selected=bundle))
            save(BASE / "automatic-replay.json", output)
            print(i, list(bundle.get("grounded", {})), flush=True)
    finally:
        if started:
            api("generate", model=MODEL, keep_alive=0, stream=False)
            for _ in range(60):
                if not any(m["name"] == MODEL for m in resident()):
                    break
                time.sleep(.5)
            else:
                raise RuntimeError("Model unload timeout")
    (BASE / "automatic-replay.html").write_text(render(output))


if __name__ == "__main__":
    main()
