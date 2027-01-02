# Brave banker verification pilot

Run from the backend directory. The pilot produces private review files. It never imports proposals or edits contacts.

## Recheck downloaded evidence

```sh
venv/bin/python -m ai_orchestrator.directory_brave --verify-saved --ten
```

This reads the existing ten-person pilot, its SQLite receipts and saved employer pages under private_directory_sync. It uses no API credits or model calls. Omit --ten for the first five. Add --adaptive to inspect a completed V12 run. The original review.json stays intact during verification.

## Run adaptive discovery

```sh
venv/bin/python -m ai_orchestrator.directory_brave --live --ten --adaptive
```

This sends professional names, employer names and search terms to Brave and reads public pages. It uses the configured Brave key and local Ollama model. It requires the original pilot contacts in live-five-v8/run.json and p11/pilot.json. The ten-person sample excludes the original five. Only run for an approved sample.

The first adaptive run creates brave-ten-v12, with its own budget of up to four searches and ten page requests per person. Repeating the same command uses the existing receipts. An interrupted search without a recorded response stops the run for inspection. Do not clear the ledger to retry it.

The agent skips initial-only names. It can follow a prospective employer when the same search result connects the person to the recorded firm. It can also try spaced firm names and employer-domain searches. These choices consume the existing per-person allowance. A conflict can trigger a follow-up but still prevents automatic acceptance.

## Review the output

Open verification.xlsx for decisions, passages, source links and suggested follow-ups. verification.json includes the supporting records, excluded URLs and JavaScript-only pages. The workbook groups repeated copies of the same title from one publisher. An employer search excerpt can come from an indexed page that the static reader could not render. Treat it as a lead. A dated appointment establishes historical evidence only.

The original review.json retains model output and raw findings. Inspect those when an identity is disputed. An unresolved result means the verifier did not find a qualifying relationship in the material it checked.
