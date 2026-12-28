from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import Profile
from banks.models import Bank
from contacts.models import Contact
from contacts.services.banker_analytics import bank_analytics_queryset, banker_analytics_queryset
from deals.models import Deal
from microsoft.services.email_reader import EmailReaderService


class ExternalDirectoryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        user = User.objects.create_user("staff-member", email="user@staff.test", is_staff=True)
        self.client.force_authenticate(user)
        Profile.objects.update_or_create(user=user, defaults={"email": "person@staff.test"})
        self.bank = Bank.objects.create(name="Example")
        self.internal = [" Person+cc@STAFF.TEST ", "User@staff.test", "User@INDIA-ALT.COM",
                         "team+alias@india-alternatives.com"]
        self.external = ["user@india-alt.com.example", "other@staff.test", None]

    def test_directory_counts_and_history(self):
        contacts = [Contact.objects.create(name="Same Name", email=email, bank=self.bank)
                    for email in self.internal + self.external]
        deal = Deal.objects.create(title="Historical", primary_contact=contacts[0])
        listing = self.client.get(reverse("contact-list"), {"search": "Same Name"}).data
        self.assertEqual(listing["count"], 3)
        self.assertCountEqual([r["email"] for r in listing["results"]], self.external)
        self.assertEqual(bank_analytics_queryset().get(pk=self.bank.pk).banker_count, 3)
        self.assertEqual(banker_analytics_queryset().filter(bank=self.bank).count(), 3)
        self.assertTrue(Deal.objects.filter(pk=deal.pk, primary_contact=contacts[0]).exists())

    def test_reimport_and_manual_create(self):
        data = {"ccRecipients": [{"emailAddress": {"address": x}} for x in self.internal+self.external[:2]]}
        for _ in range(2):
            EmailReaderService._process_contacts_from_email(None, data)
        self.assertCountEqual(Contact.objects.values_list("email", flat=True), self.external[:2])
        response = self.client.post(reverse("contact-list"), {"email": "user@india-alt.com"}, format="json")
        self.assertEqual(response.status_code, 400)
