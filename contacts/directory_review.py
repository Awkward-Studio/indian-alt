"""Review-only staging. No import operation may edit a contact."""
from datetime import date, datetime
from urllib.parse import urlsplit

from django.core.validators import validate_email as django_validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from banks.models import Bank
from .models import Contact, DirectoryProposal as Proposal, DirectoryResearchResult
from .services.education_evidence import education_hold, REASONS
from contacts.services.external_directory import external_contacts
from .services.profile_discovery import words


def safe_source(value):
    url = urlsplit(value)
    if url.scheme != "https" or url.username is not None or url.port is not None:
        raise ValidationError("Use a public HTTPS source.")
    return value


def safe_email(value):
    addr = str(value or "").strip()
    try:
        django_validate_email(addr)
    except DjangoValidationError:
        raise ValidationError("Enter a valid work email address.")
    return addr.lower()


def safe_linkedin_url(value):
    raw = safe_source(str(value or "").strip())
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower().removeprefix("www.")
    if not (host == "linkedin.com" or host.endswith(".linkedin.com")) or not parts.path.lower().startswith("/in/"):
        raise ValidationError("Use a public https://www.linkedin.com/in/... profile URL.")
    return raw


class EmploymentEvidence(serializers.Serializer):
    kind = serializers.CharField(max_length=80)
    role = serializers.CharField(max_length=180, allow_blank=True)
    employer = serializers.CharField(max_length=200, allow_blank=True)
    source = serializers.URLField(max_length=1200, validators=[safe_source])
    excerpt = serializers.CharField(max_length=700)
    start = serializers.RegexField(r"^\d{4}-\d{2}(-\d{2})?$", allow_blank=True)
    end = serializers.RegexField(r"^\d{4}-\d{2}(-\d{2})?$", allow_blank=True)
    captured = serializers.CharField(max_length=48, allow_blank=True)


    def validate(self, data):
        try:
            for field in ("start", "end"):
                value = data[field]
                if value:
                    date.fromisoformat(value + "-01" if len(value) == 7 else value)
            if data["captured"]:
                datetime.fromisoformat(data["captured"])
        except ValueError:
            raise ValidationError("Invalid employment or capture date.")
        if data["end"] and data["start"] and data["end"][:7] < data["start"][:7]:
            raise ValidationError("Employment end precedes the start.")
        if len(data["end"]) == len(data["start"]) and data["end"] < data["start"]:
            raise ValidationError("Employment end precedes the start.")
        return data


class Resolution(serializers.Serializer):
    reason = serializers.CharField(max_length=400)
    events = EmploymentEvidence(many=True, allow_empty=False, max_length=30)


class CorroboratingSource(serializers.Serializer):
    url = serializers.URLField(max_length=1200, validators=[safe_source])
    excerpt = serializers.CharField(max_length=700, allow_blank=True, required=False, default="")
    observed_at = serializers.CharField(max_length=48, allow_blank=True, required=False, default="")


class TitleDiscrepancy(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    employer = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    publishers = serializers.ListField(
        child=serializers.CharField(max_length=120), required=False, default=list, max_length=10
    )
    source = serializers.URLField(max_length=1200, allow_blank=True, required=False, default="", validators=[safe_source])


class PastWorkItem(serializers.Serializer):
    employer = serializers.CharField(max_length=200)
    quote = serializers.CharField(max_length=700, allow_blank=True, required=False, default="")
    start = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    end = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    source = serializers.URLField(max_length=1200, allow_blank=True, required=False, default="")


class EducationLeadItem(serializers.Serializer):
    institution = serializers.CharField(max_length=200)
    quote = serializers.CharField(max_length=700, allow_blank=True, required=False, default="")
    source = serializers.URLField(max_length=1200, allow_blank=True, required=False, default="")


class IdentityAssessment(serializers.Serializer):
    status = serializers.CharField(max_length=64)
    reason = serializers.CharField(max_length=1600, required=False, allow_blank=True)


class FieldAssessment(IdentityAssessment):
    value = serializers.CharField(max_length=1600, required=False, allow_blank=True)
    source_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False, max_length=200)


class FieldAssessments(serializers.Serializer):
    employer = FieldAssessment(required=False)
    designation = FieldAssessment(required=False)
    education = FieldAssessment(required=False)
    previous_employment = FieldAssessment(required=False)


