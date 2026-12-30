import unittest
from unittest.mock import patch

from .next_checks import Selection, options, plan, signature


def row(state="lead", status="lead"):
    return dict(
        contact=dict(name="Ria Das", firm="Elm Capital Pvt. Ltd. (old)"),
        status=status,
        next_step="Review primary evidence.",
        fields={
            "firm": dict(source=2, state=state, value="KPMG", quote="Ria Das Partner"),
            "designation": dict(source=2, state="listed", quote="Ria Das Partner"),
        },
    )


class TestDrafts(unittest.TestCase):
    def test_stops_on_conflicts_and_completed_reviews(self):
        for status in ("conflict", "identity_hold", "page_match", "move_review"):
            result, calls = plan(row(status=status), [], None, None, True)
            self.assertFalse(result["query"])
            self.assertFalse(result["sent"])
            self.assertEqual(calls, 0)

    def test_deduplicate_reordered_aliases_and_stops_if_no_incremental_query(self):
        self.assertEqual(
            signature("Elm Capital Ria Das leadership team"),
            signature("Ria Das Elm Capital Ltd people"),
        )
        all_queries = options(row(), [], 2026)
        self.assertTrue(all_queries)
        self.assertFalse(options(row(), all_queries, 2026))
        self.assertFalse(
            options(row(), ["Ria Das Elm Capital team"], 2026) == all_queries
        )

    def test_sanitized_and_anchored(self):
        for query in options(row(), [], 2026):
            self.assertIn('"Ria Das"', query)
            self.assertIn('"elm capital"', query.lower())
            self.assertNotIn("old", query)
        case = row()
        case["contact"]["name"] = "Ria Das site:invalid.test"
        self.assertFalse(options(case, [], 2026))

    def test_possible_move_queries_require_publisher(self):
        queries = options(row("possible_move"), [], 2026)
        self.assertTrue(queries)
        self.assertTrue(all('"kpmg"' in q.lower() for q in queries))
        self.assertTrue(any("site:kpmg.com" in q for q in queries))

    def test_changes_and_wrong_evidence_are_blocked(self):
        queries = options(row(), [], 2026)
        for text, evidence, expected in [
            ("", 0, "stop"),
            ("wrong", 2, "invalid_query"),
            (queries[0], 13, "invalid_citation"),
            (queries[0], 2, "draft"),
        ]:
            reply = Selection(query=text, evidence=evidence)
            with patch(
                __package__ + ".next_checks.select_draft", return_value=(reply, 1)
            ):
                result, calls = plan(row(), [], None, None, False, 2026)
            self.assertEqual(result["decision"], expected)
            self.assertEqual(bool(result["query"]), expected == "draft")
            self.assertEqual(calls, 2 if expected == "draft" else 1)
            self.assertFalse(result["sent"])
            self.assertEqual(result["paid"], 0)

    def test_query_position_bias_stops_the_draft(self):
        def first(row, choices, *args):
            return Selection(query=choices[0], evidence=0), 1

        with patch(__package__ + ".next_checks.select_draft", side_effect=first):
            result, calls = plan(row(), [], None, None)
        self.assertEqual(calls, 2)
        self.assertEqual(result["decision"], "unstable")
        self.assertFalse(result["query"])
