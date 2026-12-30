"""Review-only staging. No import operation may edit a contact."""
from datetime import date, datetime
from urllib.parse import urlsplit

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from banks.models import Bank
from .models import Contact, DirectoryProposal as Proposal
from .services.education_evidence import education_hold, REASONS
from contacts.services.external_directory import external_contacts
from .services.profile_discovery import words


def safe_source(value):
    url = urlsplit(value)
    if url.scheme != "https" or url.username is not None or url.port is not None:
        raise ValidationError("Use a public HTTPS source.")
    return value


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
    source = serializers.URLField(max_length=1200, allow_blank=True, required=False, default="")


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


class AgentMeta(serializers.Serializer):
    verification_status = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    basis = serializers.CharField(max_length=900, allow_blank=True, required=False, default="")
    model = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    tool_calls = serializers.IntegerField(min_value=0, required=False, default=0)
    entries = serializers.IntegerField(min_value=0, required=False, default=0)
    corroborating_sources = CorroboratingSource(many=True, required=False, default=list, max_length=12)
    title_discrepancies = TitleDiscrepancy(many=True, required=False, default=list, max_length=10)
    past_work = PastWorkItem(many=True, required=False, default=list, max_length=12)
    education_leads = EducationLeadItem(many=True, required=False, default=list, max_length=8)


class Observation(serializers.Serializer):
    resolution = Resolution(required=False)
    agent_meta = AgentMeta(required=False)
    contact_id = serializers.UUIDField()
    name = serializers.CharField(max_length=250)
    firm = serializers.CharField(max_length=250, allow_blank=True)
    field = serializers.ChoiceField(choices=("designation", "education", "bank"))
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
        if data["field"] == "education":
            reason = education_hold(data["proposed"], data["excerpt"])
            if reason:
                raise ValidationError(REASONS[reason])
        return data


class Decision(serializers.Serializer):
    decision = serializers.ChoiceField(choices=("accept", "reject", "correct"))
    correction = serializers.CharField(max_length=800, required=False)
    bank_id = serializers.UUIDField(required=False)
    note = serializers.CharField(max_length=800, required=False, allow_blank=True)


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


def scoped(user):
    qs = Proposal.objects.exclude(status=Proposal.Status.UNCHANGED).filter(contact__in=external_contacts())
    if admin(user):
        return qs
    profile = getattr(user, "profile", None)
    return qs.filter(contact__responsibility__contains=[str(profile.pk)]) if profile else qs.none()


def serialize(item):
    person = item.contact
    return dict(id=item.pk, contact_id=person.pk, name=person.name, firm=current(person, "bank"),
                designation=current(person, "designation"),
                field=item.field, resolution=item.resolution, agent_meta=item.agent_meta or {}, original=item.original, proposed=item.proposed, saved=item.saved,
                status=item.status, source=item.source, excerpt=item.excerpt, observed_at=item.observed_at,
                note=item.note, reviewed_at=item.reviewed_at,
                reviewer=item.reviewer.get_username() if item.reviewer else "",
                current=current(person, item.field),
                stale=item.identity != identity(person) or item.original != current(person, item.field))


