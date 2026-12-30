import unittest
from unittest.mock import patch

from .evidence import Source
from .lead_benchmark import challenges, excerpts, score
from .lead_review import IndependentHeadline, collect, spans

C = {"name": "Ria Das", "firm": "Elm Capital"}


def snippet(text, domain="example.com"):
    return Source("snippet", "https://" + domain + "/team", text, 1700000000)


def report(*ids):
    return dict(
        status="lead",
        discovery="snippet_lead",
        linked=list(ids),
        fields={"designation": {"state": "missing"}},
        title="",
        automatic_update=False,
    )


class TestLeads(unittest.TestCase):
    def test_pattern_challenge(self):
        results = score(challenges(), "patterns", None, True)
        self.assertEqual(90, len(results))
        self.assertFalse([r for r in results if r["label"] in ("incorrect", "missed")])

    def test_ambiguity_and_publisher_page(self):
        s = [snippet("Ria Das - Director at Elm Capital")]
        self.assertFalse(excerpts(C, s, dict(report(1), status="identity_hold")))
        self.assertFalse(excerpts(C, s, dict(report(1), page={"source": 1})))

    def test_duplicates_do_not_outvote_conflict(self):
        sources = [
            snippet("Ria Das - Partner at Elm Capital | One"),
            snippet("Ria Das - Partner at Elm Capital | Two", "example.net"),
            snippet("Ria Das - Director at Elm Capital", "example.org"),
        ]
        row = report(1, 2, 3)
        with patch(__package__ + ".lead_review.neutral_read") as check:
            claims, calls = collect(C, sources, row, None, None)
        self.assertEqual(calls, 0)
        check.assert_not_called()
        self.assertEqual(claims[0]["other_sources"], [2])
        self.assertEqual(row["status"], "conflict")
        self.assertFalse(row["fields"]["designation"]["value"])
        self.assertFalse(row["automatic_update"])

    def test_industry_label_and_recommendations_skip_inference(self):
        s = [
            snippet(
                "Ria Das - Investment Banking at Elm Capital | Others named Ria Das - VP at Elm Capital"
            )
        ]
        self.assertEqual(collect(C, s, report(1), None, None, True), ([], 0))

    def test_model_link_is_only_a_lead(self):
        s = [snippet("Ria Das - Director at Elm Group")]
        c = dict(C, firm="Elm Group")
        for name, company, title in [
            ("Ria Das", "Elm Group", "Director"),
            ("Ria Das", "Elm Advisory", "Director"),
            ("Ria", "Elm Group", "Director"),
            ("Ria Das", "Elm Group", "Senior Director"),
        ]:
            row = report(1)
            with patch(
                __package__ + ".lead_review.neutral_read",
                return_value=(
                    IndependentHeadline(name=name, company=company, position=title),
                    1,
                ),
            ):
                claims, _ = collect(c, s, row, None, None)
            self.assertEqual(
                row["fields"]["designation"]["state"],
                "headline_lead"
                if (name, company, title) == ("Ria Das", "Elm Group", "Director")
                else "missing",
            )
            self.assertIn(claims[0]["quote"], s[0].text)
            self.assertFalse(row["title"])

    def test_different_business_not_accepted(self):
        self.assertFalse(spans(C, "Ria Das - Partner at Elm Capital Partners"))
        self.assertFalse(spans(C, "Ria Das - Director at Elm Capital Management Ltd"))

    def test_secondary_snippet_can_dispute_publisher(self):
        row = report(1)
        row.update(
            status="page_hold", page=dict(employer=C["firm"], title="President - AIF")
        )
        s = [
            Source("page", "https://elmcapital.com/team", "Ria Das President - AIF", 1),
            snippet("Ria Das - Partner at Elm Capital"),
        ]
        claims, calls = collect(C, s, row, None, None, True)
        self.assertEqual(
            (row["status"], calls, claims[0]["source"]), ("conflict", 0, 2)
        )

    def test_prior_firm_does_not_dispute_move(self):
        row = report(1)
        row.update(
            status="page_hold", page=dict(employer="Acorn Ventures", title="Partner")
        )
        s = [snippet("Ria Das - Senior Associate at Elm Capital")]
        self.assertFalse(collect(C, s, row, None, None, True)[0])

    def test_unselected_profile_cannot_create_a_conflict(self):
        row = report(1)
        row.update(status="page_hold", page=dict(employer=C["firm"], title="President"))
        s = [
            Source(
                "snippet",
                "https://www.linkedin.com/in/ria-das",
                "Ria Das - Director at Elm Capital",
                1,
            )
        ]
        self.assertFalse(collect(C, s, row, None, None, True)[0])

    def test_multiple_appointments_must_match_both_organizations(self):
        from .lead_review import Appointment, PairRead, agrees_pair

        quote = "Ria Das is a Director at Ash Ventures and a Partner at Elm Capital."
        item = dict(quote=quote, title="Partner", employer="Elm Capital")
        pair = PairRead(
            person=C["name"],
            first=Appointment(position="Director", company="Ash Ventures"),
            second=Appointment(position="Partner", company="Elm Capital"),
        )
        self.assertTrue(agrees_pair(C, item, pair))
        self.assertFalse(
            agrees_pair(
                C,
                item,
                pair.model_copy(update={"first": pair.second, "second": pair.first}),
            )
        )
        self.assertFalse(
            agrees_pair(C, item, pair.model_copy(update={"person": "Riya Das"}))
        )

    def test_prior_heading_is_scoped_to_the_subject_and_firm(self):
        from .lead_review import prior_reference

        lead = dict(title="Director", employer="Elm Capital")
        passage = (
            "Ria Das - Professional history Former experience Elm Capital – Director"
        )
        self.assertEqual(prior_reference(C, [snippet(passage)], lead)["source"], 1)
        for text in [
            "Satya " + passage,
            passage.replace("Elm Capital", "Elm Capital Partners"),
            passage.replace("Director", "Associate Director"),
            passage.replace("history", "history People also viewed"),
        ]:
            self.assertIsNone(prior_reference(C, [snippet(text)], lead))

    def test_context_fallback_only_for_a_blank_or_shared_boundary(self):
        from .lead_review import assess_claim

        item = dict(
            title="Investment Banking Associate",
            employer="Elm Capital",
            quote="Ria Das - Investment Banking Associate at Elm Capital",
        )
        example = IndependentHeadline(
            name=C["name"],
            company="Elm Capital Investment Banking",
            position="Associate",
        )
        full = IndependentHeadline(
            name=C["name"], company="Elm Capital", position=item["title"]
        )
        with (
            patch(__package__ + ".lead_review.neutral_read", return_value=(example, 1)),
            patch(__package__ + ".lead_review.blind_read", return_value=(full, 1)),
        ):
            self.assertEqual(assess_claim(C, item, item["quote"], None, None), 2)
            self.assertEqual(item["model_link"], "transcribed")
        with patch(
            __package__ + ".lead_review.neutral_read",
            return_value=(full.model_copy(update={"company": "Oak Capital"}), 1),
        ):
            self.assertEqual(assess_claim(C, item, item["quote"], None, None), 1)
            self.assertEqual(item["model_link"], "disagrees")

    def test_end_markers_after_source_brand_block_open_lead(self):
        for c, text, expected in challenges():
            if expected:
                for suffix in (
                    " | Former employee",
                    " | 2014 - 2018",
                    " | Resigned in 2020",
                ):
                    self.assertFalse(spans(c, text + suffix))

    def test_modified_contact_or_ended_role_cannot_trigger_inference(self):
        from .lead_benchmark import mutations

        rows = score(mutations(), "adaptive", None, True)
        self.assertEqual(len(rows), 610)
        self.assertTrue(
            all(r["label"] == "withheld" and not r["local_calls"] for r in rows)
        )
