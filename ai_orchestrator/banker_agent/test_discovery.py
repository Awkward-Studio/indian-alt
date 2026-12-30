import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .discovery import assess, discover, offered_pages
from .evidence import Source
from .model import Brain
from .report import observation
from .research import Case, Ledger

PERSON = {"name": "Ria Das", "firm": "Elm Capital", "id": "abc"}
URL = "https://elmcapital.com/team/"
SEARCH = {
    "action": "search",
    "page": 0,
    "query": "Ria Das Elm Capital",
    "reason": "Locate team",
}
READ = {"action": "read", "page": 1, "query": "", "reason": "Check card"}


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Ledger(Path(temp.name), live=True, cap=1)
        self.addCleanup(self.db.db.close)
        self.db.pace = lambda *a: None
        self.case = Case(PERSON, self.db, {})

    def run_steps(self, *steps):
        replies = iter(steps)
        return discover(
            self.case, Brain(self.db, "test", lambda *args: json.dumps(next(replies)))
        )

    def test_search_then_open_without_extracting_title(self):
        response = {"web": {"results": [{"url": URL, "title": "Ria Das, Elm Capital"}]}}
        with (
            patch("ai_orchestrator.banker_agent.research.config", return_value="test"),
            patch("requests.get") as get,
            patch(
                "ai_orchestrator.banker_agent.research.read_resource",
                return_value=("ok", b"Ria Das Partner"),
            ),
        ):
            get.return_value.status_code = 200
            get.return_value.json.return_value = response
            r = self.run_steps(
                SEARCH, {"worthwhile": True, "reason": "First query"}, READ
            )
        self.assertEqual(get.call_count, 1)
        self.assertEqual(r["status"], "employer_page")
        self.assertEqual(r["paid"], 1)
        self.assertIsNone(observation(r))
        self.assertFalse(r["title"])
        self.assertFalse(self.db.remaining_paid("another"))
        self.assertEqual(assess(Case(PERSON, self.db, {}))[0], "snippet_lead")

    def test_unrelated_name_and_linked_bio(self):
        self.case.sources.append(
            Source("page", "https://example.org/", "Ria Das author", 1)
        )
        self.assertEqual(assess(self.case)[0], "name_only")
        self.case.sources.append(
            Source(
                "page", "https://example.org/", "Ria Das previously at Elm Capital", 1
            )
        )
        self.assertEqual(assess(self.case), ("linked_page", [2]))

    def test_declined_query_and_invalid_page_stop(self):
        with patch("requests.get") as get:
            r = self.run_steps(
                SEARCH,
                {"worthwhile": False, "reason": "Too broad"},
                dict(READ, page=999),
            )
        get.assert_not_called()
        self.assertEqual(r["stop"], "no progress")
        self.assertEqual(r["paid"], 0)

    def test_directory_navigation_is_not_a_profile(self):
        self.case.offer("https://example.org/about-us", "Employer site link")
        self.case.offer("https://example.org/people/ria-das", "Employer site link")
        self.case.offer(URL, "Employer site link")
        self.case.offer(
            "https://example.org/stock/123", "Elm Capital financial results"
        )
        self.assertCountEqual(
            offered_pages(self.case), [URL, "https://example.org/people/ria-das"]
        )

    def test_finish_cannot_turn_an_unread_page_into_evidence(self):
        self.case.offer(URL, "Recorded employer")
        with patch(
            "ai_orchestrator.banker_agent.research.read_resource",
            return_value=("ok", b"Ria Das Director"),
        ) as read:
            result = self.run_steps(dict(READ, action="finish"))
        read.assert_called_once()
        self.assertEqual(result["status"], "employer_page")
        self.assertEqual(result["paid"], 0)

    def test_profile_column_skips_other_people(self):
        from dataclasses import asdict

        from .report import profile_lead

        urls = ["https://linkedin.com/in/someone", "https://linkedin.com/in/ria-das"]
        items = [
            asdict(Source("snippet", url, text, 1))
            for url, text in zip(
                urls,
                ["Another Person, related Ria Das", "Ria Das Elm Capital"],
                strict=True,
            )
        ]
        self.assertEqual(
            profile_lead({"contact": PERSON, "evidence": items})[0], urls[1]
        )

    def test_no_allowance(self):
        self.db.live = False
        self.assertEqual(self.run_steps()["status"], "unresolved")