def evidence_key(resolution):
    # Reordering, recapturing or rewording the prompt does not change the evidence.
    return {tuple(e.get(k, "") for k in ("kind", "source", "role", "employer", "start", "end", "excerpt"))
            for e in resolution.get("events", [])}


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
        previous = Proposal.objects.filter(contact=c, field=field)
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
        if (resolution and latest and latest.resolution and latest.identity == identity(c)
                and latest.status in (Proposal.Status.PENDING, Proposal.Status.CORRECTED, Proposal.Status.REJECTED)
                and original == (latest.original if latest.status == Proposal.Status.PENDING else latest.saved)
                and evidence_key(resolution) == evidence_key(latest.resolution)):
            update_fields = ["seen_through"]
            latest.seen_through = data["observed_at"]
            if agent_meta and not latest.agent_meta:
                latest.agent_meta = agent_meta
                update_fields.append("agent_meta")
            latest.save(update_fields=update_fields)
            counts["skipped"] += 1
            continue
        unchanged = not resolution and field != "bank" and original.strip() == data["proposed"]
        status = Proposal.Status.UNCHANGED if unchanged else Proposal.Status.PENDING
        repeat = previous.filter(status=status, resolution=resolution, proposed=data["proposed"], source=data["source"],
                                 original=original, identity=identity(c), excerpt=data["excerpt"])
        if repeat.exists():
            updates = {"observed_at": data["observed_at"], "imported_by": user}
            if agent_meta:
                repeat.filter(agent_meta={}).update(agent_meta=agent_meta)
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


class DirectoryReviewViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    def list(self, request):
        qs = scoped(request.user)
        if request.query_params.get("contact_id"):
            contact_id = serializers.UUIDField().run_validation(request.query_params["contact_id"])
            qs = qs.filter(contact_id=contact_id)
        pending = qs.filter(status=Proposal.Status.PENDING)
        history = request.query_params.get("history") == "1"
        selected = qs.exclude(status=Proposal.Status.PENDING).order_by("-reviewed_at", "-created_at") if history else pending
        if request.query_params.get("resolution") == "1":
            selected = selected.exclude(resolution={})
        term = request.query_params.get("q", "").strip()
        if term:
            selected = selected.filter(Q(contact__name__icontains=term) | Q(contact__bank__name__icontains=term))
        try:
            start = max(0, int(request.query_params.get("offset", 0)))
        except ValueError:
            raise ValidationError("Invalid offset")
        return Response(dict(can_import=admin(request.user), pending=pending.count(), resolutions=pending.exclude(resolution={}).count(), count=selected.count(),
                             results=[serialize(x) for x in selected.select_related("contact__bank","reviewer")[start:start+40]]))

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
        candidate = scoped(request.user).filter(pk=pk).first()
        if not candidate:
            return Response({"detail":"Proposal unavailable."}, status=404)
        contact = Contact.objects.select_for_update().get(pk=candidate.contact_id)
        item = scoped(request.user).select_for_update(of=("self",)).filter(pk=pk).first()
        if not item:
            raise PermissionDenied()
        if item.status != Proposal.Status.PENDING:
            return Response({"detail":"Already reviewed. Refresh the queue."}, status=409)
        decision = data["decision"]
        field = item.field
        if item.resolution and decision == "accept":
            raise ValidationError("Select a confirmed value or keep the current record.")
        if decision != "reject":
            if item.identity != identity(contact) or item.original != current(contact, field):
                return Response({"detail":"Contact changed. Reject this proposal and refresh the research."},status=409)
            if field == "bank":
                if decision != "correct" or not data.get("bank_id"):
                    raise ValidationError("Select the confirmed employer.")
                bank = Bank.objects.filter(pk=data["bank_id"]).first()
                if not bank or bank.pk == contact.bank_id:
                    raise ValidationError("Choose a different existing employer.")
                contact.bank = bank
            else:
                value = item.proposed if decision == "accept" else data.get("correction")
                if not value or value == item.original or (decision == "correct" and value == item.proposed):
                    raise ValidationError("Provide a different replacement value.")
                if field == "education":
                    reason = education_hold(value, item.excerpt if decision == "accept" else None)
                    if reason:
                        raise ValidationError(REASONS[reason])
                setattr(contact, field, value)
            # Preserve historical deal institutions when the person moves.
            contact.save(update_fields=[field])
        item.status = {"accept":"ACCEPTED", "reject":"REJECTED", "correct":"CORRECTED"}[decision]
        item.saved = current(contact, field)
        item.reviewer = request.user
        item.note = data.get("note","")
        item.reviewed_at = timezone.now()
        item.save()
        return Response(serialize(item))
