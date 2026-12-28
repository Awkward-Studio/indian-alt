"""Directory visibility is independent of historical relationships."""
import re

from django.contrib.auth.models import User
from django.db.models import CharField, Func, Q, Value
from django.db.models.functions import Coalesce, Lower, Trim

from accounts.models import Profile
from contacts.models import Contact

INTERNAL_DOMAINS = frozenset({"india-alt.com", "india-alternatives.com"})
TAG = r"\+[^@]*@"


def mailbox(field):
    return Func(Lower(Trim(Coalesce(field, Value("")))), Value(TAG), Value("@"),
                function="REGEXP_REPLACE", output_field=CharField())


def staff_addresses():
    profiles = Profile.objects.annotate(address=mailbox("email")).values_list("address", flat=True)
    users = User.objects.filter(Q(is_staff=True) | Q(profile__isnull=False)).annotate(
        address=mailbox("email")).values_list("address", flat=True)
    return (set(profiles) | set(users)) - {""}


def internal_email(value, addresses=None):
    address = re.sub(TAG, "@", str(value or "").strip().lower())
    if "@" not in address:
        return False
    return (address.rsplit("@", 1)[1] in INTERNAL_DOMAINS
            or address in (staff_addresses() if addresses is None else addresses))


def external_contacts(addresses=None):
    excluded = Q(directory_email__in=staff_addresses() if addresses is None else addresses)
    for domain in INTERNAL_DOMAINS:
        excluded |= Q(directory_email__endswith="@" + domain)
    return Contact.objects.alias(directory_email=mailbox("email")).exclude(excluded)
