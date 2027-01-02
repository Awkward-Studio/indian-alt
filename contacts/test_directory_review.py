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

    def test_preview_stays_read_only_until_full_run(self):
        self.stage(agent_meta={"preview_only": True, "review_bucket": "confirmed"})
        item = DirectoryProposal.objects.get()
        self.assertEqual(self.client.get(self.url).data["buckets"]["needs_check"], 1)
        self.assertEqual(self.decide("accept").status_code, 409)
        self.assertEqual(self.decide("reject").status_code, 409)
        result = self.client.post(self.url+"bulk-accept/", {"ids": [str(item.pk)]}, format="json")
        self.assertEqual(result.data["accepted"], 0)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "VP")
        self.stage(observed_at=(timezone.now()+timezone.timedelta(seconds=1)).isoformat())
        item.refresh_from_db()
        self.assertEqual(item.status, "SUPERSEDED")
        self.assertEqual(self.decide("accept").status_code, 200)

    def test_separate_preview_queue(self):
        self.stage(agent_meta={"preview_only": True, "review_bucket": "conflict", "model": "Gemma E2B"})
        self.stage(field="location", proposed="Mumbai", excerpt="Jane Doe, Mumbai",
                   agent_meta={"review_bucket": "needs_check"})
        params = {"split_previews": "1", "bucket": "preview"}
        preview = self.client.get(self.url, {**params, "q": "e2b"}).data
        self.assertEqual(preview["buckets"], {"confirmed": 0, "conflict": 0, "needs_check": 1, "preview": 1})
        self.assertEqual(preview["count"], 1)
        self.assertEqual(preview["results"][0]["review_bucket"], "conflict")
        self.assertEqual(self.client.get(self.url, {**params, "bucket": "conflict"}).data["count"], 0)
        self.assertEqual(self.client.get(self.url, {**params, "q": "Qwen"}).data["count"], 0)
        self.assertEqual(self.client.get(self.url, {"bucket": "conflict"}).data["count"], 1)

    def test_contact_filters_before_pagination_and_permission_scope(self):
        Contact.objects.bulk_create([Contact(name=f"Other {i}") for i in range(45)])
        self.stage(agent_meta={"preview_only": True})
        url = reverse("contact-list")
        def listing(queue):
            return self.client.get(url, {"review": queue, "page_size": 10}).data
        self.assertEqual(listing("actionable")["count"], 1)
        self.assertEqual(listing("preview")["count"], 1)
        self.assertTrue(listing("preview")["results"][0]["has_preview"])
        self.stage(field="location", proposed="Mumbai", excerpt="Jane Doe, Mumbai")
        self.assertTrue(listing("actionable")["results"][0]["needs_review"])
        self.assertEqual(listing("any")["count"], 1)
        self.client.force_authenticate(User.objects.create_user("unassigned"))
        self.assertEqual(listing("any")["count"], 0)

    def test_duplicate_research_does_not_reappear_after_rejection(self):
        from .models import DirectoryResearchResult
        from .directory_review import identity
        DirectoryResearchResult.objects.create(contact=self.contact, identity=identity(self.contact),
            run_id="duplicate", model="Gemma", observed_at=timezone.now(), findings={"title": "Director"})
        self.stage(agent_meta={"preview_only": True})
        params = {"pane": "1", "contact_id": self.contact.pk}
        self.assertEqual(self.client.get(self.url, params).data["suggestions"], [])
        self.assertEqual(self.decide("reject", manual_review=True).status_code, 200)
        self.assertEqual(self.client.get(self.url, params).data["suggestions"], [])

    def test_preview_manual_decision(self):
        self.stage(agent_meta={"preview_only": True})
        self.assertEqual(self.decide("correct", manual_review=True, correction="Partner").status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Partner")
        saved = DirectoryProposal.objects.get()
        self.assertTrue(saved.agent_meta["reviewer_feedback"]["manual_review"])
        self.assertEqual(saved.reviewer, self.admin)

    def test_research_fields_are_scoped_and_decisions_are_individual(self):
        from .models import DirectoryResearchResult
        from .directory_review import identity
        run = DirectoryResearchResult.objects.create(contact=self.contact, identity=identity(self.contact),
            run_id="test", model="Gemma", observed_at=timezone.now(),
            findings={"employer": "Firm", "title": "Partner", "education": ["MBA"]})
        params = {"pane": "1", "contact_id": self.contact.pk}
        endpoint = reverse("directory-review-decide", args=[run.pk])
        data = dict(research_field="designation", decision="accept", expected_firm="Firm", expected_value="VP",
                    manual_review=True)
        self.client.force_authenticate(User.objects.create_user("outside"))
        self.assertEqual(self.client.get(self.url, params).data["suggestions"], [])
        self.assertEqual(self.client.post(endpoint, data).status_code, 404)
        self.client.force_authenticate(self.admin)
        self.assertEqual(len(self.client.get(self.url, params).data["suggestions"]), 2)
        self.assertFalse(DirectoryProposal.objects.exists())
        self.assertEqual(self.client.post(endpoint, {**data, "expected_value":"wrong"}).status_code, 409)
        self.assertEqual(self.client.post(endpoint, data).status_code, 200)
        self.assertEqual(self.client.post(endpoint, data).status_code, 409)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Partner")
        self.assertEqual(len(self.client.get(self.url, params).data["suggestions"]), 1)
        self.assertEqual(self.client.post(endpoint, {**data, "research_field":"education",
                         "decision":"reject", "expected_value":""}).status_code, 200)
        self.assertEqual(self.client.get(self.url, params).data["suggestions"], [])
        self.assertEqual(self.client.get(self.url, {"history":"1"}).data["count"], 2)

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

    def test_accepting_linkedin_and_location_keeps_title_and_research_reviewable(self):
        from .models import DirectoryResearchResult
        from .directory_review import identity
        run = DirectoryResearchResult.objects.create(contact=self.contact, identity=identity(self.contact),
            run_id="same-contact", model="Gemma", observed_at=timezone.now(), findings={"education": ["MBA"]})
        self.stage()
        link = "https://www.linkedin.com/in/jane-doe"
        self.stage(field="linkedin_url", proposed=link, excerpt=link, agent_meta={"preview_only": True})
        self.stage(field="location", proposed="Mumbai", excerpt="Mumbai")
        for field in ("location", "linkedin_url"):
            item = DirectoryProposal.objects.get(field=field)
            result = self.client.post(reverse("directory-review-decide", args=[item.pk]),
                                      {"decision": "accept", "manual_review": True}, format="json")
            self.assertEqual(result.status_code, 200, result.data)
        fields = self.client.get(self.url, {"contact_id": self.contact.pk, "pane": "1"}).data
        self.assertFalse(fields["results"][0]["stale"])
        self.assertFalse(fields["suggestions"][0]["stale"])
        self.assertFalse(self.client.get(reverse("directory-review-research")).data["results"][0]["stale"])
        result = self.client.post(reverse("directory-review-decide", args=[run.pk]), {
            "decision": "correct", "research_field": "education", "manual_review": True,
            "expected_firm": "Firm", "expected_value": "", "correction": "BSc"}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(self.decide("accept").status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "Director")
        self.assertEqual(self.contact.linkedin_url, link)
        self.assertEqual(self.contact.location, "Mumbai")

    def test_unreviewed_profile_change_still_blocks_title(self):
        self.stage()
        Contact.objects.filter(pk=self.contact.pk).update(linkedin_url="https://www.linkedin.com/in/other")
        result = self.client.get(self.url).data["results"][0]
        self.assertTrue(result["stale"])
        self.assertIn("LinkedIn", result["stale_reason"])
        self.assertEqual(self.decide("accept").status_code, 409)

    def test_reviewed_employer_preserves_duplicate_title_and_independent_fields(self):
        from .models import DirectoryResearchResult
        from .directory_review import identity
        self.stage()
        self.stage(field="location", proposed="Mumbai", excerpt="Mumbai")
        bank = Bank.objects.create(name="Firm Capital")
        run = DirectoryResearchResult.objects.create(
            contact=self.contact, identity=identity(self.contact), run_id="rename", model="Gemma",
            observed_at=timezone.now(), findings={"title":"Director", "employer":bank.name, "education":["MBA"]})
        response = self.client.post(reverse("directory-review-decide", args=[run.pk]), {
            "research_field":"bank", "expected_firm":"Firm", "expected_value":"Firm",
            "decision":"correct", "manual_review":True, "bank_id":str(bank.pk)}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        decision = DirectoryProposal.objects.get(field="bank")
        self.assertEqual(decision.agent_meta["reviewer_feedback"].pop("saved_bank_id"), str(bank.pk))
        params = {"contact_id": self.contact.pk, "pane": "1"}
        for legacy in (False, True):
            if legacy:
                decision.save()
            page = self.client.get(self.url, params).data
            fields = {r["field"]: r for r in page["results"] + page["suggestions"]}
            self.assertFalse(fields["designation"]["stale"])
            self.assertFalse(fields["education"]["stale"])
            self.assertTrue(fields["location"]["stale"])
            self.assertFalse(self.client.get(reverse("directory-review-research")).data["results"][0]["stale"])
        run.findings["title"] = "Associate"
        run.save()
        self.assertEqual(self.client.post(reverse("directory-review-decide", args=[fields["designation"]["id"]]),
                                          {"decision":"accept"}).status_code, 409)
        run.findings["title"] = "Director"
        run.save()
        self.assertEqual(self.client.post(reverse("directory-review-decide", args=[fields["designation"]["id"]]),
                                          {"decision":"accept"}).status_code, 200)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.bank, bank)
        self.assertEqual(self.contact.designation, "Director")

    def test_unreviewed_employer_change_blocks_matching_title(self):
        self.stage(agent_meta={"proposed_employer":"Other firm"})
        Contact.objects.filter(pk=self.contact.pk).update(bank=Bank.objects.create(name="Other firm"))
        self.assertEqual(self.decide("accept").status_code, 409)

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

    def employer_assessment(self):
        return {
            "schema_version": 2, "assessment_version": "v2", "completion_origin": "agent",
            "finish_accepted": True, "verification_status": "review",
            "identity_assessment": {"status": "confirmed", "reason": "Employer biography"},
            "field_assessments": {
                "employer": {"status": "supported", "value": "Firm", "source_ids": [7]},
                "designation": {"status": "supported_with_disagreement", "value": "Director", "source_ids": [7]},
            },
            "disagreement_type": "external", "recency_assessment": "Undated listing",
            "unresolved_questions": ["Has the promotion taken effect?"],
            "next_recommended_action": "Check the announcement.",
            "title_discrepancies": [{"title": "Managing Director", "source": "https://example.org/bio"}],
        }

    def test_v2_external_disagreement_and_feedback_survive_repeat(self):
        meta = self.employer_assessment()
        meta["reviewer_feedback"] = {"decision": "accept"}
        self.stage(agent_meta=meta)
        stored = self.client.get(self.url).data["results"][0]["agent_meta"]
        self.assertNotIn("reviewer_feedback", stored)
        self.assertEqual(stored["field_assessments"], meta["field_assessments"])
        self.assertEqual(stored["title_discrepancies"][0]["title"], "Managing Director")
        response = self.decide("correct", correction="Managing Director", feedback_reason="missing_promotion")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.stage(agent_meta=meta, observed_at=timezone.now().isoformat())["skipped"], 1)
        self.assertEqual(DirectoryProposal.objects.get().agent_meta["reviewer_feedback"],
                         {"decision": "correct", "field": "designation", "reason": "missing_promotion"})

    def test_v2_hold_unsupported_or_mismatched_designation(self):
        for changes in ({"disagreement_type": "internal"}, {"disagreement_type": "timeline"},
                        {"identity_assessment": {"status": "ambiguous"}}, {"title_discrepancies": []},
                        {"proposed": "VP"}, {"employer": "Other firm"}):
            meta = self.employer_assessment()
            if "employer" in changes:
                meta["field_assessments"]["employer"]["value"] = changes["employer"]
            elif "proposed" in changes:
                meta["field_assessments"]["designation"]["value"] = changes["proposed"]
            else:
                meta.update(changes)
            response = self.client.post(self.url, [dict(self.item, agent_meta=meta)], format="json")
            self.assertEqual(response.status_code, 400, changes)
        self.assertFalse(DirectoryProposal.objects.exists())

    def test_external_disagreement_requires_review_even_if_title_unchanged(self):
        Contact.objects.update(designation="Director")
        self.assertEqual(self.stage(agent_meta=self.employer_assessment())["created"], 1)
        self.assertEqual(self.decide("accept").status_code, 200)
        self.assertEqual(DirectoryProposal.objects.get().saved, "Director")

    def test_new_disagreement_supersedes_pending_decision(self):
        self.stage()
        old = DirectoryProposal.objects.get()
        self.assertEqual(self.stage(agent_meta=self.employer_assessment(),
                                    observed_at=timezone.now().isoformat())["created"], 1)
        old.refresh_from_db()
        self.assertEqual(old.status, "SUPERSEDED")
        self.assertEqual(self.decide("accept").status_code, 200)

    def test_reject_unchanged_evidence_does_not_reopen_review(self):
        self.stage()
        self.assertEqual(self.decide("reject", feedback_reason="incorrect_identity").status_code, 200)
        self.assertEqual(self.stage(observed_at=timezone.now().isoformat())["skipped"], 1)
        self.assertEqual(self.client.get(self.url).data["pending"], 0)

    def test_bulk_skips_warned_and_fallback_proposals(self):
        self.stage()
        item = DirectoryProposal.objects.get()
        for flag in ({"disagreement_type":"external"}, {"finish_accepted":False},
                     {"verification_status":"corroborated"}):
            item.agent_meta = {"review_bucket":"confirmed", **flag}
            item.save()
            result = self.client.post(reverse("directory-review-bulk-accept"),
                                      {"ids":[str(item.pk)]}, format="json")
            self.assertEqual(result.data["accepted"], 0)
            self.assertEqual(result.data["skipped"], 1)
        self.contact.refresh_from_db()
        self.assertEqual(self.contact.designation, "VP")


class ResearchTests(TestCase):
    def test_import_and_scope(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.core.management import call_command, CommandError
        from .models import DirectoryResearchResult

        contact = Contact.objects.create(name="Jane Doe", designation="VP", bank=Bank.objects.create(name="Firm"))
        ref = dict(id=str(contact.pk), name=contact.name, firm="Firm")
        row = dict(contact=ref, submitted={"current_title": "Director", "status": "review"},
                   provenance={"tagged_evidence": [
                       dict(url="https://example.org/team", quote_verified=True, quote="Jane Doe, Director"),
                       dict(url="https://example.org/other", quote_verified=False, quote="Invented"),
                       dict(url="javascript:alert(1)", quote_verified=True, quote="Unsafe"),
                   ]})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            path.write_text(json.dumps([row]))
            args = ["import_banker_research", str(path), "--run-id", "pilot", "--model", "Gemma E2B"]
            call_command(*args)
            self.assertFalse(DirectoryResearchResult.objects.exists())
            call_command(*args, "--commit")
            with self.assertRaises(CommandError):
                call_command(*args, "--commit")
        contact.refresh_from_db()
        self.assertEqual(contact.designation, "VP")
        self.assertFalse(DirectoryProposal.objects.exists())
        url = reverse("directory-review-research")
        client = APIClient()
        self.assertEqual(client.get(url).status_code, 401)
        client.force_authenticate(User.objects.create_user("other-reviewer"))
        self.assertEqual(client.get(url).data["count"], 0)
        client.force_authenticate(User.objects.create_user("research-admin", is_staff=True))
        result = client.get(url, {"q": "e2b", "contact_id": contact.pk}).data["results"][0]
        self.assertEqual(result["findings"]["title"], "Director")
        self.assertEqual(len(result["findings"]["sources"]), 1)
        self.assertNotIn("title", " ".join(result["findings"]["flags"]))
        self.assertFalse(result["stale"])
        self.assertEqual(client.post(url, {}).status_code, 405)
        found = client.get(reverse("contact-list"), {"review": "research"}).data
        self.assertEqual(found["count"], 1)
        self.assertTrue(found["results"][0]["has_research"])
        self.assertFalse(found["results"][0]["needs_review"])
        self.assertEqual(client.get(url, {"offset": -1}).status_code, 400)

    def test_incomplete_research(self):
        from .management.commands.import_banker_research import summarize
        findings = summarize({"submitted": None})
        self.assertEqual(findings["status"], "incomplete")
        self.assertIn("No final submission", findings["flags"])
        conflict = summarize({"contact": {"firm": "Old"}, "submitted": {
            "current_employer": "New", "status": "confirmed"}})
        self.assertIn("move or alias", " ".join(conflict["flags"]))
