from unittest import TestCase
from .paired_scoring import measure, contains


class ScoringTests(TestCase):
    def test_alias_and_boundaries(self):
        self.assertTrue(contains("Co-founder & CEO", ["chief executive officer|CEO"]))
        self.assertFalse(contains("Canadian", ["CA"]))

    def test_wrong_citation(self):
        result = {"title": "Partner", "title_source": 2}
        self.assertEqual(measure(result, ["Partner", "Director"], "title", ["partner"]), (True,False))

    def test_absent_and_abstention(self):
        result = {"title": "", "title_source": 0}
        self.assertEqual(measure(result, ["Director"], "title", ["partner"]), (False,False))
        self.assertEqual(measure(result, ["Partner"], "title", ["partner"]), (True,False))

    def test_requires_single_source(self):
        self.assertEqual(measure({"education":"MBA Somaiya", "education_source":1},
                                 ["MBA", "Somaiya"], "education", ["MBA","Somaiya"]), (False,False))
