from unittest import TestCase

from .directory_identity import resolve
from .directory_sources import linkedin_profiles

NAME = "Amy Roy"
FIRM = "Willow Capital Ltd."
PROFILE = "https://www.linkedin.com/in/amy-roy/"
OTHER = "https://in.linkedin.com/in/amy-roy-2/"


def hit(headline="Willow Capital", body="Experience: Willow Capital Ltd.", url=PROFILE):
    return dict(url=url, title=f"{NAME} - {headline} | LinkedIn", description=body)


def profiles(*hits, recorded=None):
    return linkedin_profiles(NAME, FIRM, hits, recorded)


class ProfileReviewTests(TestCase):
    def test_one_profile_scoped_to_recorded_firm(self):
        match = profiles(hit(), hit("Unrelated Firm", "People also viewed: Amy Roy Willow Capital", OTHER))
        lead = match["employment_lead"]
        self.assertEqual(lead["url"], PROFILE)
        self.assertEqual(lead["basis"], "exact")
        self.assertEqual(lead["alternative_profiles"], 1)
        self.assertEqual(lead["experience"], "Willow Capital Ltd.")
        self.assertTrue(lead["review_only"])
        self.assertFalse(lead["role_mentions"])
        bundle = resolve(NAME, FIRM, None, dict(fields={"title": {}, "education": {}}), [hit()])
        self.assertFalse(bundle["identity"]["verified"])
        self.assertFalse(bundle["fields"]["title"])

    def test_conflicting_owner_and_competing_anchors(self):
        for match in (profiles(hit(), hit(url=OTHER)), profiles(hit(), recorded=OTHER),
                      profiles(hit(), dict(hit(), title="Mia Ray - Willow Capital | LinkedIn"))):
            self.assertNotIn("employment_lead", match)

    def test_subsidiary_and_foreign_context(self):
        for row in (hit("Willow Capital Partners", "Experience: Willow Capital Partners"),
                    hit("Willow Capital", "Experience: Willow Capital Holdings"),
                    hit("Former Director at Willow Capital"), hit("Director at Willow Capital…"),
                    hit("Willow Capital", "People also viewed: Amy Roy · Experience: Willow Capital"),
                    hit("Willow Capital", "Experience: Willow Capital...")):
            with self.subTest(row=row):
                self.assertNotIn("employment_lead", profiles(row))

    def test_exact_and_brand_leads_are_distinct(self):
        broad = profiles(hit("Willow India", "Experience: Willow India · Location: Mumbai"))
        self.assertEqual(broad["employment_lead"]["basis"], "brand")
        self.assertFalse(broad["candidate"])
        regional = profiles(hit("MBA Candidate | Willow Capital India LLP", "Experience: Willow Capital in India"))
        self.assertEqual(regional["employment_lead"]["basis"], "regional")
        self.assertFalse(regional["employment_lead"]["role_mentions"])

    def test_disputed_titles_are_scoped_to_the_same_profile(self):
        row = hit("Vice President - Willow Capital Limited",
                  "Moderator Amy Roy, Director - Investment Banking at Willow Capital for the panel.")
        lead = profiles(row)["employment_lead"]
        self.assertTrue(lead["title_conflict"])
        self.assertEqual(len(lead["role_mentions"]), 2)
        for text in ("Amy Roy, Director at Willow Capital Partners", "Bea Roy, Director at Willow Capital"):
            self.assertFalse(profiles(dict(row, description=text))["employment_lead"]["title_conflict"])

    def test_past_roles_are_marked(self):
        lead = profiles(hit("Vice President - Willow Capital", "Willow Capital Nov 2020 - Jan 2024"))["employment_lead"]
        self.assertTrue(lead["historical"])

    def test_multiple_titles_in_one_profile_cannot_resolve_a_promotion(self):
        first = hit("Vice President - Willow Capital")
        second = hit("Director at Willow Capital Ltd.")
        for pair in ((first, second), (second, first)):
            self.assertTrue(profiles(*pair)["employment_lead"]["title_conflict"])

    def test_equivalent_title_wordings_do_not_create_a_dispute(self):
        lead = profiles(hit("Vice President - Willow Capital"), hit("VP at Willow Capital"))["employment_lead"]
        self.assertFalse(lead["title_conflict"])
        self.assertEqual(len(lead["role_mentions"]), 2)

    def test_existing_identity_hold_suppresses_leads(self):
        b = dict(fields={"title": {}, "education": {}}, conflict=True)
        bundle = resolve(NAME, FIRM, None, b, [hit()])
        self.assertNotIn("employment_lead", bundle["linkedin"])
        self.assertFalse(bundle["identity"]["verified"])

    def test_unrelated_widget_is_not_identity_evidence(self):
        row = hit("Student", "People also viewed: Amy Roy · Experience: Willow Capital")
        bundle = resolve(NAME, FIRM, None, dict(fields={"title": {}, "education": {}}), [row])
        self.assertFalse(bundle["linkedin"]["candidate"])
        self.assertFalse(bundle["identity"]["sources"])
