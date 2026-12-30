import unittest

from .education_leads import education_leads
from .evidence import Source

CONTACT = {"name": "Ria Das", "firm": "Elm Capital"}
PROFILE = "https://www.linkedin.com/in/ria-das/"


def snippet(text, url=PROFILE, person="Ria Das", kind="snippet"):
    return Source(kind, url, f"{person} - Elm Capital | LinkedIn {text}", 1)


class EducationTests(unittest.TestCase):
    def test_preserves_complete_field_only(self):
        quote = "Education: Government Law College, Mumbai"
        row = snippet(f"Experience: Elm Capital · {quote} · Location: Mumbai…")
        sources = [snippet("No data", "https://example.org"), row]
        self.assertEqual(
            education_leads(CONTACT, sources, 2),
            [
                {
                    "source": 2,
                    "institution": "Government Law College, Mumbai",
                    "quote": quote,
                }
            ],
        )

    def test_ignores_inferences_and_truncation(self):
        for text in (
            "MBA, University of Mumbai",
            "Education: CA Finalist",
            "Education: MBA",
            "Education: Jamnalal Bajaj Institute of…",
            "Education: University of Mum...",
            "Education: University of",
            "Education: Elm University · Education: Oak College",
            "Mira Roy · Education: University of Mumbai",
            "Mira Roy · Experience: Elm Capital · Education: Oak University",
            "Mira Roy - Analyst · Experience: Elm Capital · Education: Oak College",
            "Education: Elm University | Education: Oak College",
            "People also viewed Mira Roy · Education: University of Mumbai",
            "Other profiles · Similar profiles · Education: University of Mumbai",
        ):
            with self.subTest(text=text):
                self.assertEqual(education_leads(CONTACT, [snippet(text)], 1), [])

    def test_profile_scope_and_disputes(self):
        text = "Education: University of Mumbai"
        row = snippet(text)
        for index in (None, False, -1, 0, 2):
            self.assertEqual(education_leads(CONTACT, [row], index), [])
        for other in (
            snippet(text, person="Mira Roy"),
            snippet(text, PROFILE.rstrip("/") + "2"),
        ):
            self.assertEqual(education_leads(CONTACT, [row, other], 1), [])
        self.assertEqual(education_leads(CONTACT, [snippet(text, kind="page")], 1), [])
        self.assertEqual(
            education_leads(CONTACT, [snippet("No education"), row], 1), []
        )


class ProfileFallbackTests(unittest.TestCase):
    lead = snippet("Experience: Elm Capital · Location: Mumbai")
    school = "MET’s Asian Management Development Institute"
    complete = (
        f"Experience: Elm Capital Limited · Education: {school} · Location: Mumbai"
    )

    def test_same_id_and_matching_experience_preserve_the_real_source(self):
        regional = "https://in.linkedin.com/in/RIA-DAS"
        other = snippet(self.complete, regional)
        sources = [self.lead, snippet("No data", "https://example.org"), other, other]
        self.assertEqual(
            education_leads(CONTACT, sources, 1),
            [
                {
                    "source": 3,
                    "institution": self.school,
                    "quote": "Education: " + self.school,
                }
            ],
        )

    def test_fallback_must_match_headline_owner_employer_and_identity(self):
        for other in (
            snippet(self.complete, PROFILE.rstrip("/") + "-2"),
            snippet(self.complete, person="Ria Das Kumar"),
            snippet(self.complete, person="Mira Roy"),
            snippet(self.complete, kind="page"),
            snippet(
                self.complete.replace("Elm Capital Limited", "Elm Capital Partners")
            ),
            snippet(self.complete.replace("Elm Capital Limited", "Other Firm")),
            snippet("Education: " + self.school),
            snippet("Mira Roy · Experience: Elm Capital · Education: " + self.school),
            snippet("People also viewed Mira Roy · " + self.complete),
            snippet("Experience: Elm Capital · Education: MET’s Asian Institute…"),
            Source(
                "snippet",
                PROFILE,
                "Ria Das - VP at Elm Capital | LinkedIn " + self.complete,
                1,
            ),
        ):
            with self.subTest(text=other.text):
                self.assertEqual(education_leads(CONTACT, [self.lead, other], 1), [])

    def test_conflicting_complete_schools_are_not_resolved_by_search_order(self):
        first = snippet(self.complete)
        second = snippet(self.complete.replace(self.school, "University of Mumbai"))
        for sources in ([first, second], [second, first], [self.lead, first, second]):
            self.assertEqual(education_leads(CONTACT, sources, 1), [])

    def test_no_qualification_or_multiple_schools_in_single_institution(self):
        for school in (
            "University",
            "Business School",
            "College Graduate",
            "MBA - Elm University",
            "Elm University and Oak College",
            "Elm University / Oak College",
            "Elm University. Mira Roy is a director",
            "University of Mumbai, 2018 - 2021",
            "Elm University - MBA",
            "College Diploma",
            "Engineering College",
            "Unknown College",
            "High School",
            "Oak University - Mira Roy",
            "Oak College, Mira Roy",
            "Oak College (London",
        ):
            with self.subTest(school=school):
                self.assertEqual(
                    education_leads(CONTACT, [snippet("Education: " + school)], 1), []
                )

    def test_location_parentheses_and_proper_names_survive(self):
        for school in (
            "The Institute of Chartered Accountants of India",
            "Lovely Professional University (LPU)",
            "University of Mumbai",
            "St. Xavier’s College, Mumbai",
            "IIT Bombay",
            "IIM Ahmedabad",
        ):
            text = "Experience: Elm Capital · Education: " + school
            with self.subTest(school=school):
                rows = education_leads(CONTACT, [snippet(text)], 1)
                self.assertEqual([e["institution"] for e in rows], [school])