class AgentMeta(serializers.Serializer):
    preview_only = serializers.BooleanField(required=False)
    schema_version = serializers.IntegerField(min_value=1, max_value=2, required=False)
    assessment_version = serializers.CharField(max_length=120, required=False)
    completion_origin = serializers.CharField(max_length=64, required=False)
    finish_accepted = serializers.BooleanField(required=False)
    identity_assessment = IdentityAssessment(required=False)
    field_assessments = FieldAssessments(required=False)
    disagreement_type = serializers.CharField(max_length=80, required=False, allow_blank=True)
    recency_assessment = serializers.CharField(max_length=900, required=False, allow_blank=True)
    unresolved_questions = serializers.ListField(child=serializers.CharField(max_length=900), required=False, max_length=20)
    next_recommended_action = serializers.CharField(max_length=900, required=False, allow_blank=True)
    verification_status = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    review_bucket = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    corroboration_label = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    proposed_employer = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    proposed_title = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    basis = serializers.CharField(max_length=900, allow_blank=True, required=False, default="")
    model = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    tool_calls = serializers.IntegerField(min_value=0, required=False, default=0)
    entries = serializers.IntegerField(min_value=0, required=False, default=0)
    corroborating_sources = CorroboratingSource(many=True, required=False, default=list, max_length=12)
    title_discrepancies = TitleDiscrepancy(many=True, required=False, default=list, max_length=10)
    past_work = PastWorkItem(many=True, required=False, default=list, max_length=12)
    education_leads = EducationLeadItem(many=True, required=False, default=list, max_length=8)


def validate_designation(meta, proposed, firm):
    if meta.get("schema_version", 1) < 2 and not any(
            key in meta for key in ("field_assessments", "identity_assessment", "disagreement_type")):
        return  # legacy import
    fields = meta.get("field_assessments", {})
    employer = fields.get("employer", {})
    role = fields.get("designation", {})
    if (meta.get("identity_assessment", {}).get("status") not in ("confirmed", "probable")
            or meta.get("disagreement_type") in ("internal", "identity", "timeline")
            or meta.get("verification_status") not in ("review", "corroborated")):
        raise ValidationError("Resolve identity and conflicting evidence before proposing a designation.")
    if (not firm or words(employer.get("value", "")) != words(firm)
            or employer.get("status") not in ("supported", "lead", "corroborated")):
        raise ValidationError("Resolve the employer change before proposing a designation.")
    if (role.get("value") != proposed or not role.get("source_ids")
            or role.get("status") not in ("supported", "supported_with_disagreement", "corroborated")):
        raise ValidationError("The designation must match the supported assessment.")
    if role["status"] == "supported_with_disagreement" or meta.get("disagreement_type") == "external" or meta.get("title_discrepancies"):
        if meta["verification_status"] != "review" or employer["status"] != "supported":
            raise ValidationError("Only an employer listing can take precedence over competing titles.")
        if not any(words(d["title"]) != words(proposed) for d in meta.get("title_discrepancies", [])):
            raise ValidationError("Include the competing designation for review.")


class Observation(serializers.Serializer):
    resolution = Resolution(required=False)
    agent_meta = AgentMeta(required=False)
    contact_id = serializers.UUIDField()
    name = serializers.CharField(max_length=250)
    firm = serializers.CharField(max_length=250, allow_blank=True)
    field = serializers.ChoiceField(choices=("designation", "education", "bank", "email", "linkedin_url", "location"))
    proposed = serializers.CharField(allow_blank=True, max_length=800)
    source = serializers.URLField(max_length=1200)
    excerpt = serializers.CharField(max_length=1600)
    observed_at = serializers.DateTimeField()

    def validate(self, data):
        safe_source(data["source"])
        if data["observed_at"] > timezone.now() + timezone.timedelta(minutes=5):
            raise ValidationError("The observation date is in the future.")
        if data.get("resolution"):
            first = data["resolution"]["events"][0]
            if data["field"] not in ("designation", "bank") or data["proposed"]:
                raise ValidationError("Conflicts require manual selection.")
            if first["source"] != data["source"] or first["excerpt"] != data["excerpt"]:
                raise ValidationError("The leading evidence does not match the case.")
            return data
        if data["field"] == "bank":
            if data["proposed"]:
                raise ValidationError("Employer leads require manual selection.")
        elif not data["proposed"] or data["proposed"] not in data["excerpt"]:
            raise ValidationError("Proposed text must occur in the cited passage.")
        if data["field"] == "designation":
            validate_designation(data.get("agent_meta", {}), data["proposed"], data["firm"])
        if data["field"] == "education":
            reason = education_hold(data["proposed"], data["excerpt"])
            if reason:
                raise ValidationError(REASONS[reason])
        if data["field"] == "email":
            data["proposed"] = safe_email(data["proposed"])
        if data["field"] == "linkedin_url":
            data["proposed"] = safe_linkedin_url(data["proposed"])
        return data


