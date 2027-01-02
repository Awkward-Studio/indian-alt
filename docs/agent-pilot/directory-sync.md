# Directory research pilot

From the backend root, use the local environment with requirements-agent-pilot.txt, the saved Brave key, idle Ollama with gemma4:e2b installed and Railway CLI linked to the intended production project. Check the project with `railway status`.

Preview ten bankers without sending web queries.

```sh
venv/bin/python -m ai_orchestrator.directory_sync --sample 10
```

Run an explicitly limited pilot. The SSH query selects by descending contact ID within five firms and interleaves firms. This is a convenience sample. Results do not measure directory-wide accuracy.

```sh
venv/bin/python -m ai_orchestrator.directory_sync --sample 10 --run verification --limit 10 --max-searches 30
venv/bin/python -m ai_orchestrator.directory_report private_directory_sync/sample-10-verification.json
```

The run name identifies a local JSON checkpoint. Repeating it refreshes the sample from Railway, removes rows outside the new snapshot, skips unchanged completed records, and retries pending records. Use --retry-errors for failed records. Use a new run name for a fresh evaluation. Limits apply per invocation. Interrupted contacts may have consumed up to three requests. Deduct those requests before resuming on a fixed budget. Direct HTTPS page reads are separate from Brave searches.

The SSH session reads contact IDs, names, types, firms and existing LinkedIn links. Brave receives public names and firm search terms. Gemma runs locally. Raw search candidates and page excerpts remain private in the ignored local output directory. Keep files access-controlled and remove them after review. Confirm provider retention terms before expansion.

## Before expanding

Review mismatches and unsupported names by hand. Test more diverse firms, namesakes and non-bankers in separate samples. Measure whether titles are current and belong to the right person. Confirm the search budget before using the separate --directory scope. The command has no CRM write path or scheduler.

## Paired model evaluation

The local experiment in ai_orchestrator/evidence_benchmark.py reads the private twenty-results.json from the 20-person deep run. The capture stage replays the recorded Brave queries. It stores up to two new exact-name hits per query in private_directory_sync/paired. The optional curated comparison requires primary.json, a list of URL-to-passage dictionaries aligned to the same records. It is manually assembled for this study and must be reviewed before use. Never submit raw directory exports, credentials, or private notes to the model.

The gemma and luna stages read the same packets. Pass --filtered to restrict either stage to curated material. The Luna adapter uses codex exec in a temporary directory with structured output and rejects unexpected tool events. Only public name and firm context, source hostnames, and sanitized excerpts are included in the model prompt. This uses remote inference. A new capture consumes up to 100 searches. Output filenames are indexed by row, so keep each frozen sample together. Archive the entire paired folder before changing the records, prompt or evidence. The old evidence is not versioned automatically.

The private analysis script paired_report.py uses the prior audit and the application scoring module. Its 18 reference targets are specific to this sample. Rebuild the reference independently on a fresh cohort before drawing production conclusions.

## Automatic source selection

The operator command's --deep mode keeps discovery results separate from fields supported by a direct page. It requests up to five Brave queries per person. The fourth query looks for a former employer mention, and the fifth looks for education. Use a new run name when changing modes. A changed pipeline marker invalidates older checkpoints.

The application derives public URLs from reviewed firm templates, isolates an exact-name biography or a single card on a team page and checks outbound profile links against the recorded profile. An exact-name IBS alumni page may supply education when the recorded firm appears too. Other domains remain search leads. Results under selected.grounded contain the field value, source URL and source passage. All are review candidates. A possible prior-employer reference can withhold the title even when only a first name matches. Inspect the match label before interpreting a move. Failed page reads are logged in selected.checks. A missing field may mean a blocked page, no eligible evidence, an abstention or a rejected citation.

For the saved benchmark, run venv/bin/python -m ai_orchestrator.directory_replay from the backend root. This uses the original per-record search URLs and retrieves live public pages with local Gemma. It requires the same twenty-results.json and matching paired/search-N.json files used in the previous evaluation. It does not use the manually prepared primary.json file. The replay excludes the separate live job-change query. Outputs are private_directory_sync/paired/automatic-replay.json and .html. No scheduling, automatic CRM updates or external model calls are enabled.

## Regression tests for the review queue

Run the following from the backend root with a local PostgreSQL test configuration. Django creates a separate test database. The browser test needs the sibling frontend checkout with dependencies installed, Node, esbuild, playwright-core and a compatible Chromium headless shell. Set NODE_PATH and PLAYWRIGHT_BROWSERS_PATH if the tools are installed separately. Use a fresh test signing key.

```sh
SECRET_KEY="$(venv/bin/python -c 'import secrets; print(secrets.token_hex(48))')" \
DIRECTORY_BROWSER_TEST=1 DIRECTORY_SAMPLE_TEST=private_directory_sync \
venv/bin/python manage.py test contacts ai_orchestrator.test_directory_sync \
  ai_orchestrator.test_banker_research ai_orchestrator.test_banker_pages \
  ai_orchestrator.test_directory_evidence ai_orchestrator.test_paired_scoring
```

Omit DIRECTORY_SAMPLE_TEST if the private 20-record pilot files are unavailable. Omit DIRECTORY_BROWSER_TEST to skip the browser suite. The browser mounts the actual review component on a test page and uses JWT authentication against the live Django test API. The page shell is synthetic. No API response is mocked. This does not exercise Next.js login or a hosted deployment.

The sample replay revalidates the recorded extraction against the saved passages and compares its export with the original 17-item review file. Decisions run against temporary contacts. No new Brave or Ollama requests are made by the test suite.

Migration 0009 adds an internal UNCHANGED state. Repeated observations advance the observation time. Matching current values close stale suggestions and record a timestamp without showing a reviewer decision. This prevents older imports from reopening or replacing newer research.