class ProfileAttributionTests(unittest.TestCase):
    url = "https://www.linkedin.com/in/ria-das/"
    alternate = "https://in.linkedin.com/in/RIA-DAS"

    def example(self, *rows, **overrides):
        from types import SimpleNamespace

        return SimpleNamespace(
            c=dict(PERSON, **overrides),
            sources=[Source("snippet", u, text, 1) for u, text in rows],
        )

    def test_duplicate_country_url_resolves_once(self):
        from .discovery import profile_match, shared_profile_ids

        a = self.example(
            (self.url, "Ria Das - Elm Capital"),
            (self.alternate, "Ria Das - Director at Elm Capital"),
        )
        self.assertEqual(profile_match(a), (1, False))
        self.assertEqual(shared_profile_ids([a, a]), set())
        self.assertEqual(assess(a), ("snippet_lead", [1]))

    def test_reused_profile_has_two_owners(self):
        from .discovery import profile_match

        case = self.example(
            (self.url, "Ria Das - Elm Capital"),
            (self.alternate, "Mira Roy - Director at Elm Capital"),
        )
        self.assertEqual(profile_match(case), (None, True))
        self.assertEqual(assess(case)[0], "name_only")

    def test_shared_across_contacts(self):
        from .discovery import profile_match, shared_profile_ids

        first = self.example((self.url, "Ria Das - Elm Capital"))
        second = self.example(id="another", name="Mira Roy", profile=self.alternate)
        disputed = shared_profile_ids([first, second])
        self.assertEqual(disputed, {self.url})
        self.assertEqual(profile_match(first, disputed), (None, True))

    def test_competing_profiles_require_anchor(self):
        from .discovery import profile_match

        case = self.example(
            (self.url, "Ria Das - Elm Capital"),
            (self.url.rstrip("/") + "2", "Ria Das - Partner at Elm Capital"),
        )
        self.assertEqual(profile_match(case), (None, True))
        self.assertEqual(assess(case)[0], "name_only")
        case.c["profile"] = self.alternate
        self.assertEqual(profile_match(case), (1, False))

    def test_profile_prefix_and_related_people_are_not_matches(self):
        from .discovery import profile_match

        for text in (
            "Ria Das Kumar - Elm Capital",
            "Ria Das - Elm Capital Partners",
            "Ria Das - Elm Capital…",
            "Ria Das - Other | LinkedIn People also viewed · Experience: Elm Capital",
            "Ria Das - Other | LinkedIn Others named Ria Das - Elm Capital",
        ):
            with self.subTest(text=text):
                case = self.example((self.url, text))
                self.assertIsNone(profile_match(case)[0])
                self.assertNotEqual(assess(case)[0], "snippet_lead")

    def test_alternate_labels_are_discovery_hints_only(self):
        from .discovery import employer_hints

        name = "Willow Corporate Services Pvt Ltd (North)"
        self.assertIn("willow group", employer_hints(name))
        case = self.example((self.url, "Ria Das - Willow Group | LinkedIn"), firm=name)
        self.assertEqual(assess(case), ("snippet_lead", [1]))
        case.sources = [
            Source("page", "https://willowgroup.com/team", "Ria Das Director", 1)
        ]
        self.assertEqual(assess(case)[0], "name_only")

    def test_ex_employer_and_issuer_tag_scope(self):
        case = self.example(
            ("https://example.org/people", "[Ex-Willow Capital] Ria Das Director"),
            ("https://example.org/tag/ria", "Ria Das Tag News Willow Capital staff"),
            ("https://example.org/story", "Willow Capital tells Ria Das of FE News"),
            firm="Willow Capital Global Advisory Ltd",
        )
        self.assertEqual(assess(case), ("snippet_lead", [1]))
        case.c["firm"] = "Willow Capital"
        case.sources = case.sources[1:]
        self.assertEqual(assess(case)[0], "name_only")

    def test_alternative_profile_does_not_replace_recorded_profile(self):
        from .discovery import profile_match

        case = self.example(
            (self.url, "Ria Das - Elm Capital"),
            profile="https://www.linkedin.com/in/ria-das-other/",
        )
        self.assertEqual(profile_match(case), (None, True))
        self.assertEqual(assess(case)[0], "name_only")

    def test_related_business_and_unrelated_alias_are_not_direct_evidence(self):
        case = self.example(
            (
                "https://example.org/profile",
                "Ria Das - Director at Elm Capital Partners",
            ),
            ("https://example.org/team", "Ria Das | Mira Roy at Elm Group"),
            ("https://example.org/team2", "Ria Das is Director. Mira Roy at Elm Group"),
            (self.url, "Ria Das - Vice President - Elm Capital Limited"),
        )
        self.assertEqual(assess(case), ("snippet_lead", [4]))
        case.c["firm"] = "Willow Capital"
        case.sources = [
            Source(
                "snippet",
                "https://example.org/team",
                "Ria Das is Director. Mira Roy at Willow Group",
                1,
            )
        ]
        self.assertEqual(assess(case)[0], "name_only")
