from unittest import TestCase

from .directory_timeline import build, normalized


class TimelineTests(TestCase):
    def setUp(self):
        self.report = dict(contact=dict(name="Ada Roy", firm="Willow Capital Ltd"), selected={})
        self.verification = dict(status="conflicting titles", findings=[])

    def test_explicit_promotion(self):
        hits = [dict(title="Announcement", url="https://"+host+"/news",
                     description="Ada Roy was promoted to Director at Willow Capital effective 2024-02-01.")
                for host in ["example.org", "www.example.org", "other.com"]]
        result = build(self.report, hits[:2], self.verification)
        self.assertNotIn("Check the dated", result["reason"])
        result = build(self.report, hits, self.verification)
        self.assertIn("Check the dated", result["reason"])
        self.assertEqual(result["events"][0]["kind"], "Promotion")
        self.assertEqual(result["events"][0]["start"], "2024-02-01")

    def test_no_cross_person_or_employer_match(self):
        hits = [dict(title="Ada Roy", url="https://example.org", description=text,
                     published="2025-01-01") for text in [
                     "Ada Roy was promoted to Director at Willow Capital Ventures effective 2020-01-01.",
                     "Ada Roy worked with Bea Roy who was promoted to Director at Willow Capital since March 2021.",
                     "Ada Roy was appointed as VP at Willow Capital effective 2024-02-31."]]
        self.assertFalse(build(self.report, hits, self.verification)["events"])
        self.assertEqual(normalized("May 2020"), "2020-05")
        self.assertEqual(normalized("2020"), "")

    def test_employer_disagreement_never_uses_capture_order(self):
        self.report["saved_titles"] = [
            dict(level=level, url="https://willow.com/"+level, text=level, captured=when)
            for level, when in [("vp", "2022-01-02"), ("svp", "2025-01-01")]]
        result = build(self.report, [], self.verification)
        self.assertIn("Employer pages disagree", result["reason"])
        self.assertTrue(all(not e["start"] for e in result["events"]))

    def test_ended_role_and_future_appointment(self):
        hits = [dict(title="Ada Roy - Investment Banking", url="https://www.linkedin.com/in/ada-roy/",
                     description="Director Willow Capital Feb 2020 - May 2023"),
                dict(title="Appointment", url="https://willow.com/",
                     description="Ada Roy was appointed as Partner at Willow Capital effective 2099-01-01")]
        result = build(self.report, hits, self.verification)
        self.assertEqual([e["kind"] for e in result["events"]], ["Future appointment", "Past role lead"])
        self.assertEqual(result["events"][1]["end"], "2023-05")

    def test_future_is_not_current(self):
        hit = dict(title="Appointment", url="https://willow.com/",
                   description="Ada Roy was appointed as Partner at Willow Capital effective 2099-01-01")
        result = build(self.report, [hit], dict(status="unresolved", findings=[]))
        self.assertIn("future", result["reason"])

    def test_dated_role_can_reveal_new_disagreement(self):
        hit = dict(title="Appointment", url="https://willow.com/",
                   description="Ada Roy was promoted to Director at Willow Capital effective 2025-01-01")
        result = build(self.report, [hit], dict(status="directory lead", levels=["vp"], findings=[]))
        self.assertIn("Conflicting titles", result["reason"])

    def test_legacy_first_name_only_is_not_a_title_conflict(self):
        self.report["selected"] = dict(title_conflict=True, change_leads=[{"match":"first name only"}])
        v = dict(status="dated appointment", levels=["vp"], findings=[])
        result = build(self.report, [], v)
        self.assertFalse(result["reason"])
        self.assertTrue(result["identity_check"])
        v["levels"].append("svp")
        self.assertIn("Conflicting titles", build(self.report, [], v)["reason"])

    def test_explicit_move_with_full_name_requires_employer_review(self):
        self.report["selected"] = dict(change_leads=[dict(match="full name", url="https://example.org/team",
                                                        excerpt="Ada Roy previously worked at Willow Capital.")])
        v = dict(status="unresolved", findings=[])
        result = build(self.report, [], v)
        self.assertEqual(result["field"], "bank")
        self.assertEqual(result["events"][0]["kind"], "Former employer lead")

    def test_current_role_never_inherits_the_old_firm(self):
        from .directory_timeline import current_position
        v = dict(status="historical PDF", timeline=dict(field="bank", events=[
            dict(kind="Past role lead", employer="Old Firm", role="VP")]))
        position = current_position(self.report, v)
        self.assertEqual((position["firm"], position["designation"]), ("", ""))

    def test_move_with_profile_ambiguity_remains_a_lead(self):
        from .directory_timeline import current_position
        self.report["selected"]["linkedin"] = dict(ambiguous=True)
        v = dict(status="employer transition", timeline=dict(field="bank", events=[
            dict(kind="employer transition", employer="New Firm", role="VP", source="https://example.org/team")]))
        position = current_position(self.report, v)
        self.assertEqual(position["state"], "Check identity and firm")
        self.assertEqual(position["firm"], "New Firm")

    def test_old_or_disputed_card_is_not_a_current_title(self):
        from .directory_timeline import current_position
        v = dict(status="saved employer page", timeline=dict(field="designation", reason="", events=[
            dict(kind="Employer page", employer="Example", role="VP", source="https://example.org/team",
                 captured="2020-01-01T00:00:00+00:00")]))
        self.assertEqual(current_position(self.report, v)["state"], "Refresh employer page")
        v["timeline"]["reason"] = "Conflicting titles"
        self.assertEqual(current_position(self.report, v)["designation"], "")
