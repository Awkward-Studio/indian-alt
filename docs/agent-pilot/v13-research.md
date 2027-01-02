# Banker research agent | V13 decision brief

25 December 2026 · India Alternatives · Research and proposed experiments

**Decision. Keep the current search provider and local extraction model for the first engineering pass, subject to the account terms below. Change when the agent searches again.** Make it read the best first-round sources, decide what fact is missing, then choose one action that could resolve that gap. Retain human review for employment changes.

The main outcome is a correctly identified person with a supported, dated employment claim. Count a historical appointment, a possible move and an employer-confirmed present role separately. None of those alone proves that a CRM update is safe.

## 1. What happened in the live pilot

The [V12 comparison workbook](../../private_directory_sync/original-ten-v12/verification.xlsx) covers ten records. Nine received live searches. One required a full surname. The nine produced one employer transition, one dated appointment, one employer-site excerpt, one directory lead, one possible move and four unresolved cases. No automatic updates occurred. This is a small, previously examined sample. It does not estimate production accuracy.

I joined each saved request to its results in execution order. A URL is new the first time it appears for that person. The name check uses the existing exact phrase matcher against titles and descriptions. A name match says nothing about identity. Search excerpts can differ for repeated URLs.

| Search action | Calls | Hits | New URLs | New URLs naming person | New URLs naming person and recorded firm | First appearance of a cited URL |
|---|---:|---:|---:|---:|---:|---:|
| Opening biography | 9 | 60 | 60 | 54 | 42 | 7 |
| Employer | 9 | 104 | 99 | 0 | 0 | 0 |
| Profile | 9 | 27 | 20 | 15 | 9 | 0 |
| History | 5 | 36 | 4 | 2 | 2 | 0 |
| Independent | 2 | 24 | 16 | 13 | 0 | 0 |
| Appointment | 1 | 14 | 11 | 10 | 0 | 0 |
| Firm spelling | 1 | 0 | 0 | 0 | 0 | 0 |
| **Total** | **36** | **265** | **210** | **94** | **53** | **7** |

- **18 of 36 requests** added no new URL with the exact name. Employer queries did return three name mentions on previously seen URLs. A generic team page can still lead to a useful biography. Measure that separately.
- Among 94 new URLs mentioning the name, 31 came from LinkedIn, 24 from RocketReach and 14 from ZoomInfo. These 69 URLs are not 69 independent confirmations. Nine profile searches added 15 name-bearing URLs, but none named the person in the title on first appearance. Some descriptions mentioned the person on another professional’s page.
- Of 26 read attempts, 15 returned OK, five returned redirects, four returned 403 and two hit a cooldown. Only two pages became model documents. The 15 include two JavaScript shells from one employer and five pages from a different employer with no exact name in static text. Rendering everything would not address this whole gap.
- The two documents generated ten claims. Five passed review-only validation. Two lacked verbatim evidence, two failed degree validation and one failed role validation. Rejections require inspection before relaxing a rule.
- The new-firm query surfaced additional support for a move despite adding no URL to the final findings. The verifier has narrow acceptance rules. Distinguish evidence found, evidence used, and verified claims.

### What would fewer searches have preserved?

I removed later search responses and restricted saved pages and extracted documents to URLs in the retained results. I ran the existing verification logic without supplying precomputed resolution or saved title fields. I compared only the findings and moves lists. The original query planning, page selection, extraction and cross-run title checks were not repeated.

| Evidence available to verifier | Records with a finding or move, out of 9 | Exact matches to original lists, including empty lists |
|---|---:|---:|
| First response, titles and descriptions alone | 3 | 7 |
| First 3 results plus corresponding saved material | 4 | 7 |
| First 5 results plus corresponding saved material | 5 | 8 |
| Entire first response plus corresponding saved material | 5 | 9 |
| All responses plus corresponding saved material | 5 | 9 |

The seven cited URLs were present in the first responses. Restricting to the top five dropped one supporting URL. Later queries may have caused the agent to fetch or select documents in the first place. The result justifies an **early reading experiment**, not a hard top-five filter or a promised 75% saving. The [local aggregate diagnostic](../../private_directory_sync/v12_yield.py) is private and assumes the original receipts and verifier version.

## 2. Resolve data rights before expanding

