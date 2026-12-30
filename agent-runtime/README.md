# Banker recovery planner

This optional local CLI integration uses Pi Durable 1.11.0 with Node 22.19+ (tested on 26.15) and Ollama on loopback. The existing Python pilot owns all provider calls and validation. It starts with biography search, prioritizes evidence-based follow-ups, then consults Pi for remaining choices. The model sees option names and boolean evidence flags. It returns one action word or stop. No tools or hosted inference providers are registered.

From indian-alt, install and test with:

```sh
cd agent-runtime
npm ci --ignore-scripts
npm test
cd ..
venv/bin/python -m unittest discover -s ai_orchestrator -t . -p 'test_directory*.py'
```

The operator needs the existing private five-contact fixture, local qwen2.5:1.5b for planning and the directory extraction model. Only the live command requires Brave credentials and can spend API quota.

```sh
venv/bin/python -m ai_orchestrator.directory_brave --live --pi
venv/bin/python -m ai_orchestrator.directory_brave --replay --pi
venv/bin/python -m ai_orchestrator.directory_brave --verify-saved --pi
```

Keep private_directory_sync/brave-five-pi-v1 private. Each contact and decision state has an isolated SQLite session and deterministic submission ID. The CLI lock serializes writers. Python records the selected query before search, caps each banker at four searches and ten reads, and refuses to repeat uncertain sends. Inspect interrupted receipts before recovery. The SQLite model session cannot automatically resolve an interrupted Python receipt. Reusing the folder resumes saved work. Do not delete receipts to retry a live call.

A single permitted choice skips inference. Missing Node, timeout or invalid response selects the first remaining Python option and records fallback. Search trace shows Pi and fallback decisions. LinkedIn candidates are public search excerpts and can be stale or refer to namesakes. Check current roles against independent sources. No profile sign-in, contact updates, automated staging, distributed leases or scheduled execution are provided.

## Pi-led experiment

Use --pi-led instead of --pi to offer every decision to Pi, including the first search and any employer or appointment follow-up. Python supplies approved search templates. The separate brave-five-pi-led-v1 folder keeps experiment receipts apart from the recovery-only pilot. Check the Search trace sheet for fallback. A Brave 402 stops dispatch and saves a partial report with a nonzero exit. Replay preserves the refusal. Do not discard the receipts to bypass a declined request.

## Adaptive page reading

Use --read-first qwen3:4b or --read-first qwen2.5:1.5b with the existing pilot CLI. Each model gets its own receipt directory. The first live run spends Brave quota. The reader inspects cached pages and attempts at most one extra ranked HTML page per intermediate turn under the shared read cap. It forwards boolean evidence hints. Python limits the next action menu and stops if no useful action remains. Native loopback Ollama uses structured output with thinking disabled.

For an offline comparison using saved Brave five-person evidence and local Ollama only, run from indian-alt:

```sh
venv/bin/python -m ai_orchestrator.directory_pi_eval --unfiltered
venv/bin/python -m ai_orchestrator.directory_pi_eval
```

Each emits 20 anonymous JSON lines. The probe compares preferred next actions, not downstream field accuracy. See docs/agent-pilot/pi-read-first.md.

## Browser fallback for the economy pilot

From indian-alt, install the optional Playwright dependency and sandboxed Chromium shell locally.

```sh
venv/bin/python -m pip install playwright==1.66.1
PLAYWRIGHT_BROWSERS_PATH="$PWD/venv/pw-browsers" venv/bin/python -m playwright install chromium --only-shell
venv/bin/python -m unittest ai_orchestrator.test_directory_browser
```

Use --browser with --economy and one contact index. A live invocation permits one new Brave search by default. A separate browser receipt directory keeps old runs intact. Replaying a completed browser run reuses the saved evidence.

```sh
venv/bin/python -m ai_orchestrator.directory_brave --economy 1 --browser --replay
```

Static HTTPS reads come first. Only sparse public HTML shells qualify, with two browser attempts per contact. Each attempt can fetch up to five dependencies in addition to the ordinary read budget. The browser runs offline. Python checks addresses and TLS, downloads same-host JavaScript and styles and supplies only these files plus explicitly approved public data to Chromium. Samvedanam uses one approved JSON endpoint. Additional cross-origin dependencies require independent review. Access challenges, private pages and LinkedIn sign-in flows are excluded. Dynamic imports, assets with query parameters and unsupported APIs may leave the page unreadable.

The Page reads sheet lists browser status separately from HTTP status. A rendered page still goes through the existing identity, conflict and evidence checks. Raw and rendered HTML are stored separately under private_directory_sync. Neither rendering nor a candidate profile triggers a CRM write.
