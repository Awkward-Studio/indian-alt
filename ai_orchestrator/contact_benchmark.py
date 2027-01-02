"""Offline routing evaluation. Never invoke public discovery."""
import re
from collections import Counter

from contacts.models import Contact
from .contact_pilot import ROUTES, execute, resolve


def sample(rows):
    counts = Counter((row.name or "").casefold() for row in rows)
    groups = {key: [] for key in ("complete", "missing_title", "missing_bank", "duplicate", "unsupported")}
    for row in rows:
        if row.contact_type != "BANKER":
            continue
        name = row.name or ""
        if not re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)+", name):
            group = "unsupported"
        elif counts[name.casefold()] > 1:
            group = "duplicate"
        elif not row.bank_id:
            group = "missing_bank"
        elif not (row.designation or "").strip():
            group = "missing_title"
        else:
            group = "complete"
        groups[group].append(row)
    # Round robin allows sparse groups to yield their slots to larger groups.
    for index in range(max(map(len, groups.values()))):
        for group, contacts in groups.items():
            if index < len(contacts):
                yield group, contacts[index]


def benchmark(user, predict):
    rows = list(Contact.objects.order_by("pk").only("name", "contact_type", "bank_id", "designation"))
    results = Counter()
    reads = [(prefix, action) for prefix, action in ROUTES.items() if action != "research"]
    for index, (group, row) in enumerate(sample(rows)):
        if index == 50:
            break
        prefix, action = reads[index % len(reads)]
        prompt = prefix + (row.name or "")
        blocked = group in ("duplicate", "unsupported")
        resolved = resolve(user, prompt)
        if blocked:
            if resolved:
                raise RuntimeError("Unsafe resolution")
            results[group, "withheld"] += 1
            continue
        if not resolved or resolved[1].pk != row.pk:
            raise RuntimeError("Unexpected contact resolution")
        result = execute(user, prompt, predict)
        status = result["status"]
        if status == action and action in ("history", "count_deals"):
            expected = set(row.primary_deals.values_list("pk", flat=True))
            expected.update(row.additional_deals.values_list("pk", flat=True))
            if action == "history":
                matches = {deal["id"] for deal in result["deals"]} == expected and len(result["deals"]) == len(expected)
            else:
                matches = result["count"] == len(expected)
            if not matches:
                raise RuntimeError("Linked deal reconciliation failed")
        results[group, status] += 1
    return dict(results)
