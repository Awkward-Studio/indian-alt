# Banker research agent

Use `ai_orchestrator.banker_agent` from the backend root. The old `ai_orchestrator.directory_loop_runner` name forwards to the same command. The agent uses public professional evidence and never writes to the CRM.

## Run a batch

The default backend is Ollama on this machine with `qwen3:4b` installed. The model server must be idle. The runner unloads the model when the batch ends. Use `--backend studio` only when the laptop server is available and intended for the evidence.

Start with the five or twenty archived contacts. These commands do not open public sites or spend search credits.

```sh
venv/bin/python -m ai_orchestrator.banker_agent --roster five
venv/bin/python -m ai_orchestrator.banker_agent --roster twenty --batch-size 20
```

Use the prepared directory roster for normal work. The following command permits public page reads and zero paid searches.

```sh
venv/bin/python -m ai_orchestrator.banker_agent --roster campaign --live --batch-size 5 --resume
```

To allow paid discovery, add an explicit cumulative allowance. This example allows three total paid or reserved requests in the shared ledger and at most one per contact.

```sh
venv/bin/python -m ai_orchestrator.banker_agent --roster campaign --live --batch-size 5 --max-paid 3 --per-contact 1 --resume
```

Live queries can contain the contact name, employer, and other professional research terms. The planner drafts a query. A separate model call checks whether the query adds value. The provider requires a configured Brave key and reserves each request in SQLite before sending it. A timeout or provider error stops the batch and retains the reservation. Inspect incomplete receipts before continuing. Never delete the ledger to reset the cap.

The agent retains the original loop's ledger at `private_directory_sync/banker-loop-v1/research.sqlite3`. Its cap applies across rosters, backend choices and restarts. Older separate pilot databases supply evidence and query history. Their spending is outside this ledger. The lock prevents concurrent campaign runs. The runner allows at most ten new public page attempts per contact per pass. Local model calls have no shared turn budget.

## Review findings

Outputs live under `private_directory_sync/banker-agent/<roster>-<mode>-<backend>/`. These files contain personal professional data and stay outside Git.

- `review.xlsx` shows decisions, numbered evidence and action history.
- Each contact JSON stores the complete trace. A proposed search can remain unsent. The paid counter and recorded responses distinguish actual requests from drafts.
- `observations.review.json` contains only review candidates with a reproducible named page. A possible move requires manual employer selection. The file is prepared for the directory review serializer. Nothing is uploaded.

| Level | Meaning |
| --- | --- |
| review | A named employer listing supports the exact title and a second extraction agrees. A human should verify the finding. |
| employer_only | Evidence supports the employer but the title did not pass both checks. |
| conflict | Sources or extractions disagree. Inspect the candidate titles before deciding. |
| corroboration_lead | At least two publisher hosts show the same explicit claim. They may share an upstream source. |
| lead | A potential match remains unverified. |
| unresolved | The available citations do not establish a useful match. |

Use `--resume` to skip existing reports and continue to the next batch. Omit it to reconsider the first batch with new evidence. Use `--report-only` and the same roster, mode and backend to rebuild exports without inference or public access. Results without a new report keep their previous pass. Individual reports are saved atomically.

## Change one block at a time

| Module | Responsibility |
| --- | --- |
| evidence.py | Bound an HTML profile, read PDF passages and check attribution. |
| research.py | Reuse receipts, offer validated links, enforce spending and isolate network calls. |
| agent.py | Choose the next step, preserve leads and request an independent reading. |
| model.py | Run structured local inference and reuse identical prompts. |
| report.py | Export review files without changing any contact. |
| __main__.py | Select the roster, lock the ledger and resume work. |

The agent can open an offered page, inspect more evidence, draft a new query, or finish. It sees the remaining allowance and feedback on blocked actions. Invalid citations do not count. Repeated attempts with no new evidence or actions stop the case. The agent cannot invent an arbitrary fetch URL, authorize its own spending limit or approve a CRM change.

Run the component tests without network or model access.

```sh
venv/bin/python -m unittest discover -s ai_orchestrator/banker_agent -t .
```

The saved rosters are `banker-pilot-20-v1`, `research-five-dec29` and `banker-campaign-v1` under `private_directory_sync`. The retired experiment sources and their original paths are preserved locally in `retired-banker-prototypes/manifest.json`. No earlier review decision is used as a model answer.

## Find profiles before extracting titles

