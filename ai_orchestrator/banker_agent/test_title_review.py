import unittest

from .title_review import apply, observation


class Titles(unittest.TestCase):
    def make(self, hosts):
        return {
            "contact": {"name": "Ria Das", "firm": "Elm Capital", "id": "test"},
            "automatic_update": False,
            "status": "lead",
            "evidence": [
                {
                    "kind": "snippet",
                    "text": "Ria Das - Director at Elm Capital",
                    "url": "https://" + h + "/ria",
                    "timestamp": 1,
                }
                for h in hosts
            ],
        }

    def test_distinct_sources(self):
        row = self.make(["example.org", "other.com"])
        apply(row)
        self.assertEqual(row["status"], "corroborated")
        self.assertEqual(observation(row)["proposed"], "Director")
        row["title"] = "Partner"
        self.assertIsNone(observation(row))

    def test_one_publisher(self):
        row = self.make(["www.example.org", "example.org"])
        apply(row)
        self.assertEqual(row["status"], "title_lead")
        self.assertIsNone(observation(row))

    def test_neighbor(self):
        row = self.make(["example.org", "other.com"])
        for item in row["evidence"]:
            item["text"] = "Sara Ray: Director at Elm Capital · Ria Das"
        apply(row)
        self.assertFalse(row["role_candidates"])

    def test_prior(self):
        row = self.make(["example.org", "other.com"])
        row["evidence"].append(
            dict(row["evidence"][0], text="Ria Das previously worked at Elm Capital.")
        )
        apply(row)
        self.assertEqual(row["status"], "conflict")
