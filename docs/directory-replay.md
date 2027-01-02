# Directory search and offline checks

From the Django backend, rerun an existing private checkpoint without Railway, web requests or search credits.

```sh
venv/bin/python -m ai_orchestrator.directory_audit private_directory_sync/fresh50.json
venv/bin/python -m ai_orchestrator.directory_audit private_directory_sync/fresh50.json --gemma
```

The second command uses the local Ollama service. It requires the model to be installed. Both commands write a private diagnostic JSON file. Neither imports proposals. Older checkpoints have only filtered URLs and prior page checks. New checkpoints include discovered URLs and per-query counts. A missing snapshot means the page was unavailable locally, not that it contained no evidence.

## New operator samples

The directory sync reads the hosted CRM even in offline search mode. The separate audit above only reads local files. Example of a small opt-in live search run with a hard cap on search requests:

```sh
venv/bin/python -m ai_orchestrator.directory_sync --sample 10 --limit 2 --max-searches 6 --deep --provider local --run pilot
```

The CLI defaults to offline. Local and hosted select SearXNG by endpoint host. Auto tries local first, using hosted on a connection failure only. The client explicitly selects enabled DuckDuckGo, Bing or Mwmbl engines and has no Brave fallback. It never retries a CAPTCHA via another instance. Keep upstream engine configurations keyless. This setting applies to directory work only.

A shared SQLite file in private_directory_sync stores compressed JSON responses, HTML, errors and pacing timestamps. Treat this machine-local file as sensitive. Live searches reuse successful results for seven days and empty results for one hour. Successful HTML has a seven-day freshness window. Offline runs can replay older snapshots. Old snapshots remain until removed by the operator. The freshness window is not a deletion policy.

Requests are spaced at least six seconds apart for search and three seconds per site for page reads. Search throttling pauses the client and respects longer Retry-After values on search responses. Site 403/429 responses suspend the host for an hour. Do not retry around a block. Inspect the checkpoint stop_reason and repeat the same run after the cooldown. Search results already saved can be reused.

Measure discovery with a fresh sample. Separately test parsing and model output with supplied pages. Report missing snapshots, identity conflicts and model abstentions separately. Never treat a supplied page as a successful search.

## Employer reuse and adaptive planning

The employer index updates from cached HTML when a contact is processed. It groups legal-name variants, checks page branding for shortened names, and ranks exact biographies and team pages first. Indexed pages remain subject to the existing freshness rules. The app matches each contact separately. A later failed page snapshot removes its route from the index.

Deep sync records the reason for each query under query_decisions. The planner can start from an indexed page. It checks for employment changes, asks about missing fields and stops early on complete evidence or an identity conflict. A site or profile match does not itself approve a field. Alumni wording alone cannot supply a qualification.

After creating an offline audit, run the model comparison separately if authorized. The Luna command sends the public name, employer and selected passages to Codex for inference. The commands do not use a search provider. Each backend reuses saved predictions for identical prompts and model names, and reruns local validation.

```sh
venv/bin/python -m ai_orchestrator.directory_compare private_directory_sync/fresh50.audit.json gemma
venv/bin/python -m ai_orchestrator.directory_compare private_directory_sync/fresh50.audit.json luna
```

For an unbiased discovery evaluation use a fresh sample and separate cache. The reference URLs from a diagnostic are available through the index in later runs. Count those as reuse.

## Discovery and field verification

The directory pipeline separates discovery from field verification. The CLI owns storage, queries, page reads and model calls. The model receives numbered text passages and returns field values and source numbers.

1. Validate contact names and canonicalize the employer. Check known domains and previously cached employer routes.
2. Plan the next missing-field or employment-history query. Use the local snapshot first. Only an explicitly live run can ask keyless SearXNG.
3. Keep the full result set before filtering. Use exact names and employer signals to prioritize URLs and surface unverified leads. Portfolio links and hiring posts do not qualify as snippet leads.
4. Build HTTPS candidates from employer links, including legacy HTTP links. Check host, public IP and TLS identity before fetching. Never request plaintext HTTP. Confirm short names such as three-letter brands against page text. Short brand matches remain candidate identities.
5. Scope the HTML to the individual, including common honorifics. Keep third-party snippets outside the extraction passages. Check for profile conflicts and possible employment changes.
6. Local Gemma selects exact spans. Validate the source number and the text before producing a review proposal. Human approval remains separate from research.