FEEDBACK_REASONS = (
    "outdated_title", "incorrect_identity", "incorrect_employer_change", "duplicate_evidence",
    "missing_promotion", "unsupported_education", "insufficient_evidence", "other",
)


class Decision(serializers.Serializer):
    manual_review = serializers.BooleanField(default=False)
    research_field = serializers.ChoiceField(choices=("bank", "designation", "education"), required=False)
    expected_value = serializers.CharField(allow_blank=True, trim_whitespace=False, required=False)
    expected_firm = serializers.CharField(allow_blank=True, trim_whitespace=False, required=False)
    decision = serializers.ChoiceField(choices=("accept", "reject", "correct", "approve_move"))
    correction = serializers.CharField(max_length=800, required=False, allow_blank=True)
    designation = serializers.CharField(max_length=800, required=False, allow_blank=True)
    bank_id = serializers.UUIDField(required=False)
    create_bank_name = serializers.CharField(max_length=250, required=False, allow_blank=True)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)
    feedback_reason = serializers.ChoiceField(choices=FEEDBACK_REASONS, required=False)


class BulkAccept(serializers.Serializer):
    ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=200)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)


def proposal_bucket(item):
    meta = item.agent_meta or {}
    explicit = meta.get("review_bucket")
    if meta.get("preview_only"):
        return "conflict" if explicit == "conflict" else "needs_check"
    if explicit in ("confirmed", "needs_check", "conflict"):
        return explicit
    vstatus = meta.get("verification_status", "")
    dispute = meta.get("disagreement_type", "")
    if vstatus == "conflict" or dispute in ("internal", "identity", "timeline"):
        return "conflict"
    if dispute == "employer_move" or (not item.resolution and vstatus in ("review", "corroborated", "")):
        return "confirmed"
    if item.resolution:
        return "conflict" if vstatus in ("conflict", "") else "needs_check"
    return "needs_check"


def identity(contact):
    return {"name": contact.name or "", "bank": str(contact.bank_id or ""),
            "profile": contact.linkedin_url or ""}


def current(contact, field):
    if field == "bank":
        return (contact.bank.name or "") if contact.bank_id else ""
    return getattr(contact, field) or ""


def admin(user):
    profile = getattr(user, "profile", None)
    if not user.is_active or getattr(profile, "is_disabled", False):
        raise PermissionDenied()
    return user.is_staff or user.is_superuser or getattr(profile, "is_admin", False)


def scoped_contacts(user):
    qs = external_contacts()
    if admin(user):
        return qs
    profile = getattr(user, "profile", None)
    return qs.filter(responsibility__contains=[str(profile.pk)]) if profile else qs.none()


def scoped(user):
    return Proposal.objects.exclude(status=Proposal.Status.UNCHANGED).filter(contact__in=scoped_contacts(user))


