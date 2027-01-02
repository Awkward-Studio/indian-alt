# Local contact preview · 24 December 2026

Operator-only Django smoke test. The operator supplies an existing local admin ID for policy simulation. This is not a user authentication endpoint. No browser, Railway, Celery, scheduled sync or database write path is enabled.

Install the backend and optional pilot dependencies. Start an idle loopback Ollama with granite4:3b installed. Use the local Postgres database. Example with a fictional name to replace with an exact record name.

```sh
PGOPTIONS='-c default_transaction_read_only=on' venv/bin/python manage.py test_local_contact_agent --actor "$LOCAL_ADMIN_ID" 'Count deals for Mira Shah'
```

Supported phrases begin with “Show contact details for”, “Count deals for”, “List the deals for” or “Verify the current employer of” and end with the exact full name. The last command requires --public-search and a Brave Search key. Only the public name and firm or employer domain are submitted. Do not include confidential terms. Name resolution rejects duplicates, single names and non-bankers. Granite must agree with the action and exact target. The CLI reconciles primary and additional deal IDs and prints only the number of matching deals. Search candidates are temporary. Keep console output private.

## Observations

Six distinct real commands routed correctly. Three deal checks matched the union of foreign key and many-to-many relationships. Five negative controls stopped before inference. Ten real banker lookups using Brave returned seven single candidates, one conflict and two without a match. Five had both candidate profiles and indexed employer mentions. Only one employer page was validated end to end, using a dedicated Avendus page parser. An indexed URL used a legacy path. The corrected canonical URL returned the name, exactly one matching personal profile and a title. No record was changed.

## Before enabling sync

Use authenticated application permissions and stable contact IDs, plus explicit selection for namesakes. Keep source dates, field-level conflicts and prior employment history. Require reviewed evidence before any edit. Add provider quotas, backoff, status reporting and a defined retention policy. Confirm contractual rights for storing search data. Never import another member's LinkedIn Profile API data. LinkedIn sign-in covers the member signing in. Evaluate a licensed source for broader coverage or collect information directly with consent. Add employer-specific validators and test the planned 50-person holdout before scheduling refreshes.

- [LinkedIn Profile API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-api)
- [LinkedIn sign-in](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2)

## Local routing benchmark · 24 December 2026

With the same local configuration and idle Ollama, run

```sh
PGOPTIONS='-c default_transaction_read_only=on' venv/bin/python manage.py test_local_contact_agent --actor "$LOCAL_ADMIN_ID" --benchmark
```

The command samples up to 50 banker records in primary-key order, rotating through available groups. Duplicate checks include other contact types. Complete means the name passed the grammar, was unique, and the record had a bank and title. Prompts rotate through three fixed read commands. Public search is disabled.

Of 977 banker records, the sample included 13 complete records, 13 missing titles, 12 duplicate-name records and 12 names outside the grammar. No separate missing-bank cases appeared. Granite agreed on all 26 eligible reads (9 lookups, 9 counts and 8 deal lists). All 17 deal checks matched the primary and additional relationships. Resolution withheld 24 records before inference. Duplicate records may share a prompt.

This measures routing on fixed wording. Employer, profile and title accuracy still require independent review on a separate sample.
