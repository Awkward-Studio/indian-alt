"""Optional local planner. Only Python owns query text, budgets and I/O."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

WORKER = Path(__file__).resolve().parents[1] / "agent-runtime" / "worker.mjs"


def choose(store, options, facts, domain):
    request = {
        "options": list(options),
        "profileFound": bool(facts["candidate"]),
        "conflict": bool(facts["conflict"]),
        "employerDomainKnown": bool(domain),
        "titleFound": "title" in facts["fields"],
        "firmUncertain": "employer" in facts.get("missing", []),
    }
    if "strategy" in facts:
        request["strategy"] = facts["strategy"]
    if "remaining" in facts:
        request.update(remaining=facts["remaining"], ambiguous=facts["ambiguous"])
    if "pageSignals" in facts:
        request.update(pageSignals=facts["pageSignals"], model=store.planner_model)
    key = hashlib.sha256(json.dumps([store.person, request]).encode()).hexdigest()
    session = store.path.parent / f"pi-{key}.sqlite3"
    fallback = next(iter(options))
    if len(options) == 1:
        return fallback, "single"
    try:
        result = subprocess.run(
            ["node", str(WORKER), str(session)], input=json.dumps(request),
            text=True, capture_output=True, check=True, timeout=35,
            env={"PATH": os.environ["PATH"]},
        )
        action = json.loads(result.stdout)["action"]
        if (action == "stop" and "biography" not in options) or action in options:
            return action, "pi"
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        pass
    return fallback, "fallback"
