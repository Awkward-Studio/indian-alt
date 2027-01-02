from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from .directory_brave import Memory, plan, ranked_pages, run
from .directory_economy import restrict, verified_profile
from .directory_team import review_stop, team_facts
from .directory_verification import verify

CONTACT = dict(name="Ada Roy", firm="Atlas Merchant Bank Ltd.", id="a")
TEAM = "https://www.orion.com/teams"
HIT = dict(url=TEAM, title="Orion | Our people", description="Meet our team")
BODY = b"""<title>Orion</title><div><h3>Ada Roy (Senior Vice President)</h3>
<p>She previously worked with Atlas Merchant Bank and Rose Capital.</p>
<p>She holds an MBA from Example University.</p></div>
<div><h3>Mia Ray</h3><p>She holds a Master of Science.</p></div>"""
PROFILE = "https://www.linkedin.com/in/ada-roy-78/"


class TeamTests(TestCase):
    def test_identity_queries(self):
        store = SimpleNamespace(once=lambda kind, key, fn: fn())
        first = plan(store, CONTACT, [], {})
        self.assertEqual(first["query"], '"Ada Roy" "atlas merchant bank"')
        self.assertEqual(plan(store, dict(CONTACT, firm="Atlas Pvt. Ltd."), [], {})["query"],
                         '"Ada Roy" "atlas private limited"')
        for bundle in [{}, {"conflict": True}, {"title_conflict": True}, {"change_leads": [1]}]:
            options = restrict(first["query"], bundle, [first], domain="atlasmerchantbank.com")
            self.assertTrue(options)
            for query in options.values():
                self.assertIn(first["query"], query)

    def test_profile_scope(self):
        b = dict(identity={"verified": True, "status": "profile linked"}, links=[PROFILE],
                 linkedin={"candidate": PROFILE})
        self.assertEqual(verified_profile(b), PROFILE)
        menu = restrict('"Ada Roy" "atlas merchant bank"', b, [{"query": "first"}])
        self.assertIn("site:linkedin.com/in/ada-roy-78/", menu["profile"])
        for unsafe in [dict(conflict=True), dict(links=[PROFILE, PROFILE+"2/"]),
                       dict(links=[PROFILE, PROFILE.rstrip("/")+"2/"]),
                       dict(identity={}), dict(linkedin={"ambiguous": True})]:
            self.assertIsNone(verified_profile({**b, **unsafe}))

    def test_card_without_named_snippet(self):
        named = dict(url="https://example.com/ada", title="Ada Roy - Director", description="")
        self.assertEqual(ranked_pages(CONTACT, [named, HIT])[0], TEAM)
        v = verify(dict(contact=CONTACT, documents=[]), [HIT], {TEAM: BODY})
        self.assertFalse(v["automatic_update"])
        self.assertEqual(v["status"], "employer transition")
        fact, = v["biographies"]
        self.assertEqual(fact["role"], "Senior Vice President")
        self.assertEqual(fact["education"], ["MBA from Example University"])
        self.assertEqual(fact["history"], ["Atlas Merchant Bank and Rose Capital"])

    def test_namesake_and_neighbor_do_not_establish_move(self):
        for body in (BODY.replace(b"Ada Roy", b"Ada Roy Smith"),
                     BODY.replace(b"Merchant Bank", b"Merchant Bank Partners"),
                     BODY.replace(b"She previously", b"</div><div><h3>Mia Ray</h3>She previously"),
                     BODY.replace(b"She previously", b"Mia Ray previously"),
                     BODY.replace(b"Orion", b"Something else")):
            self.assertFalse(team_facts(CONTACT, [HIT], {TEAM: body}, []))
        self.assertFalse(team_facts(CONTACT, [HIT], {"https://wrong.com/team": BODY}, []))

    def test_incomplete_qualification(self):
        body = BODY.replace(b"MBA from", b"MBA candidate status at")
        facts = team_facts(CONTACT, [HIT], {TEAM: body}, [])
        self.assertFalse(facts[0]["education"])

    def test_designation_disagreement(self):
        b = {"grounded": {"title": {"value": "VP"}}}
        facts = [dict(transition=False, role=r) for r in ("Vice President", "SVP")]
        self.assertEqual(review_stop(b, facts), "designation for review")
        self.assertTrue(b["title_conflict"])
        self.assertFalse(b["grounded"])

    def test_move_halts_before_second_paid_search(self):
        with TemporaryDirectory() as tmp:
            store = Memory(Path(tmp))
            self.addCleanup(store.db.close)
            store.adaptive = store.economy = True
            store.paid_limit = 2
            store.search_error = None
            with (patch.object(store, "search", return_value=[HIT]) as search,
                  patch.object(store, "pace"),
                  patch("ai_orchestrator.directory_brave.read_public", return_value=("ok", BODY)),
                  patch("ai_orchestrator.directory_brave.collect", return_value=dict(
                      fields={"title": {}}, conflict=False)),
                  patch("ai_orchestrator.directory_brave.analyze", return_value=dict(
                      documents=[], claims=[], role_evidence=[]))):
                result, = run(store, [CONTACT])
            search.assert_called_once_with('"Ada Roy" "atlas merchant bank"')
            self.assertEqual(result["selected"]["stop_reason"], "employer transition for review")
            self.assertTrue(result["resolution"]["hold"])

    def test_second_turn_reuses_verified_identity_then_stops_on_conflict(self):
        with TemporaryDirectory() as tmp:
            store = Memory(Path(tmp))
            self.addCleanup(store.db.close)
            store.economy = store.pi_led = store.adaptive = True
            store.paid_limit = 2
            store.search_error = None
            first = dict(conflict=False, fields={"title": {}}, links=[PROFILE],
                         identity={"verified": True, "status": "profile linked"})
            second = dict(conflict=True, fields={"title": {}})
            hit = dict(url=PROFILE, title="Ada Roy", description="Atlas Merchant Bank")
            with (patch.object(store, "search", return_value=[hit]) as search,
                  patch("ai_orchestrator.directory_pi.choose", side_effect=[
                      ("biography", "single"), ("profile", "pi")]),
                  patch("ai_orchestrator.directory_brave.collect", side_effect=[first, second]) as collect,
                  patch("ai_orchestrator.directory_brave.analyze", return_value=dict(
                      documents=[], claims=[], role_evidence=[]))):
                result, = run(store, [CONTACT])
            self.assertEqual(collect.call_args_list[1].args[3], PROFILE)
            self.assertIn('site:linkedin.com/in/ada-roy-78/ "Ada Roy" "atlas merchant bank"',
                          search.call_args_list[1].args[0])
            self.assertTrue(result["resolution"]["hold"])
            self.assertTrue(result["incomplete"])
