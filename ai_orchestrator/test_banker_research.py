import unittest
from unittest.mock import Mock, patch

from .banker_research import Findings, Plan, queries, research


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.plan = Plan(profile="firm", focus="appointment")

    def test_query_scope(self):
        with self.assertRaises(ValueError):
            queries("Jane Doe site:foo.com", "Avendus", self.plan)
        with self.assertRaises(KeyError):
            queries("Jane Doe", "Unknown", self.plan)
        self.assertEqual(queries("Jane Doe", "Avendus", self.plan)[2], '"Jane Doe" "Avendus" appointment')

    @patch("ai_orchestrator.banker_research.time.sleep")
    @patch("ai_orchestrator.banker_research.search")
    def test_evidence(self, search, sleep):
        planner, extractor = Mock(), Mock()
        planner.run_sync.return_value.output = self.plan
        search.return_value = [
            dict(url="https://www.linkedin.com/in/different/", title="Different Person", description="Jane Doe"),
            dict(url="https://example.org/test?q=1", title="Jane Doe - Director")]
        extractor.run_sync.return_value.output = Findings(claims=[
            dict(field="designation", value="Director", source=0),
            dict(field="designation", value="Partner", source=0),
            dict(field="designation", value="Director", source=-1)])
        result = research("Jane Doe", "Avendus", planner, extractor)
        self.assertEqual(result["sources"], ["https://example.org/test"])
        self.assertEqual(result["rejected"], 2)
        self.assertEqual(len(result["claims"]), 1)

    def test_namesakes_stay_separate(self):
        from .banker_research import review
        data = review(dict(sources=["https://www.linkedin.com/in/a/", "https://www.linkedin.com/in/b/"],
                           claims=[dict(field="designation", value="VP", source=0),
                                   dict(field="education", value="MBA", source=1)]))
        self.assertEqual(data["status"], "multiple_profiles")
        self.assertEqual(data["evidence"][0]["candidate_fields"], {"designation": ["VP"]})
        self.assertEqual(data["evidence"][1]["candidate_fields"], {"education": ["MBA"]})

    def test_boilerplate_is_not_a_title(self):
        from .banker_research import review
        data = review(dict(sources=["https://www.linkedin.com/in/a/"],
                           claims=[dict(field="designation", value="1 billion members", source=0)]))
        self.assertEqual(data["filtered"], 1)
        self.assertEqual(data["status"], "no_supported_claims")
