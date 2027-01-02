import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import directory_sync as sync


class DirectoryTests(TestCase):
    def test_size_bounds(self):
        for n in (0, 9, 21):
            with self.assertRaises(ValueError):
                sync.directory(n)

    @patch.object(sync, "search", return_value=[])
    def test_hard_budget(self, search):
        budget = sync.Budget(1)
        budget.lookup("one")
        with self.assertRaises(RuntimeError):
            budget.lookup("two")
        search.assert_called_once_with("one")

    @patch.object(sync, "resident", return_value=[])
    @patch.object(sync, "build_agents", return_value=(None, None))
    @patch.object(sync, "enrich", return_value={"status": "review"})
    def test_checkpoint(self, enrich, agents, resident):
        rows = [dict(id=i, name="Jane Doe", type="BANKER", firm="Acme", profile=None) for i in range(3)]
        rows[2]["name"] = "Acme Contact"
        with TemporaryDirectory() as root:
            path = Path(root) / "sample.json"
            sync.run(rows, path, 1, sync.Budget(3), False)
            self.assertEqual([r["status"] for r in json.loads(path.read_text())],
                             ["review", "pending", "invalid_name"])
            sync.run(rows, path, 10, sync.Budget(30), False)
            sync.run(rows, path, 10, sync.Budget(30), False)
            self.assertEqual(enrich.call_count, 2)
            rows[0]["firm"] = "New Firm"
            sync.run(rows, path, 10, sync.Budget(30), False)
            self.assertEqual(enrich.call_count, 3)

    @patch.object(sync, "research")
    def test_profile_conflict(self, research):
        research.return_value = dict(sources=["https://www.linkedin.com/in/b/"], claims=[])
        row = dict(name="Jane Doe", firm="Acme", profile="https://www.linkedin.com/in/a/")
        data = sync.enrich(row, (None, None), sync.Budget(3))
        self.assertEqual(data["status"], "profile_conflict")
        self.assertFalse(data["identity_verified"])

    def test_placeholder(self):
        self.assertFalse(sync.eligible({"name": "Project Example"}))

    def test_render(self):
        from .directory_report import render
        html = render([dict(contact=dict(name="<script>", firm="Acme"), status="review",
                            evidence=[dict(url="javascript:alert(1)", candidate_fields={})])])
        self.assertNotIn("<script>", html)
        self.assertNotIn("javascript:", html)

    def test_typo_is_separate_and_requires_employer_domain(self):
        result = {}
        rows = [{"url": "https://dcadvisory.com.fake/team/mira-shaah/"}]
        sync.recovery(rows, "Mira Shaha", "DC Advisory", result)
        self.assertNotIn("possible_spelling", result)
        rows = [{"url": "https://www.dcadvisory.com/team/mira-shahha/?ref=promo"}]
        sync.recovery(rows, "Mira Shaha", "DC Advisory", result)
        self.assertEqual(result["possible_spelling"]["name"], "Mira Shahha")
        self.assertNotIn("?", result["possible_spelling"]["url"])

    @patch("ai_orchestrator.banker_research.time.sleep")
    def test_fallback_only_when_empty(self, sleep):
        from unittest.mock import Mock
        planner, extractor = Mock(), Mock()
        planner.run_sync.return_value.output.model_dump.return_value = {}
        lookup = Mock(return_value=[])
        sync.research("Jane Shah", "Avendus", planner, extractor, query_builder=sync.directory_queries,
                      lookup=lookup, fallback=sync.recovery)
        self.assertEqual(lookup.call_args_list[2].args[0], "Jane Shah Avendus")
        extractor.run_sync.assert_not_called()

    def test_namesake_does_not_count(self):
        row = dict(name="Jane Doe", firm="Acme", profile=None)
        data = dict(status="review", evidence=[dict(url="https://example.org",
                    candidate_fields={"employer": ["AcmeX"]})])
        self.assertFalse(sync.assess(row, data)["supported_candidate"])
        self.assertEqual(data["status"], "identity_unconfirmed")

    def test_deep_queries(self):
        queries = sync.directory_queries("Jane Doe", "Acme", None)
        self.assertEqual(len(queries), 5)
        self.assertIn("designation", queries[3])
        self.assertIn("education", queries[4])
        self.assertTrue(all('"Jane Doe" "Acme"' in q for q in queries))