For an isolated test, use a copy of the snapshot database. An offline audit reads all available saved responses for the checkpoint queries. Each result reports raw_hits and missing_queries. When no raw response survives, the audit can still use previously recorded evidence and check URLs. The database index may be refreshed locally.

```sh
venv/bin/python -m ai_orchestrator.directory_audit private_directory_sync/phase2/results.json --cache-dir private_directory_sync/phase2-improved --gemma
```

The Phase 2 development replay supplements the original database with four public HTTPS page reads. It cannot measure fresh sample accuracy. For future experiments separate discovery, HTTP availability, identity checks, extraction and validation. Report unresolved cases alongside successful matches.

## Identity and evidence review

The deep sync and offline audit both run directory_identity.resolve before extraction. The private HTML report lists the decision and its sources. An employer page can support a reviewable field without proving that the CRM record is the same person.

* Profile linked means an employer-linked or recorded profile matched a profile reference. The verified flag additionally requires scoped employer evidence and an employer profile link.
* Affiliation corroborated means an employer page and another publisher support a name and firm association. It does not verify a unique identity.
* Employer supported means a matching scoped employer page supplied evidence. Check the identity manually.
* Multi-source lead means at least two publisher groups support an association without a confirmed employer page. Snippets cannot supply field values.
* Ambiguous identity and profile conflict block field extraction. A disputed title alone does not invalidate a separately supported degree.

Publisher grouping collapses common subdomains. Syndication between unrelated domains is only detected for exact normalized copies. Publishers are not guaranteed to be independent. The matching rules favor precision and can miss name variants and non-English relationships.

Keep the original search checkpoint. The following runs a cached audit with local inference after the Phase 2 evidence store has been prepared.

```sh
venv/bin/python -m ai_orchestrator.directory_audit private_directory_sync/phase2-improved/p0-input.json --cache-dir private_directory_sync/phase2-improved --gemma
venv/bin/python -m unittest ai_orchestrator.test_directory_identity
```

## Banker identity and current roles

The Brave planner starts with the full name and recorded bank. It retains distinguishing bank words and expands a short legal name such as Atlas Pvt. Ltd. to Atlas Private Limited. A potential move can add a new employer to a follow-up while retaining the original bank. The planner can scope a query to a verified employer-linked LinkedIn profile. It carries the same profile into subsequent identity checks. A conflicting owner stops the run.

Team pages can rank even when the search excerpt omits the name. A matching site name only authorizes a public page read. The reader looks for the banker’s own heading, role and explicit employment history in one bounded card. It records qualifications and past employers for review when available. A move or title dispute stops additional paid queries when the card already supplies evidence for manual review. Page capture dates never establish promotion dates.

Replay the original 15 contacts with saved priority searches from the backend root.

```sh
venv/bin/python -m ai_orchestrator.directory_resolution_replay --priority
```

This command blocks network access and workers. It ranks saved follow-up results and uses available page snapshots from the top four candidates per follow-up. The historical query trace describes the original searches. The replay tests ranking and evidence handling. Measuring the yield of newly phrased queries requires a new search sample.

The workbook, verification JSON and manual review import are under `private_directory_sync/priority-replay-15/`. The command does not import cases or write to contacts.

## Directory campaign

Run from the backend checkout. Preparation uses the existing read-only Railway snapshot and stores a private banker roster and a preview workbook. It does not search public sites. Preparation may be repeated until the first live batch creates the campaign database.

```sh
venv/bin/python -m ai_orchestrator.directory_campaign --prepare
```

Review `private_directory_sync/banker-campaign-v1/directory-preview.xlsx`. The two tabs separate eligible searches from identity, name and employer holds. Repeated names across different firms remain distinct contacts. Review these for possible moves. The preview shows the first query only.

A live invocation processes one batch and can spend Brave credit. For example, the following first batch allows up to ten contacts and twelve cumulative paid requests, with a second query available when the first leaves a gap. The default per-contact limit is one paid search. Limit and budget apply to requests, not dollars.

```sh
venv/bin/python -m ai_orchestrator.directory_campaign --live --batch-size 10 --max-paid 12 --per-contact 2
```