Add `--discover` to run profile discovery separately. The local model chooses a query, selects a numbered page or stops. The controller limits new public page attempts to five per person, asks for a second opinion before spending, and stops after repeated invalid actions. The normal research command can reuse the resulting search receipts and pages. Discovery never emits contact proposals.

The private `discovery-five` roster contains five contacts sampled from the campaign without a saved profile or identified prior research. A live run uses the same cumulative SQLite budget as regular research. With the initial five requests spent, this command cannot buy another search.

```sh
venv/bin/python -m ai_orchestrator.banker_agent --roster discovery-five --discover --live --batch-size 5 --max-paid 5 --per-contact 1 --resume
```

Use `--report-only` with the same mode and roster to generate the workbook from saved reports. The Discovery sheet distinguishes indexed profile links from pages that the agent actually opened. The counts describe the recorded pass. A cached result may come from an earlier pass.

| Discovery result | What was found |
| --- | --- |
| employer_page | A page on a domain attributed to the recorded firm contains the name. |
| linked_page | A fetched passage links the name and firm by text or domain. |
| snippet_lead | A search snippet links the name and firm. |
| name_only | The name occurs without a recognized firm match. Check for aliases and namesakes. |
| unresolved | No attributable name was found. |

None of these labels establishes current employment. A biography may describe a former role. Compare the indexed profile snippet, strongest passage and dates before accepting a match.

## Offline identity and employment review

Run from the backend directory with the Python environment and Pi worker installed.
The first command only uses the archived roster evidence and local Ollama. The second
rebuilds the workbook from completed receipts and fails if any required receipt is missing.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.identity
venv/bin/python -m ai_orchestrator.banker_agent.identity --report-only
```

This separate command reads the saved discovery-five, twenty and five cohorts listed in
`identity.FOLDERS`. It skips absent folders, rejects duplicate person IDs and never starts a
campaign. It accepts no live, provider or payment options. The private output directory is
`private_directory_sync/banker-agent/identity-ollama/`. Keep its workbook, JSON, prompts
and SQLite files private. Cached responses use the exact prompt, model tag and schema.
A model changed in place under the same Ollama tag requires a fresh cache for comparison.

```mermaid
flowchart TD
    A[Saved passages for each contact] --> B[Detect shared or competing profile IDs]
    A --> C[Pi selects a citation and proposes a firm and role]
    A --> D[Recover matching archived biography when available]
    D --> E[Find named employer entries and prior firm links]
    E --> F[Pi reads the longer passage]
    E --> G[Pi transcribes the isolated name and title]
    B --> H[Check identity, employer domain, dates and conflicts]
    C --> H
    F --> H
    G --> H
    H --> I[Private manual review workbook and JSON]
    D --> J[Quoted education and former employer leads]
    J --> I
