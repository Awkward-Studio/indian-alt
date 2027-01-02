# Pi search choices on five saved banker records

Qwen3 4B with a filtered action menu matched the preferred next action in eight of ten decisions. Use it for the next supervised pilot. Keep the existing default until a larger comparison measures actual supported fields per search.

## Method

Each model received two cases per banker. First uses the first saved Brave response and the highest-ranked extra page if archived. Review uses all saved evidence with a fresh menu. These are independent decisions on known records, not simulated multi-turn search results. No live searches ran. Both models used the same structured native Ollama adapter with temperature zero, local Pi sessions and no thinking mode.

The expected action is a development heuristic defined in directory_pi_eval.expected. It prioritizes namesake resolution, conflicting role history, missing profiles, employer evidence and education. Exact action agreement can penalize useful alternatives such as employer-specific follow-ups. Filtering was tuned on this cohort. Always taking the first preferred option in the Python policy is also a strong baseline. These results cannot establish that an LLM is superior to rules.

| Menu | Model | Matches | Median seconds |
|---|---|---:|---:|
| Full | qwen2.5:1.5b | 2/10 | 0.86 |
| Full | qwen3:4b | 2/10 | 2.60 |
| Filtered | qwen2.5:1.5b | 2/10 | 0.76 |
| Filtered | qwen3:4b | 8/10 | 2.48 |

## Individual decisions

| Case | Preferred | Full 1.5B | Full 4B | Filtered 1.5B | Filtered 4B |
|---|---|---|---|---|---|
| first-1 | employer | followup | profile | followup | followup |
| review-1 | education | followup | profile | filing | education |
| first-2 | profile | profile | profile | profile | profile |
| review-2 | employer or independent | profile | profile | filing | employer |
| first-3 | profile | profile | profile | profile | profile |
| review-3 | history | profile | profile | filing | history |
| first-4 | employer | profile | profile | filing | employer |
| review-4 | history | profile | profile | filing | history |
| first-5 | employer | followup | profile | followup | followup |
| review-5 | history | followup | profile | filing | history |

## Evidence limits

The revised profile parser selected four review candidates from five saved records. One record still had competing owners across two URLs. Three records had role disagreements. A profile match does not establish the current title.

The early HTML reader detected name and firm together in some pages but found no new explicit role or education signals in this probe. The existing employer parser separately found two titles. Short team cards and first-name-only descriptions remain difficult. The next experiment should compare page reading enabled and disabled, with identical budgets, on unseen records and independently reviewed identity and title labels.