def reviewed_employer_change(snapshot, contact, observed_at, item, research):
    decision = Proposal.objects.filter(
        contact_id=contact.pk, field="bank", status=Proposal.Status.CORRECTED,
        reviewed_at__gte=observed_at, reviewer__isnull=False,
    ).order_by("-reviewed_at").first()
    if not decision or decision.identity.get("bank") != snapshot.get("bank"):
        return False
    firm = current(contact, "bank")
    saved_id = decision.agent_meta.get("reviewer_feedback", {}).get("saved_bank_id")
    if saved_id:
        if saved_id != str(contact.bank_id):
            return False
    elif not firm or decision.saved != firm or Bank.objects.filter(name__iexact=firm).count() != 1:
        # Older decisions only recorded a display name. Never infer an ambiguous ID.
        return False

    if research is not None:
        return words(research.findings.get("employer") or "") == words(firm)
    if item is None or item.field == "bank":
        return False
    if item.field in ("education", "linkedin_url"):
        return True
    employer = item.agent_meta.get("proposed_employer")
    if employer:
        return words(employer) == words(firm)
    # The pane deduplicates identical titles across field proposals and runs.
    # Use the run that actually supplied the reviewed employer, not another run.
    run_id = decision.agent_meta.get("research_id")
    if item.field != "designation" or not item.proposed or not run_id:
        return False
    run = DirectoryResearchResult.objects.filter(pk=run_id, contact_id=contact.pk).first()
    return bool(run and words(run.findings.get("employer") or "") == words(firm)
                and run.findings.get("title") == item.proposed)


def identity_conflict(snapshot, contact, observed_at, *, item=None, research=None):
    now = identity(contact)
    if snapshot == now:
        return ""
    if snapshot.get("name") != now["name"]:
        return "The contact name changed. Verify the person's identity before using this evidence."
    if snapshot.get("bank") != now["bank"] and not reviewed_employer_change(
            snapshot, contact, observed_at, item, research):
        return "The employer changed. This suggestion could not be linked to the current firm."
    if snapshot.get("profile") == now["profile"] and snapshot.keys() == now.keys():
        return ""
    # A reviewer can confirm LinkedIn while other fields from the same import
    # are still pending. Only trust an audited transition, never an unrelated edit.
    if (snapshot.keys() == now.keys() and Proposal.objects.filter(
            contact_id=contact.pk, field="linkedin_url",
            status__in=(Proposal.Status.ACCEPTED, Proposal.Status.CORRECTED),
            reviewed_at__gte=observed_at, reviewer__isnull=False,
            original=snapshot["profile"], saved=now["profile"]).exists()):
        return ""
    return "The LinkedIn profile changed outside this review. Verify the person's identity."


def stale_reason(item, contact):
    if item.original != current(contact, item.field):
        return "This field has already changed. Compare the current value with the suggestion before dismissing it."
    return identity_conflict(item.identity, contact, item.observed_at, item=item)


def serialize(item):
    person = item.contact
    conflict = stale_reason(item, person)
    return dict(id=item.pk, contact_id=person.pk, name=person.name, firm=current(person, "bank"),
                designation=current(person, "designation"),
                field=item.field, resolution=item.resolution, agent_meta=item.agent_meta or {}, original=item.original, proposed=item.proposed, saved=item.saved,
                status=item.status, source=item.source, excerpt=item.excerpt, observed_at=item.observed_at,
                note=item.note, reviewed_at=item.reviewed_at,
                reviewer=item.reviewer.get_username() if item.reviewer else "",
                current=current(person, item.field),
                stale=bool(conflict), stale_reason=conflict)


def evidence_key(resolution):
    # Reordering, recapturing or rewording the prompt does not change the evidence.
    return {tuple(e.get(k, "") for k in ("kind", "source", "role", "employer", "start", "end", "excerpt"))
            for e in resolution.get("events", [])}


def supporting_key(meta):
    # Model wording and capture dates can change without a change in the evidence.
    return (
        frozenset((s["url"], s.get("excerpt", "")) for s in meta.get("corroborating_sources", [])),
        frozenset((s["title"], s.get("employer"), s.get("source"), tuple(sorted(s.get("publishers", []))))
                  for s in meta.get("title_discrepancies", [])),
    )