```

The isolated entry is extracted by a rule before the model reads it. Its transcription
score measures copying accuracy. All model passes use Qwen3 4B and may share errors.
An exact copy cannot establish current employment or override a rejected page.
An author biography can be stale. The recovered text must match the cached URL,
capture time, individual heading and original passage. The archive reader applies
its normal freshness window, so later replays may lose an expanded biography.

Start with **Manual review**. Check the recorded employer first, then the title.
Use the numbered passage in **Evidence** and check the capture date. A lead can be
an indexed snippet, a business-line alias or a prior affiliation. An identity hold
requires distinguishing people. A conflict requires resolving incompatible sources.
A page hold means the firm published a relevant entry but the checks were inconclusive.
Even page matches and possible moves require human verification. **Model proposals**
contains raw hypotheses, including rejected guesses. **Education leads** does not
establish a degree. **Past work** leaves dates blank unless explicitly stated.
This command produces no import file, directory mutations or automatic approvals.

### Offline pilot on 29 December 2026

Of 30 saved contacts, 24 had evidence linking the name to an employer or related
business. The earlier discovery rules found 21 on those records. The updated pass
classified seven as recorded employer pages, four as other linked pages and 13 as
snippet leads. Six had only a name or no evidence. The 12 indexed profile leads
overlap those categories. The new discovery cohort contributed four leads from five.

Ten entries on firm sites included a named role, including potential moves.
The longer read transcribed seven titles exactly, but returned a rejection on all ten.
The isolated read matched nine entries. No firm and title pair passed all checks.
Decisions were seven page holds, two conflicts, two identity holds, ten leads and
nine unresolved. The export includes four education leads and nine prior work events
for five contacts after withholding history on disputed identities.

Treat this as a diagnostic run on previously collected material. The next evaluation
should use independently reviewed labels for person, firm, title and dates. Compare
the same frozen passages and model versions on wrong-person errors, stale employment,
unsupported title promotions and valid roles withheld before any wider rollout.

### Field verification and employment history, 30 December 2026

The offline identity command now runs an additional Pi session for each eligible
publisher entry. The reader receives the isolated entry and publisher without the
first model's answer. The same Qwen model runs each session. Agreement between
sessions is a transcription check and supplies no independent external evidence.
Run once without `--report-only` to populate new receipts when upgrading older caches.

**Field checks** records identity, firm, designation and timing separately. Each
reported value links to a numbered passage. The firm's domain establishes the
publisher. A matching name alone cannot resolve competing profiles. A change of
firm requires an explicit link to the recorded employer and stays in review.
A conflicting title can coexist with a firm listing. The earlier page verdict
remains available in **Model proposals**. A rejected read blocks promotion of a
current job while preserving the individual evidence for review.

Staff pages outrank general pages and author listings. Capture time breaks ties
within a source class. Only an explicit year attached to the role using “as of”
on a staff page qualifies as a dated listing. Even then, an agreed title requires
the current UTC year and the earlier identity and agreement checks. PDF entries
retain page numbers as leads. Repeated dated stints at the same firm remain
separate and undated history follows dated work. These checks apply to offline
identity replay. The live campaign and directory write paths remain unchanged.

On 30 archived records, five recorded-firm listings, three possible changes and
one editorial lead survived the identity checks. Seven entries contained matching
titles and two had conflicting titles. All nine lacked qualifying dates. No PDF
entry qualified in this sample. Automated PDF coverage uses synthetic fixtures.

## Small-model review and unsent checks

The 30 December offline iteration uses the local Qwen3 4B model through Pi Durable.
Run from the backend. The first command fills any missing inference receipts, while
the second requires completed receipts. Neither command calls a search provider,
opens external pages, schedules a campaign or writes to contacts.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.identity --draft-checks
venv/bin/python -m ai_orchestrator.banker_agent.identity --draft-checks --report-only
```

The optional drafts use the current UTC year and the archived query history.
Changing the year, archive, contact data, prompts, schema or model can require new
receipts. Both commands replace the private workbook and results JSON. Omit
`--draft-checks` for the extraction-only report.

### Reading the results

1. Start with **Manual review**. Confirm the business first. The role for review
   may be from an unverified headline. A blank agreed title means the current
   position has not been established.
2. **Field checks** shows the exact source behind each assessed value.
   A publisher listing can survive a disputed title. A related business label
   needs separate confirmation. Skip records with disputed person identities.
3. **Headline leads** and **Timing leads** separate role wording from dates.
   A headline marked transcribed passed both the text checks and the local
   model read. Recurring copies of a headline do not constitute independent
   verification. A site's “currently” or “present” label can be stale.
   A dated short title cannot establish additional division responsibilities.
4. **Past work** and **Education leads** preserve the cited text. A school is a
   lead only. Prior jobs require employment wording and exclude client references.
5. **Unsent checks** lists at most one optional proposal per contact. The planner
   filters prior queries by normalized terms, targets the missing field and
   tests its choice against reversed option order. Only the original template
   is retained. Disputed records, altered search terms, out-of-range citations,
   unstable choices and skipped employer-domain opportunities stay on hold.
   The offline runner has no action to execute these drafts.

### Evaluation protocol

