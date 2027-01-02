from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.db.models import Q

from banks.models import Bank
from contacts.models import Contact
from contacts.services.external_directory import (
    MALFORMED_INTERNAL_EMAILS,
    is_placeholder_contact_name,
    sanitize_contact_email,
)
from deals.models import Deal, DealFieldProvenance
from deals.services.field_provenance import record_deal_field_changes


BANK_PLACEHOLDERS = (
    "evidence unavailable",
    "external diligence",
    "not available",
    "unknown",
)

MALFORMED_INTERNAL_REMAPS = (
    # (match_name_ci, match_email_ci, target_email_ci)
    (None, "amanish_agrawal_india-alt_com", "naman.nolkha@india-alt.com"),
    ("naman nolka", "naman nolkha", "naman.nolkha@india-alt.com"),
    ("harish r", "not available", "harish.r@india-alt.com"),
)


def placeholder_query(field):
    query = Q()
    for value in BANK_PLACEHOLDERS:
        query |= Q(**{f"{field}__icontains": value})
    return query


def _replace_or_remove_in_other_contacts(deal, old_id, new_id=None):
    old_str = str(old_id)
    current = list(deal.other_contacts or [])
    if old_str not in current:
        return False
    updated = []
    for item in current:
        if item == old_str:
            if new_id is not None:
                new_str = str(new_id)
                if new_str != str(deal.primary_contact_id) and new_str not in updated:
                    updated.append(new_str)
            continue
        if item not in updated:
            updated.append(item)
    deal.other_contacts = updated
    deal.save(update_fields=["other_contacts"])
    return True


def _non_deal_fk_count(contact, existing_tables=None):
    """Count non-deal foreign key rows pointing to this contact."""
    total = 0
    for rel in contact._meta.related_objects:
        if rel.related_model is Deal:
            continue
        if rel.field.model is Deal and rel.field.name == "additional_contacts":
            continue
        if existing_tables is not None and rel.related_model._meta.db_table not in existing_tables:
            continue
        field = rel.field
        try:
            with transaction.atomic():
                total += rel.related_model._default_manager.filter(**{field.name: contact.pk}).count()
        except Exception:
            continue
    return total