@transaction.atomic
def stage(observations, user):
    counts = dict(created=0, skipped=0, unmatched=0)
    contacts = {c.pk: c for c in external_contacts().select_for_update().filter(
        pk__in=[o["contact_id"] for o in observations]).order_by("pk")}
    for data in sorted(observations, key=lambda entry: entry["observed_at"], reverse=True):
        c = contacts.get(data["contact_id"])
        if not c or words(c.name or "") != words(data["name"]) or words(current(c, "bank")) != words(data["firm"]):
            counts["unmatched"] += 1
            continue
        field = data["field"]
        previous = Proposal.objects.filter(contact=c, field=field).exclude(agent_meta__has_key="research_id")
        latest = previous.order_by("-observed_at").first()
        if latest and (latest.seen_through or latest.observed_at) >= data["observed_at"]:
            counts["skipped"] += 1
            continue
        original = current(c, field)
        pending = previous.filter(status=Proposal.Status.PENDING)
        # Even a repeat or a no-op must advance the field's observation time.
        # Contact locks above serialize imports and review decisions.
        resolution = data.get("resolution", {})
        agent_meta = data.get("agent_meta", {})
        # A later full run must replace a preview, even for identical evidence.
        if latest and latest.agent_meta.get("preview_only") and not agent_meta.get("preview_only"):
            pending.update(status=Proposal.Status.SUPERSEDED)
            latest = None
        if (resolution and latest and latest.resolution and latest.identity == identity(c)
                and latest.status in (Proposal.Status.PENDING, Proposal.Status.CORRECTED, Proposal.Status.REJECTED)
                and original == (latest.original if latest.status == Proposal.Status.PENDING else latest.saved)
                and evidence_key(resolution) == evidence_key(latest.resolution)):
            update_fields = ["seen_through"]
            latest.seen_through = data["observed_at"]
            if (agent_meta and latest.status == Proposal.Status.PENDING and
                    agent_meta.get("schema_version", 1) >= latest.agent_meta.get("schema_version", 1)):
                latest.agent_meta = agent_meta
                update_fields.append("agent_meta")
            latest.save(update_fields=update_fields)
            counts["skipped"] += 1
            continue
        if (not resolution and latest and not latest.resolution and latest.identity == identity(c)
                and latest.status in (Proposal.Status.CORRECTED, Proposal.Status.REJECTED, Proposal.Status.ACCEPTED)
                and latest.saved == original and latest.source == data["source"]
                and latest.excerpt == data["excerpt"] and latest.proposed == data["proposed"]
                and supporting_key(latest.agent_meta) == supporting_key(agent_meta)):
            latest.seen_through = data["observed_at"]
            latest.save(update_fields=["seen_through"])
            counts["skipped"] += 1
            continue
        disputed = field == "designation" and agent_meta.get("title_discrepancies")
        unchanged = not resolution and field != "bank" and original.strip() == data["proposed"] and not disputed
        status = Proposal.Status.UNCHANGED if unchanged else Proposal.Status.PENDING
        repeat = previous.filter(status=status, resolution=resolution, proposed=data["proposed"], source=data["source"],
                                 original=original, identity=identity(c), excerpt=data["excerpt"])
        if repeat.exists() and (not latest or supporting_key(latest.agent_meta) == supporting_key(agent_meta)):
            updates = {"observed_at": data["observed_at"], "imported_by": user}
            if agent_meta and (not latest or agent_meta.get("schema_version", 1) >= latest.agent_meta.get("schema_version", 1)):
                updates["agent_meta"] = agent_meta
            repeat.update(**updates)
            if unchanged:
                pending.update(status=Proposal.Status.SUPERSEDED)
            counts["skipped"] += 1
            continue
        pending.update(status=Proposal.Status.SUPERSEDED)
        Proposal.objects.create(contact=c, resolution=resolution, agent_meta=agent_meta, identity=identity(c), original=original,
                                imported_by=user, status=status,
                                **{k:data[k] for k in ("field","source","excerpt","observed_at","proposed")})
        if unchanged:
            counts["skipped"] += 1
            continue
        counts["created"] += 1
    return counts


def research_fields(row):
    findings = row.findings
    if findings.get("status") == "incomplete":
        return {}
    fields = {"designation": findings.get("title"), "bank": findings.get("employer"),
              "education": "; ".join(findings.get("education") or [])}
    return {field: value for field, value in fields.items()
            if value and value.strip().casefold() not in ("unknown", "n/a", "not found", "none")
            and value.strip().casefold() != current(row.contact, field).strip().casefold()}


def research_proposal(row, field, value):
    sources = row.findings.get("sources", [])
    source = next((s for s in sources if value.casefold() in s["quote"].casefold()), {})
    meta = dict(preview_only=True, model=row.model, research_id=str(row.pk),
                proposed_employer=row.findings.get("employer") or "",
                unresolved_questions=row.findings.get("flags", []),
                corroborating_sources=[dict(url=s["url"], excerpt=s["quote"]) for s in sources if s != source])
    return Proposal(contact=row.contact, field=field, original=current(row.contact, field),
                    identity=row.identity, proposed=value, agent_meta=meta, observed_at=row.observed_at,
                    source=source.get("url", ""), excerpt=source.get("quote", ""), status=Proposal.Status.PENDING)


