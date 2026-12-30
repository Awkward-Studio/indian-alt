from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from banks.models import Bank
from .models import Contact, DirectoryProposal


class ReviewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user("admin-review", is_staff=True)
        self.client.force_authenticate(self.admin)
        self.contact = Contact.objects.create(name="Jane Doe", designation="VP", bank=Bank.objects.create(name="Firm"))
        self.url = reverse("directory-review-list")
        self.item = dict(contact_id=str(self.contact.pk), name="Jane Doe", firm="Firm",
                         field="designation", proposed="Director", excerpt="Jane Doe, Director",
                         source="https://example.org/team", observed_at=timezone.now().isoformat())

    def stage(self, **changes):
        response = self.client.post(self.url, [{**self.item, **changes}], format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def decide(self, decision, **extra):
        pk = DirectoryProposal.objects.get(status="PENDING").pk
        return self.client.post(reverse("directory-review-decide", args=[pk]),
                                dict(decision=decision, **extra), format="json")

    def test_accept(self):
        self.assertEqual(self.stage()["created"], 1)
        self.assertEqual(self.stage()["skipped"], 1)
        self.assertEqual(self.client.get(self.url).data["pending"], 1)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "VP")
        self.assertEqual(self.decide("accept").status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Director")
        self.assertEqual(self.stage()["skipped"], 1)
        history = self.client.get(self.url, {"history":"1"}).data["results"][0]
        self.assertEqual(history["reviewer"], self.admin.username)
        self.assertEqual(history["saved"], "Director")

    def test_reject(self):
        self.stage()
        response = self.decide("reject", note="Namesake")
        self.assertEqual(response.data["status"], "REJECTED")
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "VP")

    def test_correction(self):
        self.stage(field="education", proposed="MBA", excerpt="MBA")
        self.assertEqual(self.decide("correct", correction=" ").status_code, 400)
        self.assertEqual(self.decide("correct", correction="BSc").data["status"], "CORRECTED")
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.education, "BSc")
        self.assertEqual(DirectoryProposal.objects.get().proposed, "MBA")

    def test_changed(self):
        self.stage()
        Contact.objects.update(designation="New")
        self.assertEqual(self.decide("accept").status_code, 409)
        self.assertEqual(self.decide("correct",correction="Analyst").status_code, 409)
        self.assertEqual(self.decide("reject").status_code, 200)

    def test_bank(self):
        self.stage(field="bank", proposed="")
        self.assertEqual(self.decide("accept").status_code, 400)
        bank = Bank.objects.create(name="Firm B")
        self.assertEqual(self.decide("correct", bank_id=str(bank.pk)).status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.bank, bank)

    def test_permission(self):
        self.stage()
        self.client.force_authenticate(User.objects.create_user("no-review"))
        self.assertEqual(self.client.get(self.url).data["count"], 0)
        self.assertEqual(self.client.post(self.url,[self.item],format="json").status_code,403)
        self.assertEqual(self.decide("accept").status_code,404)

    def test_older_report_cannot_displace_newer_repeat(self):
        now = timezone.now()
        self.stage(observed_at=(now-timezone.timedelta(days=3)).isoformat())
        self.stage(observed_at=now.isoformat())
        self.stage(observed_at=(now-timezone.timedelta(days=1)).isoformat(),
                   proposed="Analyst", excerpt="Analyst")
        self.assertEqual(DirectoryProposal.objects.get(status="PENDING").proposed, "Director")

    def test_invalid_batch_is_atomic(self):
        invalid = dict(self.item, field="education", proposed="MBA")
        self.assertEqual(self.client.post(self.url,[self.item,invalid],format="json").status_code,400)
        self.assertFalse(DirectoryProposal.objects.exists())

    def test_older_unchanged_observation_cannot_be_replayed(self):
        self.stage(proposed="VP", excerpt="VP")
        self.stage(observed_at=(timezone.now()-timezone.timedelta(days=1)).isoformat())
        self.assertFalse(DirectoryProposal.objects.filter(status="PENDING").exists())

    def test_rollback_on_failed_history_save(self):
        from unittest.mock import patch
        self.stage()
        with patch.object(DirectoryProposal,"save",side_effect=RuntimeError("test rollback")):
            with self.assertRaises(RuntimeError):
                self.decide("accept")
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation,"VP")
        self.assertEqual(DirectoryProposal.objects.get().status,"PENDING")

    def test_anonymous_and_owner_scope(self):
        from accounts.models import Profile
        self.stage()
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code,401)
        owner=User.objects.create_user("directory-owner")
        profile,_=Profile.objects.get_or_create(user=owner,defaults={"email":"owner@example.org"})
        self.contact.responsibility=[str(profile.pk)]
        self.contact.save(update_fields=["responsibility"])
        self.client.force_authenticate(owner)
        self.assertEqual(self.client.get(self.url).data["pending"],1)
        profile.is_disabled=True
        profile.save(update_fields=["is_disabled"])
        self.client.force_authenticate(User.objects.get(pk=owner.pk))
        self.assertEqual(self.decide("accept").status_code,403)

    def test_outdated_staff_decision_rejected(self):
        self.stage()
        url=reverse("directory-review-decide",args=[DirectoryProposal.objects.get().pk])
        self.decide("reject")
        self.assertEqual(self.client.post(url,{"decision":"accept"},format="json").status_code,409)

    def test_confirming_current_value_closes_pending_without_fake_decision(self):
        self.stage(observed_at=(timezone.now()-timezone.timedelta(days=1)).isoformat())
        self.stage(proposed="VP",excerpt="VP")
        self.assertEqual(self.client.get(self.url).data["pending"],0)
        history=self.client.get(self.url,{"history":1}).data
        self.assertEqual([r["status"] for r in history["results"]],["SUPERSEDED"])
        self.assertIsNone(history["results"][0]["reviewed_at"])
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation,"VP")

    def test_legacy_education_needs_review(self):
        data = dict(self.item, field="education", proposed="College alumnus",
                    excerpt="Jane Doe is a College alumnus")
        self.assertEqual(self.client.post(self.url, [data], format="json").status_code, 400)
        self.stage(field="education", proposed="MBA", excerpt="MBA")
        DirectoryProposal.objects.update(proposed=data["proposed"], excerpt=data["excerpt"])
        self.assertEqual(self.decide("accept").status_code, 400)
        self.assertEqual(self.decide("correct", correction="College alumnus").status_code, 400)
        self.assertEqual(self.decide("reject").status_code, 200)
        self.contact.refresh_from_db()
        self.assertFalse(self.contact.education)

    def test_replay_private_sample_if_provided(self):
        import json
        import os
        from pathlib import Path
        from ai_orchestrator.directory_export import proposals
        from ai_orchestrator.directory_evidence import grounded

        if not os.getenv("DIRECTORY_SAMPLE_TEST"):
            self.skipTest("Private pilot files are optional")
        root=Path(os.environ["DIRECTORY_SAMPLE_TEST"])
        rows=json.loads((root/"paired/automatic-replay.json").read_text())
        change=json.loads((root/"change-check.json").read_text())[0]
        self.assertEqual(len(rows),20)
        historical = json.loads((root/"bankers-20.review.json").read_text())
        self.assertEqual(len(historical), 17)
        # Historical rows 2 and 4 contain school names and alumni wording only.
        held = [historical[1], historical[3]]
        self.assertTrue(all(r["field"] == "education" for r in held))
        for i,row in enumerate(rows):
            c=row["contact"]
            if c["id"]==change["contact"]["id"]:
                rows[i]=change
            selected=rows[i]["selected"]
            if selected.get("extraction"):
                expected = selected["grounded"].copy()
                if any(h["contact_id"] == c["id"] for h in held):
                    expected.pop("education")
                self.assertEqual(expected, grounded(selected, selected["extraction"]))
            bank,_=Bank.objects.get_or_create(name=c["firm"])
            Contact.objects.create(pk=c["id"],name=c["name"],bank=bank)
        payload=list(proposals(rows))
        self.assertEqual(payload, [r for r in historical if r not in held])
        self.assertEqual(len(payload),15)
        self.assertEqual(self.client.post(self.url,payload,format="json").data["created"],15)
        self.assertEqual(self.client.post(self.url,payload,format="json").data["skipped"],15)
        pending=self.client.get(self.url).data["results"]
        self.assertEqual(len(pending),15)
        for row in pending:
            url=reverse("directory-review-decide",args=[row["id"]])
            action="reject" if row["field"]=="bank" else "accept"
            response=self.client.post(url,{"decision":action},format="json")
            self.assertEqual(response.status_code,200)
            if action=="accept":
                self.assertEqual(getattr(Contact.objects.get(pk=row["contact_id"]),row["field"]),row["proposed"])
        self.assertEqual(self.client.get(self.url).data["pending"],0)
        self.assertEqual(self.client.get(self.url,{"history":1}).data["count"],15)

    def test_manual_case(self):
        event = dict(kind="Employer page", source=self.item["source"], excerpt=self.item["excerpt"],
                     role="Director", employer="Firm", start="2024-03", end="", captured="")
        resolution = dict(reason="Conflicting titles", events=[event])
        self.assertEqual(self.stage(proposed="", resolution=resolution)["created"], 1)
        self.assertEqual(self.stage(proposed="", resolution=resolution)["skipped"], 1)
        view = self.client.get(self.url, {"resolution":"1"}).data
        self.assertEqual(view["resolutions"], 1)
        listing = self.client.get(reverse("contact-list"), {"search":"Jane Doe"})
        self.assertEqual(listing.status_code, 200, listing.data)
        self.assertTrue(listing.data["results"][0]["needs_resolution"])
        other = Contact.objects.create(name="Jane Doe")
        self.assertEqual(self.client.get(self.url, {"contact_id":str(other.pk)}).data["count"], 0)
        self.client.force_authenticate(User.objects.create_user("different-owner"))
        listing = self.client.get(reverse("contact-list"), {"search":"Jane Doe"})
        self.assertFalse(any(c["needs_resolution"] for c in listing.data["results"]))
        self.client.force_authenticate(self.admin)
        self.assertEqual(view["results"][0]["resolution"], resolution)
        self.assertEqual(self.decide("accept").status_code, 400)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "VP")
        self.assertEqual(self.decide("correct", correction="Director").status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Director")
        self.assertEqual(self.client.get(self.url).data["resolutions"], 0)

    def test_import_resolution_sample(self):
        import json, os
        from pathlib import Path
        if not os.getenv("DIRECTORY_SAMPLE_TEST"):
            self.skipTest("No saved pilot")
        path = Path(os.environ["DIRECTORY_SAMPLE_TEST"])/"resolution-replay-15/bankers.review.json"
        if not path.exists():
            path = path.parents[1]/"banker-resolution/bankers.review.json"
        if not path.exists():
            self.skipTest("No saved resolution cases")
        cases = json.loads(path.read_text())
        self.assertGreater(len(cases), 0)
        for row in cases:
            Contact.objects.create(pk=row["contact_id"], name=row["name"],
                                   bank=Bank.objects.get_or_create(name=row["firm"])[0])
        response = self.client.post(self.url, cases, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["created"], len(cases))
        self.assertEqual(self.client.get(self.url, {"resolution":"1"}).data["count"], len(cases))
        self.assertEqual(self.client.post(self.url, cases, format="json").data["skipped"], len(cases))

    def test_repeated_evidence_does_not_reopen_a_decision(self):
        event = dict(kind="Employer page", source=self.item["source"], excerpt=self.item["excerpt"],
                     role="Director", employer="Firm", start="2024-03", end="", captured="")
        def submit(seconds, other=False):
            entries = [dict(event, captured=f"2025-01-01T00:00:{seconds:02d}+00:00")]
            if other:
                entries.append(dict(event, source="https://other.example.org/team"))
            return self.stage(proposed="", resolution=dict(reason="Review", events=entries),
                              observed_at=(timezone.now()+timezone.timedelta(seconds=seconds)).isoformat())

        submit(0)
        self.assertEqual(self.decide("correct", correction="Director").status_code, 200)
        old = DirectoryProposal.objects.get()
        self.assertEqual(submit(20)["skipped"], 1)
        self.assertEqual(submit(10, True)["skipped"], 1)
        self.assertEqual(self.client.get(self.url).data["pending"], 0)
        self.assertEqual(submit(30, True)["created"], 1)
        old.refresh_from_db()
        self.assertEqual(old.status, "CORRECTED")
        self.assertEqual(old.resolution["events"][0]["captured"], "2025-01-01T00:00:00+00:00")

    def test_invalid_resolution_dates(self):
        event = dict(kind="Employer page", source=self.item["source"], excerpt=self.item["excerpt"],
                     role="Director", employer="Firm", start="2024-03", end="", captured="")
        for changes in [dict(start="2024-13"), dict(end="2023-06"), dict(captured="invalid")]:
            case = dict(self.item, proposed="", resolution=dict(reason="Review",events=[dict(event,**changes)]))
            self.assertEqual(self.client.post(self.url, [case], format="json").status_code, 400)
        self.assertEqual(DirectoryProposal.objects.count(), 0)

    def test_agent_meta_staging_and_serialization(self):
        meta = {
            "verification_status": "review",
            "basis": "Official employer page lists Director.",
            "model": "qwen/qwen3.5-9b",
            "tool_calls": 9,
            "entries": 18,
            "corroborating_sources": [
                {"url": "https://corroborate.example.org/bio", "excerpt": "Jane Doe is Director", "observed_at": "2026-12-30"}
            ],
            "title_discrepancies": [
                {"title": "Senior Director", "employer": "Firm", "publishers": ["zoominfo.com"], "source": "https://zoominfo.com/jane"}
            ],
            "past_work": [
                {"employer": "Old Bank", "quote": "Previously at Old Bank", "start": "2019", "end": "2023", "source": "https://example.org/team"}
            ],
            "education_leads": [
                {"institution": "IIM Ahmedabad", "quote": "Education: IIM Ahmedabad", "source": "https://example.org/team"}
            ],
        }
        self.assertEqual(self.stage(agent_meta=meta)["created"], 1)
        row = self.client.get(self.url).data["results"][0]
        self.assertEqual(row["agent_meta"]["verification_status"], "review")
        self.assertEqual(row["agent_meta"]["model"], "qwen/qwen3.5-9b")
        self.assertEqual(row["agent_meta"]["title_discrepancies"][0]["title"], "Senior Director")
        self.assertEqual(row["agent_meta"]["past_work"][0]["employer"], "Old Bank")
        self.assertEqual(row["agent_meta"]["education_leads"][0]["institution"], "IIM Ahmedabad")
        self.assertEqual(self.decide("accept").status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Director")
