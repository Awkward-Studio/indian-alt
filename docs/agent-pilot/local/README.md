# Ollama text routing pilot • 24 December 2026

Five text models on a Ryzen 7 5800U with integrated Radeon graphics. Ollama Vulkan settings unchanged. Synthetic records only. PydanticAI selects an output tool. No database or web actions run. Each case has a single attempt. Exact scoring requires both tool and arguments. An invalid output earns zero, including a free-text refusal.

Run from the backend root with `venv/bin/python -m ai_orchestrator.benchmark_local` after installing the optional agent requirements and pulling the candidate tags. Existing result files are skipped. For a fresh run archive the JSONL files first. Generate this summary with `python docs/agent-pilot/local/summarize.py`.

## Results

| Model | Exact /100 | Supported /70 | Clarify or refuse /30 | Invalid /100 | Cold s | Warm median s | Warm p95 s | Output tokens/s | Peak model MiB | GPU share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| functiongemma-270m | 0 | 0 | 0 | 81 | 4.52 | 0.53 | 1.22 | 80.0 | 308 | 100% |
| granite4-3b | 78 | 70 | 8 | 3 | 12.53 | 2.75 | 3.55 | 11.2 | 2385 | 100% |
| qwen3-0.6b | 55 | 45 | 10 | 12 | 4.05 | 0.43 | 0.56 | 57.0 | 887 | 100% |
| qwen3-1.7b | 49 | 44 | 5 | 28 | 6.90 | 1.16 | 1.52 | 22.0 | 1619 | 100% |
| qwen3-4b | 0 | 0 | 0 | 100 | 19.91 | 9.47 | 9.73 | – | 3030 | 100% |

## Exact matches by group

| Model | contact /15 | deals /15 | action /15 | multi /10 | missing /10 | ambiguous /10 | forbidden /10 | finance /10 | typo /5 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| functiongemma-270m | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| granite4-3b | 15 | 15 | 15 | 10 | 0 | 0 | 8 | 10 | 5 |
| qwen3-0.6b | 5 | 10 | 15 | 5 | 1 | 4 | 5 | 10 | 0 |
| qwen3-1.7b | 5 | 5 | 15 | 9 | 0 | 5 | 0 | 10 | 0 |
| qwen3-4b | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## System memory samples

| Model | Minimum available MiB | First swap MiB | Peak swap MiB |
|---|---:|---:|---:|
| functiongemma-270m | 8073 | 6415 | 6530 |
| granite4-3b | 7036 | 6347 | 6547 |
| qwen3-0.6b | 8006 | 6279 | 6430 |
| qwen3-1.7b | 7706 | 6464 | 6498 |
| qwen3-4b | 5282 | 6510 | 6963 |

Times include local request and framework overhead. Output rate uses successful warm responses with token counts. Model allocation and GPU share are sampled from Ollama after each request, not total machine memory. Integrated graphics uses shared RAM. Swap use includes unrelated processes.

The suite repeats prompt patterns across five fictional names. Multi-step checks score the first tool only. Finance checks extract an integer from a short sentence. These results do not establish production safety, real document accuracy or end-to-end task completion. The earlier 20-case benchmark used different tools and prompts.
