from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from .directory_brave import page_signals, read_before_choice
from .directory_identity import resolve
from .directory_sources import linkedin_profiles

CONTACT = {"name": "Hema Roy", "firm": "Willow Capital"}
URL = "https://www.linkedin.com/in/hema-roy/"
HIT = dict(url=URL, title="Hema Roy - Vice President - Willow Capital Limited", description="")
PAGE = "https://www.willowcapital.com/team/hema-roy"
BODY = b"<p>Hema Roy is Director at Willow Capital. Hema Roy holds an MBA.</p>"


class AdaptiveTests(TestCase):
    def test_dash_role_exact_employer_only(self):
        def candidate(title):
            return linkedin_profiles("Hema Roy", "Willow Capital", [dict(HIT, title=title)])["candidate"]
        self.assertEqual(candidate(HIT["title"]), URL)
        self.assertIsNone(candidate(HIT["title"] + " Partners"))
        self.assertIsNone(candidate("Hema Roy - Former Director - Willow Capital"))

    def test_conflicting_owner_blocks_even_anchored_url(self):
        bundle = dict(links=[URL], fields={"title": {PAGE: "Director"}, "education": {}})
        resolve("Hema Roy", "Willow Capital", None, bundle,
                [HIT, dict(HIT, title="Other Person - Director at Willow Capital")])
        self.assertTrue(bundle["conflict"])
        self.assertIsNone(bundle["linkedin"]["candidate"])
        self.assertFalse(bundle["fields"]["title"])

    def test_page_signal_never_promotes_a_field(self):
        bundle = {}
        hints = page_signals(CONTACT, {PAGE: BODY}, bundle)
        self.assertTrue(hints["role"] and hints["education"])
        self.assertNotIn("fields", bundle)
        wrong = BODY.replace(b"Willow Capital", b"Someone Else")
        self.assertFalse(page_signals(CONTACT, {PAGE: wrong}, {})["role"])

    def test_read_one_then_reuse(self):
        store = SimpleNamespace(page_stamps={}, early_attempts=set(), get=Mock(return_value=(1, "ok", BODY)))
        store.page = Mock(side_effect=lambda url, reader: store.page_stamps.update({url: 1}))
        hits = [HIT, dict(HIT, url=PAGE), dict(HIT, url=PAGE+"-2")]
        for _ in range(2):
            self.assertTrue(read_before_choice(store, CONTACT, hits, {})["role"])
        self.assertEqual(store.page.call_count, 1)
        self.assertEqual(store.page.call_args.args[0], PAGE)

    def test_multiple_levels_force_review(self):
        bundle = {}
        page_signals(CONTACT, {PAGE: BODY, PAGE+"2": BODY.replace(b"Director", b"Partner")}, bundle)
        self.assertTrue(bundle["title_conflict"])

    def test_namesakes_and_conflicts_restrict_planner_menu(self):
        from unittest.mock import patch
        from .directory_brave import plan
        store = SimpleNamespace(pi_led=True, planner_model="qwen3:4b", once=lambda k, i, f: f())
        with patch("ai_orchestrator.directory_pi.choose", return_value=("independent", "pi")) as choose:
            plan(store, CONTACT, [], {"linkedin": {"ambiguous": True}})
            self.assertEqual(set(choose.call_args.args[1]), {"employer", "independent"})
            plan(store, CONTACT, [], {"title_conflict": True})
            self.assertEqual(set(choose.call_args.args[1]), {"employer", "independent"})

    def test_stop_when_complete(self):
        from .directory_brave import plan
        store = SimpleNamespace(pi_led=True, planner_model="qwen3:4b", once=lambda k, i, f: f())
        choice = plan(store, CONTACT, [], {"linkedin": {"candidate": URL},
            "identity": {"status": "employer supported"}, "grounded": {"title": {"value": "Partner", "url": PAGE}},
            "pageSignals": {"linked": True}})
        self.assertEqual(choice["action"], "stop")

    def test_blank_title_does_not_imply_another_owner(self):
        result = linkedin_profiles("Hema Roy", "Willow Capital", [HIT, dict(HIT, title="")])
        self.assertEqual(result["candidate"], URL)
