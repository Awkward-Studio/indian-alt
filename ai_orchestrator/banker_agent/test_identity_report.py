import unittest

from .identity_report import validate


def review():
    quote = "Ria Das Partner"
    return dict(
        contact={"id": "fixture"},
        automatic_update=False,
        paid=0,
        title="",
        status="page_hold",
        fields={
            "designation": dict(value="Partner", quote=quote, source=1),
            "firm": dict(state="listed", value="Elm Capital", quote=quote, source=1),
        },
        evidence=[dict(text=quote)],
        headline_claims=[],
        timing_leads=[],
        education=[],
        history=[],
        documents=[],
    )


class TestReviewIntegrity(unittest.TestCase):
    def test_rejects_invented_or_negative_citations(self):
        validate([review()])
        for changes in (
            {"source": 0},
            {"source": 2},
            {"source": True},
            {"quote": "Ria Das Director"},
            {"quote": ""},
        ):
            row = review()
            row["fields"]["designation"].update(changes)
            with self.assertRaises(ValueError):
                validate([row])

    def test_rejects_duplicate_and_paid_output(self):
        with self.assertRaises(ValueError):
            validate([review(), review()])
        for changes in ({"paid": 1}, {"automatic_update": True}, {"title": "Partner"}):
            with self.assertRaises(ValueError):
                validate([dict(review(), **changes)])

    def test_no_actions_for_disputed_cases(self):
        row = review()
        row["status"] = "conflict"
        row["draft"] = dict(
            sent=False,
            paid=0,
            query="Ria Das Elm Capital",
            decision="draft",
            votes=[{}],
            source=None,
        )
        with self.assertRaises(ValueError):
            validate([row])

    def test_matching_inputs_required(self):
        from .identity_report import matched_rows

        row = review()
        self.assertEqual(list(matched_rows([row], [review()])), [(row, row)])
        row["evidence"] = [{"text": "Different passage"}]
        with self.assertRaises(ValueError):
            list(matched_rows([row], [review()]))

    def test_case_source_cannot_replace_missing_vote(self):
        row = review()
        row["fields"]["designation"]["state"] = "listed"
        row["draft"] = {
            "sent": False,
            "paid": 0,
            "query": "Ria Das Elm Capital",
            "decision": "draft",
            "votes": [{"evidence": 1}, {"evidence": 0}],
            "source": 1,
        }
        with self.assertRaises(ValueError):
            validate([row])
        row["draft"]["source"] = None
        validate([row])