def research_suggestions(user, contact_id):
    row = DirectoryResearchResult.objects.filter(
        contact__in=scoped_contacts(user), contact_id=contact_id).select_related("contact__bank").first()
    if not row:
        return []
    prior = Proposal.objects.filter(contact_id=contact_id).filter(
        Q(status=Proposal.Status.PENDING) | Q(reviewed_at__gte=row.observed_at)
        | Q(agent_meta__research_id=str(row.pk)))
    reviewed = set()
    fields = research_fields(row)
    for proposal in prior:
        meta = proposal.agent_meta
        value = proposal.proposed or (meta.get("proposed_employer") if proposal.field == "bank"
                                      else meta.get("proposed_title"))
        if meta.get("research_id") == str(row.pk) or (value and value == fields.get(proposal.field)):
            reviewed.add(proposal.field)
    return [{**serialize(research_proposal(row, field, value)), "id": f"{row.pk}-{field}"}
            for field, value in fields.items() if field not in reviewed]


class DirectoryReviewViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["get"])
    def research(self, request):
        qs = DirectoryResearchResult.objects.filter(contact__in=scoped_contacts(request.user))
        params = request.query_params
        if params.get("contact_id"):
            qs = qs.filter(contact_id=serializers.UUIDField().run_validation(params["contact_id"]))
        term = params.get("q", "").strip()
        if term:
            qs = qs.filter(Q(contact__name__icontains=term) | Q(contact__bank__name__icontains=term)
                           | Q(model__icontains=term) | Q(run_id__icontains=term))
        start = serializers.IntegerField(min_value=0).run_validation(params.get("offset", 0))
        rows = qs.select_related("contact__bank")[start:start + 40]
        return Response({"count": qs.count(), "results": [
            dict(id=row.pk, run_id=row.run_id, model=row.model, observed_at=row.observed_at,
                 contact_id=row.contact_id, name=row.contact.name, firm=current(row.contact, "bank"),
                 designation=current(row.contact, "designation"), stale=bool(identity_conflict(row.identity, row.contact, row.observed_at, research=row)),
                 findings=row.findings) for row in rows
        ]})

    def list(self, request):
        qs = scoped(request.user)
        if request.query_params.get("contact_id"):
            contact_id = serializers.UUIDField().run_validation(request.query_params["contact_id"])
            qs = qs.filter(contact_id=contact_id)
        pending = qs.filter(status=Proposal.Status.PENDING)
        bucket_counts = {"confirmed": 0, "needs_check": 0, "conflict": 0}
        # Older clients show previews alongside actionable rows. The split
        # queue keeps evidence quality independent from permission to decide.
        split = request.query_params.get("split_previews") == "1"
        if split:
            bucket_counts["preview"] = 0

        def queue_bucket(row):
            if split and (row.agent_meta or {}).get("preview_only"):
                return "preview"
            return proposal_bucket(row)

        pending_items = list(pending.select_related("contact__bank", "reviewer"))
        for row in pending_items:
            bucket_counts[queue_bucket(row)] += 1
        history = request.query_params.get("history") == "1"
        selected = qs.exclude(status=Proposal.Status.PENDING).order_by("-reviewed_at", "-created_at") if history else pending
        if request.query_params.get("resolution") == "1":
            selected = selected.exclude(resolution={})
        bucket = request.query_params.get("bucket", "").strip()
        disagreement = request.query_params.get("disagreement_type", "").strip()
        term = request.query_params.get("q", "").strip()
        if term:
            match = Q(contact__name__icontains=term) | Q(contact__bank__name__icontains=term)
            if split and bucket == "preview":
                match |= Q(agent_meta__model__icontains=term)
            selected = selected.filter(match)
        try:
            start = max(0, int(request.query_params.get("offset", 0)))
        except ValueError:
            raise ValidationError("Invalid offset")
        if bucket in bucket_counts or disagreement:
            rows = list(selected.select_related("contact__bank", "reviewer"))
            if bucket in bucket_counts:
                rows = [r for r in rows if queue_bucket(r) == bucket]
            if disagreement:
                rows = [r for r in rows if (r.agent_meta or {}).get("disagreement_type", "") == disagreement]
            total = len(rows)
            page_rows = rows[start:start+40]
        else:
            total = selected.count()
            page_rows = list(selected.select_related("contact__bank", "reviewer")[start:start+40])
        suggestions = []
        if request.query_params.get("contact_id") and request.query_params.get("pane") == "1" and not history and not start:
            suggestions = research_suggestions(request.user, contact_id)
        return Response(dict(
            suggestions=suggestions,
            can_import=admin(request.user),
            pending=pending.count(),
            resolutions=pending.exclude(resolution={}).count(),
            buckets=bucket_counts,
            count=total,
            results=[{**serialize(x), "review_bucket": proposal_bucket(x)} for x in page_rows],
        ))

    def create(self, request):
        if not admin(request.user):
            raise PermissionDenied()
        batch = Observation(data=request.data, many=True, allow_empty=False, max_length=5000)
        batch.is_valid(raise_exception=True)
        return Response(stage(batch.validated_data, request.user), status=201)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def decide(self, request, pk=None):
        serializer = Decision(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data.get("research_field"):
            return self._review_research(request.user, pk, data)
        candidate = scoped(request.user).filter(pk=pk).first()
        if not candidate:
            return Response({"detail":"Proposal unavailable."}, status=404)
        contact = Contact.objects.select_for_update().get(pk=candidate.contact_id)
        item = scoped(request.user).select_for_update(of=("self",)).filter(pk=pk).first()
        if not item:
            raise PermissionDenied()
        if item.status != Proposal.Status.PENDING:
            return Response({"detail":"Already reviewed. Refresh the queue."}, status=409)
        return self._apply(request.user, contact, item, data)

    def _review_research(self, user, pk, data):
        rows = DirectoryResearchResult.objects.filter(contact__in=scoped_contacts(user))
        candidate = rows.filter(pk=pk).first()
        if not candidate:
            return Response({"detail": "Research unavailable."}, status=404)
        contact = Contact.objects.select_for_update().get(pk=candidate.contact_id)
        row = rows.filter(contact=contact).first()
        field = data["research_field"]
        if not row or row.pk != candidate.pk:
            return Response({"detail": "Research changed. Refresh the contact."}, status=409)
        row.contact = contact
        value = research_fields(row).get(field)
        if (not value or data.get("expected_value") != current(contact, field)
                or data.get("expected_firm") != current(contact, "bank")
                or Proposal.objects.filter(contact=contact, field=field, agent_meta__research_id=str(pk)).exists()):
            return Response({"detail": "Field changed or already reviewed. Refresh the contact."}, status=409)
        item = research_proposal(row, field, value)
        item.agent_meta["research_observed_at"] = row.observed_at.isoformat()
        return self._apply(user, contact, item, data)

    def _apply(self, user, contact, item, data):
        if item.agent_meta.get("preview_only") and not data["manual_review"]:
            return Response({"detail": "Pilot evidence requires an individual review."}, status=409)
        decision = data["decision"]
        field = item.field
        if item.resolution and decision == "accept":
            raise ValidationError("Select a confirmed value or keep the current record.")
        if decision != "reject":
            conflict = stale_reason(item, contact)
            if conflict:
                return Response({"detail": conflict}, status=409)
            if field == "designation" and decision == "accept":
                validate_designation(item.agent_meta, item.proposed, current(contact, "bank"))
            if field == "bank":
                if decision not in ("correct", "approve_move"):
                    raise ValidationError("Select the confirmed employer.")
                bank = None
                if data.get("bank_id"):
                    bank = Bank.objects.filter(pk=data["bank_id"]).first()
                elif (data.get("create_bank_name") or "").strip():
                    bank_name = data["create_bank_name"].strip()
                    bank = Bank.objects.filter(name__iexact=bank_name).first() or Bank.objects.create(name=bank_name)
                if not bank or bank.pk == contact.bank_id:
                    raise ValidationError("Choose a different existing or new employer.")
                contact.bank = bank
                update_fields = ["bank"]
                new_title = (data.get("designation") or "").strip()
                if new_title:
                    contact.designation = new_title
                    update_fields.append("designation")
                contact.save(update_fields=update_fields)
            else:
                if decision == "approve_move":
                    raise ValidationError("Move approval only applies to employer proposals.")
                value = item.proposed if decision == "accept" else (data.get("correction") or "").strip()
                confirm = decision == "accept" and field == "designation" and item.agent_meta.get("title_discrepancies")
                if not value or (value == item.original and not confirm) or (decision == "correct" and value == item.proposed):
                    raise ValidationError("Provide a different replacement value.")
                if field == "education":
                    reason = education_hold(value, item.excerpt if decision == "accept" else None)
                    if reason:
                        raise ValidationError(REASONS[reason])
                elif field == "email":
                    value = safe_email(value)
                elif field == "linkedin_url":
                    value = safe_linkedin_url(value)
                setattr(contact, field, value)
                # Preserve historical deal institutions when the person moves.
                if current(contact, field) != item.original:
                    contact.save(update_fields=[field])
        item.status = {"accept":"ACCEPTED", "reject":"REJECTED", "correct":"CORRECTED", "approve_move":"CORRECTED"}[decision]
        if field == "bank" and decision in ("correct", "approve_move") and (data.get("designation") or "").strip():
            item.saved = f"{current(contact, 'bank')} · {contact.designation}"
        else:
            item.saved = current(contact, field)
        item.reviewer = user
        item.note = data.get("note","")
        # This key is deliberately absent from AgentMeta, so imports cannot forge feedback.
        item.agent_meta = {**item.agent_meta, "reviewer_feedback": {
            "decision": decision,
            **({"saved_bank_id": str(contact.bank_id)} if field == "bank" and decision != "reject" else {}),
            **({"manual_review": True} if data["manual_review"] else {}),
            "field": field,
            "reason": data.get("feedback_reason", ""),
        }}
        item.reviewed_at = timezone.now()
        if item._state.adding:
            item.observed_at = item.reviewed_at
        item.save()
        return Response({**serialize(item), "review_bucket": proposal_bucket(item)})

    @action(detail=False, methods=["post"], url_path="bulk-accept")
    @transaction.atomic
    def bulk_accept(self, request):
        serializer = BulkAccept(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = serializer.validated_data.get("note", "")
        accepted = 0
        skipped = 0
        errors = []
        for pk in serializer.validated_data["ids"]:
            item = scoped(request.user).select_for_update(of=("self",)).filter(pk=pk).first()
            if not item or item.status != Proposal.Status.PENDING or item.resolution or item.field in ("bank", "email", "linkedin_url"):
                skipped += 1
                continue
            contact = Contact.objects.select_for_update().get(pk=item.contact_id)
            if stale_reason(item, contact):
                skipped += 1
                errors.append({"id": str(pk), "reason": "Contact changed."})
                continue
            meta = item.agent_meta or {}
            if (proposal_bucket(item) != "confirmed" or meta.get("disagreement_type")
                    or meta.get("title_discrepancies") or meta.get("finish_accepted") is False
                    or meta.get("completion_origin") == "verifier_fallback"
                    or meta.get("verification_status") == "corroborated"):

                skipped += 1
                errors.append({"id": str(pk), "reason": "Only confirmed proposals support bulk accept."})
                continue
            try:
                if item.field == "designation":
                    validate_designation(item.agent_meta, item.proposed, current(contact, "bank"))
                elif item.field == "education":
                    reason = education_hold(item.proposed, item.excerpt)
                    if reason:
                        raise ValidationError(REASONS[reason])
            except ValidationError as exc:
                skipped += 1
                errors.append({"id": str(pk), "reason": str(exc)})
                continue
            if item.proposed and item.proposed != item.original:
                setattr(contact, item.field, item.proposed)
                contact.save(update_fields=[item.field])
            item.status = Proposal.Status.ACCEPTED
            item.saved = current(contact, item.field)
            item.reviewer = request.user
            item.note = note
            item.agent_meta = {**item.agent_meta, "reviewer_feedback": {
                "decision": "accept",
                "field": item.field,
                "reason": "",
            }}
            item.reviewed_at = timezone.now()
            item.save()
            accepted += 1
        return Response({"accepted": accepted, "skipped": skipped, "errors": errors})