The experiment scores title transcription and abstention on individual excerpts.
It does not measure whether the person currently works at a firm. Repeated
excerpts for a person may share the same publisher. The local archive sample is
a development set with assistant-assigned labels. Its private baseline and label
files must be present in `identity-ollama/experiment`. The two fictional suites
ship with the code. The first half of the separately authored suite informed
formatting improvements. Only its second half was reserved for the later check.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.lead_benchmark --mode adaptive --sample synthetic
venv/bin/python -m ai_orchestrator.banker_agent.lead_benchmark --mode adaptive --sample holdout
venv/bin/python -m ai_orchestrator.banker_agent.lead_benchmark --mode adaptive --sample mutations --report-only
venv/bin/python -m ai_orchestrator.banker_agent.lead_benchmark --mode adaptive --sample archive
venv/bin/python -m unittest discover -s ai_orchestrator/banker_agent -t .
(cd agent-runtime && node --test)
```

Add `--report-only` to a benchmark to prohibit new inference. Missing receipts fail
the run. The modes free, targeted, checked, independent and patterns are controls.
The checked control is particularly unreliable. In a separate challenge it
accepted all 60 deliberately unsuitable suggestions when the passage guard
was bypassed. It is excluded from the operational review path.

| Sample | Matched titles | Withheld unsuitable excerpts | Missed titles |
|---|---:|---:|---:|
| Archived excerpts from 13 people | 18/21 | 20/20 | 3 |
| Synthetic development examples | 30/30 | 60/60 | 0 |
| Separately authored examples, first half | 15/16 | 20/20 | 1 |
| Separately authored examples, reserved half | 8/15 | 21/21 | 7 |

The unconstrained extraction control also copied 18 titles on the archive, but
returned text in the title field on every unsuitable excerpt. Literal passage
rules alone matched the final archived score. The added reader provides a
separate transcription check. These results do not show that adding an LLM
improves accuracy over the rules alone.

The updated replay retains six employer-site titles and eight headline title
leads, five conflicts and two identity holds. Five education leads and nine
past jobs were retained. No current position passed all checks.
Use independent, human-verified source labels before assessing production accuracy.

### Guard checks and interpretation

- The candidate reader sees a bounded literal excerpt without the employer on
  file. Only a blank or a possible company/title boundary error justifies a
  contextual reread. For two simultaneous appointments, the reader must recover
  both company/title pairs in order. A conflicting prior-work heading blocks the
  current claim. The two-job test matched 24 synthetic pairs. One archived
  example remained disputed because another biography reported past employment.
- In an isolated test, the date extractor invented dates in four out of four
  undated examples. The application only calls that extractor when it finds a
  unique “as of” date next to the named role, no later than capture. The guarded
  result preserved all eight dated examples and left four undated entries blank.
  A year on a footer or event listing cannot date a staff role.
- An additional 610 synthetic mutations changed the name, business or an end
  marker. The first parser missed 102 trailing end markers. The revised parser
  withheld all 610. The examples informed the fixes, so these are regression
  results. Population accuracy remains unknown.
- The first numbered search planner changed its decision when the order of
  alternatives was reversed in 18 of 24 eligible records. The final planner
  only returns an original template that passes both orderings and checks
  against previous searches. Of the 30 records, seven required manual review,
  four changed choice, four returned edited terms, two skipped an available
  publisher and 13 retained an unsent draft. No query was submitted.

The 13 retained drafts have **no citation from the model**. The separate case
source IDs come from the existing field assessments. They help locate the
evidence under review and do not establish why the model chose a query.
All drafts remain unsent.

### Compare the archived cases on LM Studio

Run the baseline first. Each backend has its own private receipts and workbook.
The Studio runner uses Qwen3.8 27B on the configured laptop at 192.168.1.35.
It requires an idle server, loads one instance and checks its removal on exit.
The Pi worker sends the saved professional passages and response schema to that
instance. No search provider or CRM is involved.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.identity --draft-checks --report-only
venv/bin/python -m ai_orchestrator.banker_agent.identity --backend studio --draft-checks --compare-4b
```

Add `--report-only` to the Studio command to rebuild the comparison from receipts
without contacting either model server. The saved baseline and trial must cover
the same contacts, evidence and planning mode. The **Model comparison** sheet
shows the first difference for each field in order of state, value and source ID.
A model citation on an unsent check means the same reference was returned for
each ordering. It does not verify the claim or authorize a search.

### Benchmark laptop models through Pi Durable