The cumulative cap includes earlier batches, failed sends and uncertain sends. A later cap of 22 after 12 paid requests releases at most 10 additional requests. Reusing a cached result does not consume paid allowance. The operator lock prevents concurrent writers. Each run resumes at unfinished contacts. Completed exports remain under `review-*`. Completed records do not reopen when the cap increases. Check coverage and disputes in each workbook before increasing the cumulative budget. No campaign command imports proposals or edits contacts.

Interrupted exports retry from pending records. A provider failure or an interrupted request stops the run. A subsequent invocation lists the affected contacts in `interrupted.json`. After inspecting them and resolving the provider issue, pass `--skip-failed` to leave those contacts on hold and continue. Never erase an uncertain receipt to force a resend.

For potential moves, the reader uses returned employer URLs and known public entry points. It follows at most three pages on the same host per navigation attempt, within the existing ten-read contact allowance. A new employer inferred from paired snippets must have both an employer-linked matching profile and a scoped prior-employer statement. Unsupported sites and blocked pages can remain unresolved. An empty initial search may relax employer quoting while retaining the full name and a firm anchor, within the two-turn limit.

## Offline comparison for 20 bankers

Run `venv/bin/python -m ai_orchestrator.directory_benchmark` from the backend with the private research archives available and local Ollama on 127.0.0.1 port 11434. The command pools historical search results per banker, restricts page reads to saved snapshots and blocks external connections. It tests page selection, extraction and review decisions. It cannot measure live query quality, current employment accuracy or paid search savings.

The run resumes stored steps in `private_directory_sync/benchmark-20-checked`. Use a fresh output directory for independent measurements. With the original `benchmark-20` baseline present, the command also writes `comparison.xlsx` after checking contact and query records. Page attempts include missing snapshots. Extraction steps count stored tasks and exclude retries within a task. Review files remain local.

### Query-by-query replay

Run `venv/bin/python -m ai_orchestrator.directory_benchmark --exact` with the local Pi worker, Qwen3 4B and Gemma available. The replay starts with the name and employer. It selects the newest archived receipt for that contact and query after normalizing case and whitespace. The reader assesses the evidence before the next decision. Pi chooses among permitted follow-ups when multiple actions remain. Python constructs the actual query and enforces a maximum of two turns. An absent receipt stops the replay with a blank result count. A recorded empty result can trigger an employer spelling adjustment.

Inspect the Search trace and Review tabs in `private_directory_sync/benchmark-20-queries/verification.xlsx`. A missing receipt indicates an untested query. A saved snippet cannot establish current employment. The replay may use public pages cached across contacts, so it measures query selection with local page evidence. It does not reproduce the state of the web at the time of a search.

### Pilot regression test

Run `venv/bin/python -m ai_orchestrator.directory_benchmark --pilot` from the backend. This uses all 20 contacts from the completed pilot, including its replacement. It requires the original pilot and earlier private search archives, the local models and the Pi worker. The command uses saved queries and pages, with local inference only. It writes `private_directory_sync/benchmark-pilot-final/pilot-comparison.xlsx`. The output directory retains durable choices. Use a fresh benchmark directory for an independent planner run after strategy changes.

The planner uses the complete name and employer for the first search. It then chooses among eligible changes in source or employer wording. Legal suffixes, firm abbreviations and related business lines guide discovery only. Pi sees action labels and evidence flags. Python constructs the query and limits the number of searches. The live reader can reuse matching search results for seven days and empty results for one day. A follow-up with only previously seen excerpts is skipped. A new excerpt on an existing URL can still contain a promotion or job change.

Compare the **Decisions**, **Original profile evidence** and **Profile leads** tabs. The first evidence set reprocesses the exact original pilot results with the new profile reader. The second uses only results obtained by the updated search path. Do not combine the counts. Profile leads cannot prove a current role. Two dated sources can suggest a promotion for review when employer evidence agrees and the identity is clear. A missing query receipt is an untested choice. Replaying cached follow-ups preferentially selects new evidence, so this measurement cannot predict the success rate of new paid queries.

Run `venv/bin/python -m unittest discover -s ai_orchestrator -t . -p 'test_directory*.py'` for the offline regression suite.
