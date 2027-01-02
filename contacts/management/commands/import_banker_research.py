"""Store a private free_agent results.json as read-only Directory research."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from contacts.directory_review import current, external_contacts, identity, words
from contacts.models import DirectoryResearchResult


def summarize(row):
    submitted = row.get("submitted") or {}
    provenance = row.get("provenance") or {}
    checks = provenance.get("provenance_summary") or {}
    sources = []
    for evidence in provenance.get("tagged_evidence", []):
        url = evidence.get("url") or ""
        quote = (evidence.get("quote") or "").strip()
        if not quote or not evidence.get("quote_verified"):
            continue
        try:
            URLValidator(schemes=["https"])(url)
        except ValidationError:
            continue
        if urlsplit(url).username is not None:
            continue
        sources.append(dict(url=url, quote=quote[:2000], origin=evidence.get("origin") or ""))
    flags = []
    if not submitted:
        flags.append("No final submission")
    elif not submitted.get("status"):
        flags.append("The model returned findings without an assessment")
    if submitted and submitted.get("status") in ("move", "conflict"):
        flags.append("Verify current employment independently")
    reported = words(str(submitted.get("current_employer") or ""))
    recorded = words((row.get("contact") or {}).get("firm") or "")
    if reported and recorded and reported != recorded and submitted.get("status") == "confirmed":
        flags.append("The model marked a different firm name as confirmed. Check for a move or alias.")
    if checks.get("possible_namesake_flags"):
        flags.append("Possible namesake")
    if checks.get("same_entity_or_group_hint"):
        flags.append("Possible firm alias or group company. Verify before treating this as a move.")
    if checks.get("possible_missed_move"):
        flags.append("Possible employer change")
    if checks.get("unmatched_quotes") or checks.get("unverified_urls"):
        flags.append("Some cited evidence could not be matched")
    if submitted and not sources:
        flags.append("No matching source passage")
    if submitted and not row.get("clean_pass_meta", {}).get("ok"):
        flags.append("Second pass unavailable")
    for key, label in (("current_title", "title"), ("current_employer", "employer")):
        value = str(submitted.get(key) or "").strip().casefold()
        if value and sources and not any(value in s["quote"].casefold() for s in sources):
            flags.append(f"The reported {label} does not appear verbatim in the matched passages")
    raw = row.get("raw_submitted") or {}
    if raw and any(raw.get(k) != submitted.get(k) for k in ("current_employer", "current_title", "status")):
        flags.append("The second pass changed the employer, title or assessment")
    return dict(
        employer=str(submitted.get("current_employer") or "")[:250],
        title=str(submitted.get("current_title") or "")[:250],
        status=str(submitted.get("status") or ("unrated" if submitted else "incomplete"))[:50],
        flags=flags, sources=sources[:12], searches=row.get("paid_searches", 0),
        tools=row.get("tool_calls", 0), elapsed=row.get("elapsed_s", 0),
        education=[x[:250] for x in submitted.get("education") or [] if isinstance(x, str)][:8],
        past=[str(x.get("employer"))[:250] for x in submitted.get("past_roles") or []
              if isinstance(x, dict) and x.get("employer")][:10],
    )


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("results", type=Path)
        parser.add_argument("--run-id", required=True)
        parser.add_argument("--model", required=True)
        parser.add_argument("--commit", action="store_true")

    @transaction.atomic
    def handle(self, *args, **opts):
        path = opts["results"]
        rows = json.loads(path.read_text())
        stamp = timezone.datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.get_current_timezone())
        people = {str(c.pk): c for c in external_contacts().select_related("bank").filter(
            pk__in=[r["contact"]["id"] for r in rows])}
        if not rows or len(people) != len(rows):
            raise CommandError("Missing, excluded or duplicate contacts")
        batch = []
        for row in rows:
            ref = row["contact"]
            person = people[ref["id"]]
            if not words(ref["name"]) or words(ref["name"]) != words(person.name):
                raise CommandError("Contact name mismatch")
            findings = summarize(row)
            if words(ref["firm"]) != words(current(person, "bank")):
                findings["flags"].append("Research used a different firm label: " + ref["firm"][:250])
            batch.append(DirectoryResearchResult(
                contact=person, identity=identity(person), observed_at=stamp, findings=findings,
                run_id=opts["run_id"], model=opts["model"]))
        if DirectoryResearchResult.objects.filter(run_id=opts["run_id"]).exists():
            raise CommandError("This run ID is already in use")
        if opts["commit"]:
            DirectoryResearchResult.objects.bulk_create(batch)
        self.stdout.write(f"{'Stored' if opts['commit'] else 'Validated'} {len(batch)} research results")
