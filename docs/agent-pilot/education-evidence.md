# Directory education evidence

Deep sync v8 keeps school affiliation as a lead. When an employer biography lists a school without a qualifying credential, the planner can spend an unused search on qualification evidence after checking employment history. Search limits, cooldowns, identity conflicts and the existing source checks still apply. A missing result leaves education unresolved. The HTML report shows the held excerpt and reason.

The qualification screen is an English-language heuristic. It can miss unfamiliar credentials and cannot establish completion or identity from an abbreviation. Reviewers must check the actual source. Never submit an inferred qualification. A different supported field can still be reviewed.

## Existing runs

Keep old checkpoints intact. Use a new run name for fresh research because the deep pipeline version changed. Running the sync CLI reads hosted contacts even in offline search mode. For an offline comparison use the commands below from the backend with the pilot requirements installed.

```sh
venv/bin/python -m unittest discover -s ai_orchestrator -t . -p 'test_directory*.py'
venv/bin/python -m ai_orchestrator.directory_baseline private_directory_sync/p11/pilot.json private_directory_sync/p11/pilot.snippets.gemma.audit.json
```

The second command needs the private checkpoint, saved audit and adjacent snapshot database. It uses a temporary database copy and recorded predictions. Exit code 1 means drift. Check candidate changes independently from grounded fields. No private input is needed for the unit suite.

Re-export old checkpoints before importing. The exporter filters held education and keeps eligible titles. The API rejects a whole batch containing an unsupported claim. Reject obsolete pending claims or correct them using independently verified qualifications. Existing contacts and past decisions are untouched.
