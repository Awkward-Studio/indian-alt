# Resolving banker records in IA Directory

Run the contact migrations through 0011_review_seen_through before serving the updated contact list. The operator pilot writes bankers.review.json alongside verification.xlsx in its private output folder. The workbook includes the employment timeline. Keep both files private.

1. An administrator opens IA Directory → Review changes → Import research and selects bankers.review.json. Files containing zero cases need no import.
2. Open Resolve bankers to see the queue, or use Resolve banker under an individual contact. The latter filters by contact ID. Staff, administrators and assigned reviewers see only cases within their existing access.
3. Compare the exact employer and identity before comparing titles. Review source excerpts and open the links. An open-ended profile is a lead. Capture dates describe the snapshot and do not establish job order.
4. Keep the current record, enter a confirmed title or select an existing employer. Leave pending makes no decision. A decision note is optional. Employer confirmation changes only the contact’s bank. Historical deals retain their recorded institution.
5. Use History to review the before and after values, evidence, reviewer and notes. A stale case can be dismissed or replaced by fresh research. Reimporting an identical observation does not reopen it.

A search run never writes to contacts. Export and administrator import remain separate steps. Duplicate or older field observations are skipped. Unmatched names, institutions or IDs need a new scoped snapshot. The test suite uses a disposable PostgreSQL database. No production data is required.

## Offline regression run

Run `venv/bin/python -m ai_orchestrator.directory_resolution_replay` from indian-alt. It reads the original five browser economy runs and the ten distinct V12 records. The command rejects overlapping contact IDs and blocks network connections and subprocesses. It rechecks existing evidence and does not perform new inference. Keep the saved SQLite databases available, including the employer page snapshots used for cross-run comparison.

The private outputs in `private_directory_sync/resolution-replay-15/` include the source workbook and the administrator import file. “No case” means no new manual conflict was exported. Consult the evidence status and next action to distinguish unresolved people from supported positions. A first-name hint alone cannot establish a promotion or employer move.

Identical evidence with a newer capture date advances the field's seen-through timestamp without overwriting reviewer history. Event order and capture dates are ignored when comparing the evidence. A changed source, role, period or passage can create a new case. If the contact's name, profile or bank has changed, repeat the identity check before deciding.

## Current firm and designation

The first worksheet pairs each firm and title with its evidence and review state. The recorded firm stays separate. An employer card captured within 30 days can support a current-role lead when no conflicting title or move is pending. This freshness window is a pilot assumption. A dated appointment, past job, school or LinkedIn match alone cannot establish a current role. Always inspect the source before applying a change.

The Brave pilot now searches for current employment. A missing degree or LinkedIn URL alone never triggers another search. Live runs use a separate -current receipt folder so an old education search cannot be resumed. Economy mode reuses eligible cached queries from earlier pilots. The one-request default applies per contact in that new folder. The offline 15-person report retains earlier query traces for audit.