class Command(BaseCommand):
    help = (
        "Clean up placeholder contacts, polluted non-email strings, and malformed internal "
        "contact rows. Runs in dry-run mode unless --apply is passed."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument(
            "--include-banks",
            action="store_true",
            help="Also unlink and delete placeholder banks (disabled by default).",
        )
        parser.add_argument(
            "--exclude-generic-teams",
            action="store_true",
            help="Keep generic firm/team rows (e.g. Elara Capital Deal Team).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        apply_changes = options["apply"]
        include_generic_teams = not options["exclude_generic_teams"]
        include_banks = options["include_banks"]

        existing_tables = set(connection.introspection.table_names())
        all_contacts = list(
            Contact.objects.select_related("bank")
            .only("id", "name", "email", "bank_id", "bank__name")
            .order_by("name", "email", "id")
        )
        by_email = {
            (c.email or "").strip().casefold(): c
            for c in all_contacts
            if sanitize_contact_email(c.email)
        }

        # 1. Malformed internal rows -> remap to valid internal contact (or delete if 0 deals)
        malformed_plan = []
        handled_ids = set()
        for match_name, match_email, target_email in MALFORMED_INTERNAL_REMAPS:
            target = by_email.get(target_email.casefold())
            for c in all_contacts:
                if c.pk in handled_ids:
                    continue
                c_name = (c.name or "").strip().casefold()
                c_email = (c.email or "").strip().casefold()
                if match_email and c_email != match_email:
                    continue
                if match_name and c_name != match_name:
                    continue
                if not match_name and not match_email:
                    continue
                prim_deals = list(Deal.objects.filter(primary_contact=c).only("id", "title", "primary_contact_id", "other_contacts"))
                add_deals = list(Deal.objects.filter(additional_contacts=c).only("id", "title", "primary_contact_id", "other_contacts"))
                malformed_plan.append((c, target, prim_deals, add_deals))
                handled_ids.add(c.pk)

        # 2. Pure placeholder contact rows -> unlink and delete (skip rows with non-deal FKs)
        placeholder_plan = []
        skipped_placeholder_fks = []
        # 3. Real people with polluted email text -> keep row, clear email to None
        email_sanitize_plan = []

        for c in all_contacts:
            if c.pk in handled_ids:
                continue
            raw_email = (c.email or "").strip()
            if is_placeholder_contact_name(c.name, include_generic_teams=include_generic_teams):
                fk_count = _non_deal_fk_count(c, existing_tables)
                prim_deals = list(Deal.objects.filter(primary_contact=c).only("id", "title", "primary_contact_id", "other_contacts"))
                add_deals = list(Deal.objects.filter(additional_contacts=c).only("id", "title", "primary_contact_id", "other_contacts"))
                if fk_count > 0:
                    skipped_placeholder_fks.append((c, fk_count, len(prim_deals), len(add_deals)))
                else:
                    placeholder_plan.append((c, prim_deals, add_deals))
                continue

            if raw_email and sanitize_contact_email(raw_email) is None:
                if raw_email.casefold() in MALFORMED_INTERNAL_EMAILS:
                    continue
                email_sanitize_plan.append(c)

        # Placeholder raw primary_contact_name values on Deal
        raw_name_deals = []
        for deal in Deal.objects.exclude(primary_contact_name__isnull=True).exclude(primary_contact_name="").only("id", "title", "primary_contact_name"):
            if is_placeholder_contact_name(
                deal.primary_contact_name,
                include_generic_teams=include_generic_teams,
            ):
                raw_name_deals.append(deal)

        # Optional bank cleanup
        bank_ids = []
        bank_deals = []
        placeholder_banks = Bank.objects.none()
        if include_banks:
            placeholder_banks = Bank.objects.filter(placeholder_query("name")).distinct()
            bank_ids = list(placeholder_banks.values_list("id", flat=True))
            bank_deals = list(Deal.objects.filter(bank_id__in=bank_ids))

        # Apply or preview
        remapped_primary = 0
        remapped_add = 0
        deleted_malformed = 0
        cleared_primary = 0
        cleared_add = 0
        cleaned_other_contacts = 0
        deleted_placeholders = 0
        sanitized_emails = 0

        for c, target, prim_deals, add_deals in malformed_plan:
            if not prim_deals and not add_deals and _non_deal_fk_count(c, existing_tables) == 0:
                self.stdout.write(
                    f"MALFORMED DELETE: {c.name!r} <{c.email!r}> (id={c.pk}) deals=0"
                )
                if apply_changes:
                    c.delete()
                deleted_malformed += 1
                continue

            if target is None:
                self.stdout.write(
                    f"MALFORMED SKIP (missing target): {c.name!r} <{c.email!r}> (id={c.pk})"
                )
                continue

            self.stdout.write(
                f"MALFORMED REMAP: {c.name!r} <{c.email!r}> -> {target.email} "
                f"(primary={len(prim_deals)}, additional={len(add_deals)})"
            )
            remapped_primary += len(prim_deals)
            remapped_add += len(add_deals)
            if apply_changes:
                for deal in prim_deals:
                    previous = deal.primary_contact
                    deal.primary_contact = target
                    deal.save(update_fields=["primary_contact"])
                    record_deal_field_changes(
                        deal,
                        {"primary_contact": (previous, target)},
                        source_type=DealFieldProvenance.SourceType.HUMAN,
                        source_id="cleanup:malformed-internal-contact",
                    )
                for deal in add_deals:
                    deal.additional_contacts.remove(c)
                    if deal.primary_contact_id != target.pk:
                        deal.additional_contacts.add(target)
                    if _replace_or_remove_in_other_contacts(deal, c.pk, target.pk):
                        cleaned_other_contacts += 1
                for deal in Deal.objects.filter(other_contacts__contains=[str(c.pk)]):
                    if _replace_or_remove_in_other_contacts(deal, c.pk, target.pk):
                        cleaned_other_contacts += 1
                if _non_deal_fk_count(c, existing_tables) == 0:
                    c.delete()
                    deleted_malformed += 1
            elif _non_deal_fk_count(c, existing_tables) == 0:
                deleted_malformed += 1

        for c, prim_deals, add_deals in placeholder_plan:
            self.stdout.write(
                f"PLACEHOLDER DELETE: {c.name!r} <{c.email!r}> bank={c.bank.name if c.bank else None!r} "
                f"(primary={len(prim_deals)}, additional={len(add_deals)})"
            )
            cleared_primary += len(prim_deals)
            cleared_add += len(add_deals)
            deleted_placeholders += 1
            if apply_changes:
                for deal in prim_deals:
                    previous = deal.primary_contact
                    deal.primary_contact = None
                    deal.save(update_fields=["primary_contact"])
                    record_deal_field_changes(
                        deal,
                        {"primary_contact": (previous, None)},
                        source_type=DealFieldProvenance.SourceType.HUMAN,
                        source_id="cleanup:placeholder-contact",
                    )
                for deal in add_deals:
                    deal.additional_contacts.remove(c)
                    if _replace_or_remove_in_other_contacts(deal, c.pk):
                        cleaned_other_contacts += 1
                for deal in Deal.objects.filter(other_contacts__contains=[str(c.pk)]):
                    if _replace_or_remove_in_other_contacts(deal, c.pk):
                        cleaned_other_contacts += 1
                c.delete()

        for c, fk_count, prim_n, add_n in skipped_placeholder_fks:
            self.stdout.write(
                f"PLACEHOLDER SKIP (non-deal FKs={fk_count}): {c.name!r} <{c.email!r}> "
                f"(primary={prim_n}, additional={add_n})"
            )

        for c in email_sanitize_plan:
            self.stdout.write(
                f"SANITIZE EMAIL: {c.name!r} <{c.email!r}> -> None (id={c.pk})"
            )
            sanitized_emails += 1
            if apply_changes:
                c.email = None
                c.save(update_fields=["email"])

        for deal in raw_name_deals:
            self.stdout.write(
                f"CLEAR RAW primary_contact_name: deal={deal.title!r} value={deal.primary_contact_name!r}"
            )
            if apply_changes:
                old = deal.primary_contact_name
                deal.primary_contact_name = None
                deal.save(update_fields=["primary_contact_name"])
                record_deal_field_changes(
                    deal,
                    {"primary_contact_name": (old, None)},
                    source_type=DealFieldProvenance.SourceType.HUMAN,
                    source_id="cleanup:placeholder-text",
                )

        if include_banks and apply_changes:
            for deal in bank_deals:
                previous = deal.bank
                deal.bank = None
                deal.save(update_fields=["bank"])
                record_deal_field_changes(
                    deal,
                    {"bank": (previous, None)},
                    source_type=DealFieldProvenance.SourceType.HUMAN,
                    source_id="cleanup:placeholder-bank",
                )
            placeholder_banks.delete()

        if not apply_changes:
            transaction.set_rollback(True)

        verb = "Applied" if apply_changes else "Dry run"
        self.stdout.write(
            f"\n{verb}: placeholder_contacts={deleted_placeholders} "
            f"(primary_unlinked={cleared_primary}, additional_unlinked={cleared_add}, "
            f"skipped_fks={len(skipped_placeholder_fks)}), "
            f"malformed_internal_deleted={deleted_malformed} "
            f"(primary_remapped={remapped_primary}, additional_remapped={remapped_add}), "
            f"emails_sanitized={sanitized_emails}, "
            f"raw_names_cleared={len(raw_name_deals)}, "
            f"other_contacts_updated={cleaned_other_contacts}, "
            f"banks_deleted={len(bank_ids) if include_banks else 0}."
        )
