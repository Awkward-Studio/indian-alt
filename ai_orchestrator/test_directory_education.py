from unittest import TestCase

from contacts.services.education_evidence import education_hold
from .directory_evidence import extract
from .directory_export import proposals
from .directory_extraction import Output
from .directory_report import render
from .directory_sync import choose_query


class EducationEvidenceTests(TestCase):
    url = "https://example.org/leadership"

    def test_education_screen(self):
        for text in ("An ICFAI alumnus", "IIT Delhi and IIM Bangalore",
                     "Attended Business School", "an alumna of Example University"):
            with self.subTest(text=text):
                self.assertEqual(education_hold(text), "affiliation_only")
        for title in ("MBA", "B.Com", "Master’s in Finance", "BMS", "Chartered Accountant",
                      "CFA", "B.Tech", "An alumna who earned an MBA"):
            with self.subTest(title=title):
                self.assertIsNone(education_hold(title))

    def test_clipped_or_unfinished_degree(self):
        for excerpt in ("She is pursuing an MBA.", "MBA candidate", "Did not complete an MBA"):
            self.assertEqual(education_hold("MBA", excerpt), "unconfirmed")
        self.assertIsNone(education_hold("MBA", "She earned an MBA. She is pursuing a PhD."))

    def test_affiliation_prompts_one_followup_and_preserves_title(self):
        person = dict(name="Ada Roy", type="BANKER", firm="Example Capital", id="1")
        bundle = dict(fields=dict(education={self.url: "Example College alumna"},
                                  title={self.url: "Director"}), checks=[], conflict=False)
        row = dict(name=person["name"], recorded_firm=person["firm"], selected=bundle,
                   contact=person, checked_at="2026-12-01", status="review")
        history, _ = choose_query(person, person["firm"], bundle, [])
        query, reason = choose_query(person, person["firm"], bundle, [history])
        self.assertEqual(reason, "confirm qualification")
        self.assertNotEqual(choose_query(person, person["firm"], bundle, [history, query])[0], query)
        extract(row, bundle, lambda _: Output(title="Director", title_source=1,
                                             education="", education_source=0))
        self.assertEqual(bundle["education_holds"][0]["reason"], "affiliation_only")
        self.assertIn("School affiliation only", render([row]))
        self.assertEqual([r["field"] for r in proposals([row])], ["designation"])
        # Stale checkpoints can contain a field approved by an earlier extractor.
        bundle["grounded"]["education"] = dict(value="Example College alumna",
                                               url=self.url, excerpt="Example College alumna")
        self.assertEqual([r["field"] for r in proposals([row])], ["designation"])
        self.assertNotIn("<strong>Education</strong>", render([row]))
