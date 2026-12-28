"""One deal scope for the contact list and the contact history."""
from django.db.models import Count, DateField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Cast, Coalesce

from deals.models import Deal


def visible_deals(user):
    # DealViewSet exposes the shared pipeline to authenticated users.
    if user is not None and (not user.is_authenticated or not user.is_active
                             or getattr(getattr(user, 'profile', None), 'is_disabled', False)):
        return Deal.objects.none()
    return Deal.objects.all()


def linked_deals(user, contact_id):
    return visible_deals(user).filter(
        Q(primary_contact_id=contact_id) | Q(additional_contacts=contact_id)
    ).distinct()


def with_deal_activity(contacts, user):
    # Separate the two indexed joins so a contact with many roles does not
    # create a primary x additional cross product for every list request.
    from django.db.models.functions import Greatest
    deals = visible_deals(user).order_by()
    primary = deals.filter(primary_contact_id=OuterRef('pk'))
    extra = deals.filter(additional_contacts=OuterRef('pk')).exclude(primary_contact_id=OuterRef('pk'))

    def count(rows):
        total = rows.annotate(bucket=Value(1)).values('bucket').annotate(n=Count('pk'))
        return Coalesce(Subquery(total.values('n')), 0)

    def latest(rows):
        dated = rows.annotate(activity=Coalesce('received_at', Cast('created_at', DateField())))
        return Subquery(dated.order_by('-activity').values('activity')[:1])

    # PostgreSQL GREATEST ignores a missing date on either side.
    return contacts.annotate(deal_count=count(primary) + count(extra),
                             last_deal_date=Greatest(latest(primary), latest(extra)))
