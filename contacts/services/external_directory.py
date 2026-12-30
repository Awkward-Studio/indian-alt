"""Directory visibility is independent of historical relationships."""
import re

from django.contrib.auth.models import User
from django.db.models import CharField, Func, Q, Value
from django.db.models.functions import Coalesce, Lower, Trim

from accounts.models import Profile
from contacts.models import Contact

INTERNAL_DOMAINS = frozenset({
    "india-alt.com",
    "india-alt.in",
    "india-alternatives.com",
    "indiaalternatives.com",
})
TAG = r"\+[^@]*@"
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

PLACEHOLDER_EXACT_NAMES = frozenset({
    "not identified",
    "not specified",
    "not disclosed",
    "undisclosed",
    "unknown",
    "management team",
    "external diligence required",
    "evidence unavailable",
    "not explicitly named",
    "not available",
    "not provided",
    "n/a",
    "na",
    "none",
    "null",
    "tbd",
    "pending",
    "unnamed",
    "anonymous",
})

PLACEHOLDER_PREFIXES = (
    "not specified in",
    "not provided in",
    "not disclosed in",
    "not identified in",
    "evidence unavailable",
    "external diligence",
    "not explicitly provided",
    "not explicitly named",
)

GENERIC_TEAM_EXACT_NAMES = frozenset({
    "easebuzz management team",
    "elara capital contact",
    "elara capital deal team",
    "fundtq contact",
    "systematix group investment team",
    "systematix team",
    "unitus capital personnel",
})

MALFORMED_INTERNAL_EMAILS = frozenset({
    "amanish_agrawal_india-alt_com",
})


def mailbox(field):
    return Func(Lower(Trim(Coalesce(field, Value("")))), Value(TAG), Value("@"),
                function="REGEXP_REPLACE", output_field=CharField())


def staff_addresses():
    profiles = Profile.objects.annotate(address=mailbox("email")).values_list("address", flat=True)
    users = User.objects.filter(Q(is_staff=True) | Q(profile__isnull=False)).annotate(
        address=mailbox("email")).values_list("address", flat=True)
    return (set(profiles) | set(users)) - {""}


def sanitize_contact_email(value):
    cleaned = str(value or "").strip()
    if not cleaned or not EMAIL_PATTERN.match(cleaned):
        return None
    return cleaned


def is_placeholder_contact_name(value, *, include_generic_teams=True):
    normalized = " ".join(str(value or "").strip().casefold().split())
    if not normalized:
        return False
    if normalized in PLACEHOLDER_EXACT_NAMES:
        return True
    if any(normalized.startswith(prefix) for prefix in PLACEHOLDER_PREFIXES):
        return True
    if include_generic_teams and normalized in GENERIC_TEAM_EXACT_NAMES:
        return True
    return False


def is_valid_external_contact(name=None, email=None, addresses=None):
    raw_email = str(email or "").strip().casefold()
    if raw_email in MALFORMED_INTERNAL_EMAILS:
        return False
    cleaned_email = sanitize_contact_email(email)
    if cleaned_email and internal_email(cleaned_email, addresses):
        return False
    cleaned_name = str(name or "").strip()
    if cleaned_name and is_placeholder_contact_name(cleaned_name):
        return False
    if not cleaned_name and not cleaned_email:
        return False
    return True


def internal_email(value, addresses=None):
    address = re.sub(TAG, "@", str(value or "").strip().lower())
    if address in MALFORMED_INTERNAL_EMAILS:
        return True
    if "@" not in address:
        return False
    return (address.rsplit("@", 1)[1] in INTERNAL_DOMAINS
            or address in (staff_addresses() if addresses is None else addresses))


def external_contacts(addresses=None):
    excluded = (
        Q(directory_email__in=staff_addresses() if addresses is None else addresses)
        | Q(directory_email__in=MALFORMED_INTERNAL_EMAILS)
    )
    for domain in INTERNAL_DOMAINS:
        excluded |= Q(directory_email__endswith="@" + domain)
    return Contact.objects.alias(directory_email=mailbox("email")).exclude(excluded)
