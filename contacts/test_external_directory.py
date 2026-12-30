from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from io import StringIO
from rest_framework.test import APIClient

from accounts.models import Profile
from banks.models import Bank
from contacts.models import Contact
from contacts.services.banker_analytics import bank_analytics_queryset, banker_analytics_queryset
from contacts.services.external_directory import (
    internal_email,
    is_placeholder_contact_name,
    is_valid_external_contact,
    sanitize_contact_email,
)
from deals.models import Deal
from deals.services.deal_creation import DealCreationService
from microsoft.services.email_reader import EmailReaderService


class ExternalDirectoryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        user = User.objects.create_user("staff-member", email="user@staff.test", is_staff=True)
        self.client.force_authenticate(user)
        Profile.objects.update_or_create(user=user, defaults={"email": "person@staff.test"})
        self.bank = Bank.objects.create(name="Example")
        self.internal = [" Person+cc@STAFF.TEST ", "User@staff.test", "User@INDIA-ALT.COM",
                         "team+alias@india-alternatives.com", "harish.r@indiaalternatives.com",
                         "info@indiaalternatives.com", "harish.r@india-alt.in",
                         "amanish_agrawal_india-alt_com"]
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
        before_ids = set(Contact.objects.values_list("id", flat=True))
        data = {"ccRecipients": [{"emailAddress": {"address": x}} for x in self.internal+self.external[:2]]}
        for _ in range(2):
            EmailReaderService._process_contacts_from_email(None, data)
        created = Contact.objects.exclude(id__in=before_ids).values_list("email", flat=True)
        self.assertCountEqual(created, self.external[:2])
        response = self.client.post(reverse("contact-list"), {"email": "user@india-alt.com"}, format="json")
        self.assertEqual(response.status_code, 400)
        response_com = self.client.post(reverse("contact-list"), {"email": "harish.r@indiaalternatives.com"}, format="json")
        self.assertEqual(response_com.status_code, 400)
        response_in = self.client.post(reverse("contact-list"), {"email": "harish.r@india-alt.in"}, format="json")
        self.assertEqual(response_in.status_code, 400)

    def test_placeholder_and_email_sanitization_helpers(self):
        self.assertTrue(internal_email("harish.r@indiaalternatives.com"))
        self.assertTrue(internal_email("shivani.bhasin@india-alt.in"))
        self.assertTrue(internal_email("amanish_agrawal_india-alt_com"))
        self.assertFalse(internal_email("user@india-alt.com.example"))

        self.assertTrue(is_placeholder_contact_name("Not Identified"))
        self.assertTrue(is_placeholder_contact_name("Not specified in teaser"))
        self.assertTrue(is_placeholder_contact_name("Management Team"))
        self.assertTrue(is_placeholder_contact_name("Elara Capital Deal Team"))
        self.assertFalse(is_placeholder_contact_name("Omkar Joshi"))
        self.assertFalse(is_placeholder_contact_name("Pratik Tibrewala"))

        self.assertIsNone(sanitize_contact_email("Not provided in snippet"))
        self.assertIsNone(sanitize_contact_email("N/A"))
        self.assertEqual(sanitize_contact_email(" banker@firm.com "), "banker@firm.com")

        self.assertFalse(is_valid_external_contact("Not Identified", None))
        self.assertFalse(is_valid_external_contact("Harish R", "harish.r@indiaalternatives.com"))
        self.assertTrue(is_valid_external_contact("Omkar Joshi", "Not provided in snippet"))

    def test_deal_creation_blocks_placeholders_and_sanitizes_email(self):
        deal = Deal.objects.create(title="Test Guard Deal")
        DealCreationService.apply_analysis_to_deal(
            deal,
            {
                "deal_model_data": {},
                "source_relationships": {
                    "bank": {"name": "Example Bank"},
                    "primary_contact": {"name": "Not Identified", "email": "Not Specified"},
                    "additional_contacts": [
                        {"name": "Harish R", "email": "harish.r@indiaalternatives.com"},
                        {"name": "Omkar Joshi", "email": "Not provided in snippet"},
                    ],
                },
                "metadata": {"field_synthesis_key": "test-key"},
            },
        )
        deal.refresh_from_db()
        self.assertIsNone(deal.primary_contact)
        self.assertFalse(Contact.objects.filter(name__iexact="Not Identified").exists())
        self.assertFalse(Contact.objects.filter(email__iexact="harish.r@indiaalternatives.com").exists())
        omkar = Contact.objects.get(name="Omkar Joshi")
        self.assertIsNone(omkar.email)

    def test_cleanup_command_separates_placeholders_polluted_emails_and_malformed_internal(self):
        naman = Contact.objects.create(name="Naman Nolkha", email="naman.nolkha@india-alt.com", bank=self.bank)
        bad_naman = Contact.objects.create(name="Naman Nolka", email="amanish_agrawal_india-alt_com", bank=self.bank)
        harish_na = Contact.objects.create(name="Harish R", email="Not Available", bank=self.bank)
        placeholder = Contact.objects.create(name="Management Team", email="N/A", bank=self.bank)
        real_polluted = Contact.objects.create(name="Omkar Joshi", email="Not provided in snippet", bank=self.bank)
        real_extra = Contact.objects.create(name="Real Banker", email="real@bank.com", bank=self.bank)

        d1 = Deal.objects.create(title="D1", primary_contact=bad_naman, bank=self.bank)
        d2 = Deal.objects.create(title="D2", primary_contact=placeholder, bank=self.bank, other_contacts=[str(placeholder.pk), str(real_extra.pk)])
        d2.additional_contacts.add(real_extra)
        d3 = Deal.objects.create(title="D3", primary_contact=real_polluted, bank=self.bank)

        # Dry run changes nothing.
        call_command("remove_placeholder_bankers", stdout=StringIO())
        self.assertTrue(Contact.objects.filter(pk=placeholder.pk).exists())
        self.assertTrue(Contact.objects.filter(pk=bad_naman.pk).exists())
        self.assertEqual(Contact.objects.get(pk=real_polluted.pk).email, "Not provided in snippet")

        # Apply performs exact scoped cleanup.
        call_command("remove_placeholder_bankers", "--apply", stdout=StringIO())
        d1.refresh_from_db()
        d2.refresh_from_db()
        d3.refresh_from_db()
        real_polluted.refresh_from_db()

        self.assertEqual(d1.primary_contact_id, naman.pk)
        self.assertFalse(Contact.objects.filter(pk=bad_naman.pk).exists())
        self.assertFalse(Contact.objects.filter(pk=harish_na.pk).exists())
        self.assertIsNone(d2.primary_contact_id)
        self.assertEqual(list(d2.other_contacts), [str(real_extra.pk)])
        self.assertEqual(list(d2.additional_contacts.values_list("id", flat=True)), [real_extra.pk])
        self.assertFalse(Contact.objects.filter(pk=placeholder.pk).exists())
        self.assertEqual(d3.primary_contact_id, real_polluted.pk)
        self.assertIsNone(real_polluted.email)