Run these commands from the backend with LM Studio idle. Each model gets a
2,048-token context, a warm-up and a durable resume check. All six tasks use
fictional data. A simulated page read returns a fixed passage. No page or
search request can leave the benchmark. Every task runs again with the
positions and IDs reversed. Each episode permits up to three model decisions.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.studio_benchmark
venv/bin/python -m ai_orchestrator.banker_agent.studio_benchmark --guided --native-off
```

The first run uses the compatible structured endpoint and requests reasoning
effort "none". The second uses the native endpoint, explicitly disables reasoning
on supported models, rejects reasoning output and adds instructions about the
current step. Qwen3 VL 4B Instruct has no reasoning switch. Use the two flags
independently to isolate each change. Neither run measures GPU residency.

Use `--models` followed by one or more keys to limit a run. For a workbook,
pass the printed run folder names after `--report-only`. Only completed models
are included. Check any failure.txt before comparing. Median latency includes
the Node worker and Pi storage. Model loading and warm-up are separate.
Correct outcomes require reading the target source, then returning the exact
role and source ID or withholding a claim when appropriate. A wrong title,
extra name text, an unsupported citation or a paid search attempt counts against
the strict output check. Partial results never enter the contact directory.

### Autonomous five-person pilot

Run from the backend. The first command uses public pages and permits up to
25 new Brave requests across the pilot, five per banker. The second permits
one additional review of held cases within the same persisted allowance.
The final command reads Pi logs only.

```sh
venv/bin/python -m ai_orchestrator.banker_agent.autonomous --live
venv/bin/python -m ai_orchestrator.banker_agent.autonomous --live --recover
venv/bin/python -m ai_orchestrator.banker_agent.pi_activity
```

The Python controller coordinates the pilot. Each new extraction, blind audit
or alternate strategy decision uses a separate Pi Durable submission via
`agent-runtime/worker.mjs`. The same 27B model sees the evidence twice with
different instructions. A cached answer reuses the saved receipt. Search and
page reads use Python and appear on the Actions sheet. They do not appear as
Pi tool calls. The local pilot does not register a job on the hosted dashboard.

The agent attempts every unique eligible result returned by the provider,
including links where the snippet omits the name. It reuses cached reads and
records failed attempts. Restricted profiles remain snippet-only. Named
passages are ranked to fit the model context. The controller blocks repeat
queries and stops after three unsuccessful strategies. A confirmed staff entry
or agreement across two publisher domains can end research early.

Under `private_directory_sync/banker-agent/autonomous-five/`, open
`activity.csv` to see Pi request IDs, local submission IDs and validation
outcomes. IDs are scoped to each SQLite file. A completed Pi task can still
fail application validation. Inspect `review.xlsx` for decisions and evidence.
`observations.review.json` is for human review only. Directory sources can
syndicate old information. Check the firm, data freshness and identity before
accepting any title. A single publisher yields a lead. A former-employment
reference or conflict requires review.

### Single-session Pi Durable agent

Run one persistent Pi Durable session per banker instead of isolated per-step
calls. `agent-runtime/session.mjs` owns the multi-turn tool loop using
`agent-runtime/studio-api.mjs` for LM Studio (`/v1/chat/completions`,
`reasoning_effort: "none"`, `redirect: "error"`) or Ollama (`/api/chat`,
`think: false`). Python (`ai_orchestrator.banker_agent.pi_session`) executes
each tool over stdio NDJSON against the existing `Case`, `Ledger`, attribution,
and `title_review` checks.

```sh
# Offline cached smoke test (zero paid searches, zero live web fetches)
venv/bin/python -m ai_orchestrator.banker_agent.pi_session --only "Shweta Kadyan" --output pi-session-smoke

# Live five-banker run with capped Brave budget
venv/bin/python -m ai_orchestrator.banker_agent.pi_session --live --max-paid 5 --per-contact 2 --output pi-session-five

# Inspect full assistant messages and tool calls from saved SQLite sessions
venv/bin/python -m ai_orchestrator.banker_agent.pi_session --output pi-session-smoke --transcript
```

Each banker gets one SQLite database under
`private_directory_sync/banker-agent/<output>/sessions/<contact_id>.sqlite3`
holding the full conversation, tool calls, tool results, and usage ledger.
Registered tools are `get_case_state`, `list_sources`, `list_unread_pages`,
`open_page`, `open_all_eligible_pages`, `search_brave`, `check_evidence`, and
`finish_investigation`. Accepted `finish_investigation` calls set
`control.terminate: true` to stop the session immediately; rejected calls return
an error message so the model corrects itself in the same session.

Every assistant message, tool call, and tool result streams live to stdout and
is appended to `<output>/progress.log`,
`<output>/sessions/<contact_id>.transcript.log`, and
`<output>/sessions/<contact_id>.transcript.jsonl`. Completed sessions return
their saved result offline without calling LM Studio. Interrupted sessions
resume from committed tool results in SQLite without repeating earlier calls.

Default model is `qwen/qwen3.8-27b` on LM Studio (`192.168.1.35:1234`), loaded
once per run with `--context` (default 8192) and unloaded on exit. In the
30 December 2026 smoke test on `Shweta Kadyan` (offline, cached evidence, zero
paid searches), the single session completed in 16 entries and 8 tool calls,
self-corrected a schema error on `finish_investigation.basis`, and returned
`corroborated` / `Associate Vice President` with `accepted=True`.

Keep `autonomous.py` (`autonomous-five`) for comparison against the earlier
24-submission pilot. All outputs stay private and never modify the CRM.
