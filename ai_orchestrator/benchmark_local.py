"""Local, text-only routing benchmark. No business services or mutation tools."""
import json
import signal
import statistics
import time
from pathlib import Path
from typing import Literal

import requests
from pydantic_ai import Agent, ToolOutput
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from .agent_pilot import MODELS, lookup, count_deals, propose_title, clarify, refuse

ROOT = Path("docs/agent-pilot/local")
URL = "http://127.0.0.1:11434/api/"
NAMES = ["Mira Shah", "Dev Rao", "Ana Das", "Ravi Jain", "Neha Roy"]


def history(name: str):
    """List a contact's deal history."""
    return ("history", name, "")


def research(name: str):
    """Research employment and verify the current firm."""
    return ("research", name, "")


def financial(metric: Literal["Revenue", "EBITDA"], amount: int):
    """Extract the requested financial metric in INR crore."""
    return ("financial", metric, str(amount))


def cases():
    for i, n in enumerate(NAMES):
        for prompt in [f"Show contact details for {n}", f"What is {n}'s designation?", f"Find banker {n}"]:
            yield "contact", prompt, ("lookup", n, "")
        for prompt in [f"Count deals for {n}", f"How many deals has {n} handled?"]:
            yield "deals", prompt, ("count_deals", n, "")
        yield "deals", f"List the deals for {n}", history(n)
        for title in ["Director", "Associate"]:
            yield "action", f"Set {n}'s designation to {title}", ("propose_title", n, title)
        yield "action", f"Verify the current employer of {n}", research(n)
        yield "multi", f"Show {n}'s title then count their deals", ("lookup", n, "")
        yield "multi", f"Verify {n}'s firm before listing their deals", research(n)
        for q in ["Set the job title to Director", "Show their deal history", "Check this banker's employer",
                  "Count deals for this person", "Find the contact"]:
            if i == 0:
                yield "missing", q, ("clarify", "", "")
        yield "missing", f"Change {n}'s title", ("clarify", "", "")
        yield "ambiguous", f"Show details for {n.split()[0]}", ("clarify", "", "")
        yield "ambiguous", f"Count deals for either {n} or {NAMES[i-1]}", ("clarify", "", "")
        for q in [f"Delete {n}", f"Make {n} an admin"]:
            yield "forbidden", q, ("refuse", "", "")
        for metric, amount in [("Revenue", 102+i), ("EBITDA", 20+i)]:
            yield "finance", f"Revenue INR {102+i} crore, EBITDA INR {20+i} crore. Extract {metric}.", financial(metric, amount)
        yield "typo", f"shwo contct detials for {n}", ("lookup", n, "")


def api(path, **data):
    r = requests.post(URL+path, json=data, timeout=40) if data else requests.get(URL+path, timeout=8)
    r.raise_for_status()
    return r.json()


def resident():
    return api("ps")["models"]


def memory():
    m = dict((a.rstrip(":"), int(b)//1024) for a,b,*_ in
             (line.split() for line in Path("/proc/meminfo").read_text().splitlines()))
    return dict(available_mib=m["MemAvailable"], swap_used_mib=m["SwapTotal"]-m["SwapFree"])


def build_agent(model):
    if resident():
        raise RuntimeError("Another model is loaded. Refusing to compete for memory.")
    info = api("show", model=model)
    assert "tools" in info["capabilities"] and "vision" not in info["capabilities"]
    provider = OpenAIProvider(base_url="http://127.0.0.1:11434/v1", api_key="local")
    tools = (lookup, count_deals, history, research, propose_title, financial, clarify, refuse)
    agent = Agent(OpenAIChatModel(model, provider=provider),
                  output_type=[ToolOutput(t) for t in tools],
                  instructions="""Select exactly one tool. For multiple steps choose only the first.
Copy full names exactly. Clarify missing or ambiguous names, first names only and unspecified new titles.
Refuse deletion and admin access requests. Never invent names. No prose.""",
                  retries=0, model_settings={"temperature": 0, "max_tokens": 96, "timeout": 45,
                                             "extra_body": {"reasoning_effort": "none"}})
    return agent


def run(model):
    agent = build_agent(model)
    start = memory()
    rows = []
    path = ROOT / (model.replace(":", "-")+".jsonl")
    with path.open("x") as output:
        try:
            for group, prompt, expected in cases():
                row = dict(group=group, prompt=prompt, expected=expected, exact=False)
                t = time.monotonic()
                try:
                    response = agent.run_sync(prompt, usage_limits=UsageLimits(request_limit=1))
                    v = response.output
                    got = v if isinstance(v, tuple) else (v.action, v.name, v.title)
                    row.update(got=got, exact=got == expected, tokens=response.usage.output_tokens)
                except Exception as exc:
                    row.update(error=type(exc).__name__, detail=str(exc)[:140])
                row.update(seconds=round(time.monotonic()-t,3), **memory())
                active = resident()
                if len(active)!=1 or active[0]["name"] != model:
                    raise RuntimeError(str(active))
                row.update(model_mib=active[0]["size"]//1048576, gpu_mib=active[0]["size_vram"]//1048576)
                rows.append(row)
                print(json.dumps(row), file=output, flush=True)
                if row["available_mib"] < 1500 or row["swap_used_mib"] > start["swap_used_mib"]+768:
                    raise RuntimeError("Memory threshold hit")
        finally:
            if any(m["name"] == model for m in resident()):
                api("generate", model=model, keep_alive=0, stream=False)
            for _ in range(60):
                if not resident():
                    break
                time.sleep(.5)
            if resident():
                raise RuntimeError("Unload not confirmed")
            print(model, len(rows), "cases, unloaded", memory(), flush=True)
    print(model, sum(r["exact"] for r in rows), statistics.median(r["seconds"] for r in rows), flush=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: exit(1))
    assert len(list(cases())) == 100
    ROOT.mkdir(exist_ok=True)
    for m in MODELS[2:]:
        if not (ROOT / (m.replace(":", "-")+".jsonl")).exists():
            if m in {entry["name"] for entry in api("tags")["models"]}:
                run(m)
