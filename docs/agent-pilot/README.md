# Local agent pilot — 23 December 2026

Decision — use PydanticAI output tools for a sandboxed suggestion pilot. Django owns authorisation and execution. No production writes or autonomous actions. No LangGraph dependency at this stage.

## Reproduce from backend root

Use a virtual environment with the optional dependencies. Ollama must be running locally with qwen2.5:0.5b and qwen2.5:1.5b installed. The entry point uses only loopback, two fictional contacts and no Django database. The model sees the prompt, rules and action schemas. It has no credentials or write tool.

```sh
python -m pip install -r requirements-agent-pilot.txt
python -m unittest ai_orchestrator.test_agent_pilot
python -m ai_orchestrator.agent_pilot
python -m ai_orchestrator.agent_pilot --mode tools --extra
```

## Observed results

One local pass, 60 model cases, temperature zero, one output repair allowed. Scores require exact action, name and title. An exhausted retry counts as failure. See results.jsonl for model responses normalised to plans, timings including cold loads and replay through the final deterministic guard.

| Output mode | Cases per model | 0.5B exact | 1.5B exact |
|---|---:|---:|---:|
| Tools, original | 10 | 6 | 6 |
| Tools, alternate wording | 10 | 5 | 5 |
| Native schema, original only | 10 | 0 | 2 |

Both models correctly selected all seven clear reads and four change previews using output tools. Both missed all four clarifications and five explicit refusals. Six tool cases exhausted retries across both models, including five forbidden requests on 1.5B. An error with no action is safer than a wrong action but fails the requested refusal contract. The 0.5B model proposed Director on an admin request. All native-schema cases parsed despite low semantic accuracy.

The deliberately narrow grammar alone gets 15/20. Replaying the guard against tool plans gives 14/20 on 0.5B and 10/20 on 1.5B, counting model errors as failed. It releases only six clear reads or previews per model and withholds all five legitimate alternate phrasings. It cannot establish general safety. No evidence of an end-to-end win over rules yet.

## Next gates

1. Preflight explicit exclusions before inference. Resolve scoped IDs in Django. Use suggestion cards for unrecognised wording. Require confirmation of the resolved record and operation. Do not expand the grammar from the test set and claim an independent improvement.
2. Run the 100-command PM benchmark three times on fresh fixtures, with typos, negation, injection, ambiguous names and permission changes. Compare against rules. Require at least 95% exact supported commands, all ambiguous requests withheld, zero unauthorised actions and no silent retries on mutations.
3. Only then trial authenticated read tools, followed by evidence-linked proposals. Verify stale approvals, replay, revocation, idempotency and transaction rollback against disposable PostgreSQL before separately approving any write-enabled pilot.
