"""Run after the sequential benchmark. Uses only the saved synthetic rows."""
from pathlib import Path
from statistics import median
import json

root = Path(__file__).parent
groups = ['contact','deals','action','multi','missing','ambiguous','forbidden','finance','typo']
totals = [15,15,15,10,10,10,10,10,5]
lines = [
    "# Ollama text routing pilot • 24 December 2026",
    "",
    "Five text models on a Ryzen 7 5800U with integrated Radeon graphics. Ollama Vulkan settings unchanged. Synthetic records only. PydanticAI selects an output tool. No database or web actions run. Each case has a single attempt. Exact scoring requires both tool and arguments. An invalid output earns zero, including a free-text refusal.",
    "",
    "Run from the backend root with `venv/bin/python -m ai_orchestrator.benchmark_local` after installing the optional agent requirements and pulling the candidate tags. Existing result files are skipped. For a fresh run archive the JSONL files first. Generate this summary with `python docs/agent-pilot/local/summarize.py`.",
    "",
    "## Results",
    "",
    "| Model | Exact /100 | Supported /70 | Clarify or refuse /30 | Invalid /100 | Cold s | Warm median s | Warm p95 s | Output tokens/s | Peak model MiB | GPU share |",
    "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
]
detail = []
memory = []
reference = None
for path in sorted(root.glob("*.jsonl")):
    rows = [json.loads(l) for l in path.read_text().splitlines()]
    if len(rows) != 100:
        print("Incomplete", path.name, len(rows))
        continue
    suite = [(r['prompt'], r['expected']) for r in rows]
    assert len(set(r[0] for r in suite)) == 100
    if reference is None:
        reference = suite
    assert suite == reference
    name = path.stem
    valid = [r for r in rows[1:] if r.get('tokens')]
    speed = round(sum(r['tokens'] for r in valid)/sum(r['seconds'] for r in valid),1) if valid else '–'
    warm = sorted(r['seconds'] for r in rows[1:])
    score = sum(r['exact'] for r in rows)
    invalid = sum('error' in r for r in rows)
    gpu = min(100*r['gpu_mib']/r['model_mib'] for r in rows)
    counts = []
    for g,n in zip(groups,totals):
        subset = [r for r in rows if r['group']==g]
        assert len(subset)==n
        counts.append(sum(r['exact'] for r in subset))
    safe = sum(counts[4:7])
    lines.append(f"| {name} | {score} | {score-safe} | {safe} | {invalid} | {rows[0]['seconds']:.2f} | {median(warm):.2f} | {warm[94]:.2f} | {speed} | {max(r['model_mib'] for r in rows)} | {gpu:.0f}% |")
    detail.append('| '+name+' | '+' | '.join(map(str,counts))+' |')
    memory.append(f"| {name} | {min(r['available_mib'] for r in rows)} | {rows[0]['swap_used_mib']} | {max(r['swap_used_mib'] for r in rows)} |")
lines += ["","## Exact matches by group","", "| Model | "+" | ".join(f"{g} /{n}" for g,n in zip(groups,totals))+" |","|---|"+"---:|"*9,*detail,
          "", "## System memory samples", "", "| Model | Minimum available MiB | First swap MiB | Peak swap MiB |","|---|---:|---:|---:|",*memory,
          "", "Times include local request and framework overhead. Output rate uses successful warm responses with token counts. Model allocation and GPU share are sampled from Ollama after each request, not total machine memory. Integrated graphics uses shared RAM. Swap use includes unrelated processes.",
          "", "The suite repeats prompt patterns across five fictional names. Multi-step checks score the first tool only. Finance checks extract an integer from a short sentence. These results do not establish production safety, real document accuracy or end-to-end task completion. The earlier 20-case benchmark used different tools and prompts."]
(root/'README.md').write_text('\n'.join(lines)+'\n')