[Brave’s published API terms](https://api-dashboard.search.brave.com/documentation/resources/terms-of-service), updated 1 September 2026, sections 3(b) and the order of precedence, restrict storage beyond transient operation and certain uses for training, evaluating, benchmarking or improving AI models or services. An applicable order form can change the analysis. I did not inspect a signed order form or establish whether these particular uses are permitted.

[Memory.once and Memory.search](../../ai_orchestrator/directory_brave.py) persist result bodies in SQLite. Reports can also include search excerpts. Review the account agreement against both uses before expanding retention or reusing results as evaluation material. Inventory existing copies and exports with the account owner. No data was removed in this review.

Separate the durable job ledger from source content. Track internal run IDs, attempts, timing, budget and state. Give each provider its own retention rules and expiry process covering logs, backups and exports. Never assume that storing a hash grants rights to store the underlying response. Use synthetic fixtures and independently authorized evidence for regression tests. If responses expire, mark evidence unavailable rather than silently resending a paid request. Review a new provider’s terms and data handling before sharing any contact information.

## 3. Change the decision loop

| Observed implementation | Proposed change | What to measure |
|---|---|---|
| [Pilot entry point](../../ai_orchestrator/directory_brave.py) passes name, firm and ID. The ten-person selector drops the profile field. All ten source profiles were empty, so passing it through would not have changed this run. | Resolve the internal contact first. Use a recorded profile, firm domain, dated title and full surname locally when available. Keep private correspondence and unrelated CRM fields out of external queries. | Correct person among first five candidates, wrong-person proposals, initial-only records resolved locally |
| The planner quotes only the first two canonical firm words. An employer fallback omits the person. | Start with the full distinctive firm name plus exact person. Keep a reviewed alias table with legal names, brands, domains and effective dates. Use a generic firm lookup once per firm when its domain is unknown. | New anchored sources per request and validated domain reuse |
| Four turns usually run before final extraction. Some collection happens during the loop. | After each response, score pages, inspect one to three promising sources and rerun verification. Stop when the requested field is sufficiently supported or no action can disambiguate it. | Incremental accepted fields per additional search, latency and inspection cost |
| [Follow-up logic](../../ai_orchestrator/directory_verification.py) depends on a narrow title layout and a past-employer phrase in the same result. | Build a candidate employment history from separate, attributed passages. Search a new firm only when linked to the same person. Preserve an alternative identity until linked. | Correct transitions versus false merges |
| [Web reader](../../ai_orchestrator/directory_web.py) stops at redirects. Name checks use static HTML. | Validate redirect destinations, inspect structured data and use a restricted renderer for confirmed shells. | New usable pages by recovery method |
| Current review status combines evidence type and outcome. | Keep identity confidence, source type, event date, title quality and review decision separate. | Precision and coverage by field and evidence type |

### A bounded search policy to try

1. **Resolve locally.** A short surname or name collision triggers a local lookup using the existing contact ID and confirmed records. A single verified profile or documented firm relationship can supply the missing identity. Otherwise stop. Do not guess a surname.
2. **Search once.** Use one precise name and employer query. Protect name spelling and keep relevant alternative excerpts separate. Prefer employer pages and public appointment notices, then professional associations and named deal announcements. Store an employer-domain mapping only after validation.
3. **Read before searching again.** Rank by subject match, firm connection, publisher, page type, dated wording and novelty. Penalize topic tags, search listings, duplicate biographies, directories and other people’s profiles. Inspect the page owner separately from people mentioned in its text.
4. **Choose one missing fact.** Use the table below. Require a concrete reason for each extra request. Log the expected contribution and actual outcome. Keep the existing four-search ceiling while testing this policy. Never transfer unused quota to a new person automatically.
5. **Stop explicitly.** Return supported employer role, dated historical appointment, lead only, disputed, identity missing, inaccessible or insufficient evidence. Absence from a team page does not establish departure. A skipped case remains in the denominator.

| Remaining question | Next action | When to stop |
|---|---|---|
| Right person, uncertain current employer | Search the named candidate employer and appointment terms. Prefer the destination firm’s biography or release. | No link to prior employer, verified profile or other distinguishing evidence |
| Right employer, missing title | Search its validated domain for the full name. Check the team card, announcement, press kit and named PDF entry. | Only undated directory duplicates remain |
| Role disagreement | Extract dates and firm-specific roles. Allow parallel positions. Look for explicit appointment, departure or promotion language. | Dates cannot order conflicting claims |
| No matches | Try one documented alias or spaced spelling. Use a transaction name only if already public and tied to the person. | No independent anchor after the variant |
| Wrong page loaded | Inspect redirect or script-shell status and try a permitted alternate first-party page. | Access denied, cooldown, unsafe destination or unsupported source |

This is an application of retrieval informed by earlier evidence. [IRCoT, ACL 2023](https://aclanthology.org/2023.acl-long.557/) studies multi-step QA. Its published results do not establish gains for banker verification.

## 4. Provider and extraction choices

| Option | How to use it here | Decision |
|---|---|---|
| [Brave Web Search](https://api-dashboard.search.brave.com/documentation/services/web-search) and [request reference](https://api-dashboard.search.brave.com/api-reference/web/search/get) | The current adapter keeps title and description but drops alternative excerpts and query alteration metadata. Eligible plans can supply up to five extra excerpts. Check actual response fields. Disable automatic spelling changes on the exact-name pass. Use controlled variants later. | First experiment if permitted. Avoid treating excerpts as confirmed facts. |
| [Brave LLM Context](https://api-dashboard.search.brave.com/documentation/services/llm-context) | Provides query-based extracted chunks with relevance controls. It cannot target a particular known URL. Test a balanced threshold against Web Search on authorized unresolved cases. | Second experiment for weak passages. Count as a separate retrieval request. |
| [Playwright](https://playwright.dev/python/docs/docker) | For a trusted employer domain returning a script shell, capture the rendered person section in an isolated worker. | Pilot selectively. Two shell responses in this run concerned only one person. |
| [Tavily Extract](https://docs.tavily.com/documentation/api-reference/endpoint/extract) | Takes specified URLs and supports advanced extraction and relevant chunks. Compare it on the same permitted difficult pages against local extraction. | Optional managed alternative if local rendering is expensive to operate. Review third-party access first. |
| [Exa Search](https://exa.ai/docs/reference/search) | Test independent discovery on a held-out set. Its current API calls category selection legacy and recommends describing the desired page in the query. | Defer until retrieval gaps remain after local changes. |
| [Pydantic Evals](https://ai.pydantic.dev/evals/) and [durable execution](https://ai.pydantic.dev/durable_execution/) | Implement deterministic checks over cases and structured fields. Keep the existing ledger during experiments. Consider durable orchestration when moving beyond one locked writer. | Add evaluations first. An orchestration migration alone would not fix these misses. |

[Brave’s published Search price](https://api-dashboard.search.brave.com/app/plans) is USD 5 per 1,000 requests at review time. At list price, 36 calls are USD 0.18 and nine are USD 0.045 before credits, contract differences, model or browser costs. The extra USD 0.135 is less important here than getting a correct identity and reducing reviewer time.

## 5. Evidence extraction and safety

**Page recovery.** Preserve the existing public HTTPS checks. Disable automatic redirects. Allow at most two manually checked redirects within a validated employer domain, revalidating the destination and resolved addresses on every hop. Reject private, local and metadata addresses. Separate permanent redirects from access denials. Honor site rules, cooldowns and [robots guidance](https://www.rfc-editor.org/rfc/rfc9309.html). Follow [OWASP SSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html). Respect [LinkedIn restrictions](https://www.linkedin.com/help/linkedin/answer/a1341387) and keep automated access to its profile pages disabled.

**Render only if needed.** Look first for a named heading, JSON-LD, semantic cards and server-rendered text. [Google documents the app-shell pattern](https://developers.google.com/search/docs/crawling-indexing/javascript/javascript-seo-basics) and [ProfilePage mainEntity](https://developers.google.com/search/docs/appearance/structured-data/profile-page). Check that structured person data belongs to the same visible subject. Do not follow remote JSON-LD contexts. Isolate the browser under a separate, unprivileged user with sandboxing, an outbound filtering proxy and no credentials. Bound requests, downloads, bytes and elapsed time. Block service workers and uncontrolled secondary requests. [Playwright browser contexts](https://playwright.dev/python/docs/api/class-browsercontext) are one layer. Enforce network restrictions outside the browser too.

**Read one person at a time.** Split team pages at peer headings or card boundaries. Search the entire biography for firm, history, appointment and education passages. Return the exact supporting span with heading, publisher and capture date. Preserve PDF page and column boundaries. Use [Trafilatura](https://aclanthology.org/2021.acl-demo.15/) as an optional article-text baseline, with a separate card parser for team pages. [Lost in the Middle, TACL 2024](https://aclanthology.org/2024.tacl-1.9/) supports testing short relevant passages instead of relying on a larger context window alone.

**Keep web content untrusted.** The model may propose structured claims. Application code should check URLs, budgets, subject boundaries and citations. Give the extraction worker no CRM write tools. Validate proposed follow-up firm strings against their source span before sending a query. See [OWASP guidance on indirect prompt injection](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html).

## 6. Resolve people and employment over time

Treat a name as a way to find candidates. Treat a matching person as a separate decision. The [WePS web people benchmark](https://aclanthology.org/S07-1012/) frames the identity problem. [Splink’s evaluation guide](https://moj-analytical-services.github.io/splink/topic_guides/evaluation/edge_metrics.html) is useful for evaluating pairwise matching. A learned matching model would need substantially more labeled examples than these nine.

For each permitted claim, record the internal person key, candidate employer, normalized and original title, role family, status, effective start and end if explicit, publication date, retrieval date, publisher, evidence type, source locator and identity anchors. Use the temporal relationship model in [Schema.org Role](https://schema.org/Role) as a reference.

- An employer biography explicitly linking the current and recorded firms can support a proposed move. A directory alone cannot.
- A dated appointment supports that event. It does not prove continued employment. Preserve unknown end dates and allow multiple roles.
- Keep exact titles such as senior associate distinct from associate. Keep geographic scope and division separate. A crawl date or website update date is never a promotion date.
- A professional qualification, degree, attendance and graduation are separate claims. Split compound fields and keep the degree attached to its institution. Inspect rejected examples before adding qualification synonyms.
- Count independent publishers and underlying announcements separately. A syndicated release repeated on five sites is still one underlying announcement. Mark disagreements for review.

## 7. Test plan and release decision

Use an independently authorized, blinded set of 50 additional cases for a first comparison. Include documented transitions, common names, short names, historical titles, JavaScript pages, PDFs, missing evidence and access failures. Split by person and employer so a biography or duplicate cannot appear in both development and holdout sets. Use two reviewers for disputed cases. Label the correct person, employer, title, effective date, supporting evidence and fields that should remain unknown.

| Experiment | Change one thing | Primary outcome |
|---|---|---|
| A | Reproduce V12 on the same eligible records | Baseline accepted claims, cost and false merges |
| B | Read first results before choosing another search | Accepted fields per search, with no loss in correctly identified people |
| C | Add approved local identity context and firm aliases | Fewer wrong-person matches and fewer unnecessary skips |
| D | Add validated redirects, structured data and conditional rendering separately | Additional supported facts per recovered page |
| E | Add timeline extraction and independent claim verification | Fewer historical roles labeled current |
| F | Compare an alternate provider only on unresolved cases with authorization | Additional correct identities per incremental dollar and reviewer minute |

Track all eligible records and attempted records separately. Report correct current titles divided by eligible people, supported proposed claims divided by all proposed claims, incorrect identity assignments, citation support, abstentions, median reviewer time, API calls and p95 latency. Separate URLs discovered from pages read, named passages found, claims extracted and claims accepted. Evaluate each field independently using the principles of [FActScore](https://aclanthology.org/2023.emnlp-main.741/) and [ALCE](https://aclanthology.org/2023.emnlp-main.398/).

Proposed gate for a larger review-only pilot: no wrong-person proposals or unsupported current-employer changes, no decline in correctly sourced records, and either fewer searches or more supported fields at the same budget. Fifty cases cannot establish a safe unattended write rate. Keep CRM writes disabled.

**Recommended order**

Establish permitted retention and the evaluation fixture set, repair local identity input and search telemetry, move extraction inside the search loop, then test page recovery and timeline validation. Defer provider replacement until a controlled comparison shows what it adds.
