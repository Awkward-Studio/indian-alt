"""Local operator-only smoke test. No public route, mutation, or stored search results."""
import re

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from contacts.models import Contact
from contacts.services.profile_discovery import discover, employer_preview
from deals.models import Deal

ROUTES = {
    "Show contact details for ": "lookup",
    "Count deals for ": "count_deals",
    "List the deals for ": "history",
    "Verify the current employer of ": "research",
}


def resolve(user, prompt):
    if not (user.is_authenticated and user.is_active and user.is_superuser
            and not getattr(getattr(user, "profile", None), "is_disabled", False)):
        raise PermissionDenied
    for prefix, action in ROUTES.items():
        if prompt.startswith(prefix):
            name = prompt[len(prefix):]
            if not re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)+", name):
                break
            matches = list(Contact.objects.select_related("bank").filter(name__iexact=name)[:2])
            if len(matches) == 1 and matches[0].contact_type == "BANKER":
                return action, matches[0]
    return None


def execute(user, prompt, predict, *, public_search=False):
    resolved = resolve(user, prompt)
    if not resolved:
        return {"status": "clarify_or_unsupported"}
    action, contact = resolved
    if action == "research" and not public_search:
        return {"status": "search_disabled"}
    if predict(prompt) != (action, contact.name, ""):
        return {"status": "model_disagreement"}
    if action == "lookup":
        return {"status": action, "name": contact.name, "title": contact.designation,
                "bank": contact.bank.name if contact.bank else None}
    if action == "research":
        result = discover(contact)
        result["preview"] = employer_preview(contact, result)
        return result
    deals = Deal.objects.filter(Q(primary_contact=contact) | Q(additional_contacts=contact)).distinct()
    if action == "count_deals":
        return {"status": action, "count": deals.count()}
    return {"status": action, "deals": list(deals.order_by("-received_at", "id").values(
        "id", "title", "deal_status", "received_at"))}
