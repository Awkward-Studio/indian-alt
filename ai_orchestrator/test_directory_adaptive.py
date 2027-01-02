from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .directory_benchmark import QueryArchive
from .directory_brave import MissingReceipt, person_text, run
from .directory_economy import restrict
from .directory_navigation import scoped_hits
from .directory_team import background
from .directory_timeline import build
from .directory_verification import follow_up, verify

PERSON = dict(id="1", name="Ada Roy", firm="Willow Capital")
PROFILE = "https://www.linkedin.com/in/ada-roy/"
HIT = dict(url=PROFILE, title="Ada Roy - Director at Elm Bank",
           description="Previously worked at Willow Capital.")


class AdaptiveTests(TestCase):
    def test_anchor_rejects_namesake(self):
        c = dict(PERSON, profile=PROFILE.replace("roy", "roy-2"))
        v = verify(dict(contact=c, documents=[]), [HIT], {})
        self.assertEqual(v["excluded"], [PROFILE])
        self.assertFalse(v["moves"])
        self.assertIsNone(follow_up(c, [HIT], []))

    def test_conflicting_owners_across_profile_variants(self):
        other = dict(HIT, title="Eva Roy - Director", url=PROFILE.replace("www.", "in."))
        self.assertFalse(list(scoped_hits(PERSON, [HIT, other])))

    def test_unique_move_search_keeps_both_banks(self):
        choice = follow_up(PERSON, [HIT], [])
        self.assertTrue(choice["basis"]["unique_move"])
        for text in ('"Ada Roy"', '"willow capital"', '"Elm Bank"'):
            self.assertIn(text, choice["query"])
        other = dict(HIT, title="Ada Roy - Director at Oak Bank", url="https://example.org/ada")
        self.assertIsNone(follow_up(PERSON, [HIT, other], []))

    def test_title_gap_targets_employer_only(self):
        b = dict(identity={"status": "employer supported"})
        options = restrict('"Ada Roy" "willow capital"', b, [{"query": "first"}], domain="willow.com")
        self.assertEqual(list(options), ["employer"])
        self.assertIn("site:willow.com", options["employer"])
        b["linkedin"] = {"owner_conflict": True}
        self.assertFalse(restrict("x", b, [{"query": "first"}]))

    def test_end_is_reviewed_unless_same_profile_has_later_open_role(self):
        report = dict(contact=PERSON, selected={})
        v = dict(findings=[], status="unresolved")
        hit = dict(HIT, description="Director Willow Capital Feb 2020 - May 2023")
        self.assertEqual(build(report, [hit], v)["field"], "bank")
        hit["description"] += " Partner Willow Capital Jun 2023 - Present"
        timeline = build(report, [hit], v)
        self.assertEqual(len(timeline["events"]), 2)
        self.assertFalse(timeline["reason"])

    def test_graph_reference_needs_unique_firm(self):
        html = """<script type="application/ld+json">{"@graph":[
          {"@type":["Person"],"name":"Ada Roy","jobTitle":"Director","worksFor":[{"@id":"#org"}],
           "hasCredential":{"name":"MBA"}},
          {"@type":"Organization","@id":"#org","name":"Willow Capital"}]}</script>"""
        self.assertIn("MBA", person_text(html, "Ada Roy", PERSON)[0])
        duplicate = html.replace('}]}</script>', '},{"@id":"#org","name":"Other"}]}</script>')
        self.assertFalse(person_text(duplicate, "Ada Roy", PERSON))

    def test_background(self):
        self.assertEqual(background("She earned an MBA. She previously served as Director at Elm Bank.",
                                    "Ada Roy"), (["MBA"], ["Elm Bank"]))

    def test_exact_archive_never_substitutes_other_results(self):
        with TemporaryDirectory() as tmp:
            m = QueryArchive(Path(tmp))
            self.addCleanup(m.db.close)
            m.receipts = [("first", 1, []), ("first", 2, [HIT])]
            self.assertEqual(m.search(" FIRST "), [HIT])
            with self.assertRaises(MissingReceipt):
                m.search("other")
            with patch("ai_orchestrator.directory_brave.collect", side_effect=AssertionError):
                result, = run(m, [PERSON])
            self.assertTrue(result["queries"][0]["unavailable"])
            self.assertIsNone(result["queries"][0]["count"])
            self.assertEqual(m.spent(), 0)

    def test_duplicate_followup_skips_extraction(self):
        with TemporaryDirectory() as tmp:
            m = QueryArchive(Path(tmp))
            self.addCleanup(m.db.close)
            m.receipts = [("first", 1, [HIT]), ("second", 2, [HIT])]
            choices = [dict(query=q, action="profile", basis={}) for q in ("first", "second")]
            with (patch("ai_orchestrator.directory_brave.plan", side_effect=choices),
                  patch("ai_orchestrator.directory_brave.collect", return_value=dict(
                      fields={"title": {}}, conflict=False)),
                  patch("ai_orchestrator.directory_brave.analyze", return_value=dict(
                      documents=[], claims=[], role_evidence=[])) as analyze):
                result, = run(m, [PERSON])
            analyze.assert_called_once()
            self.assertEqual(result["selected"]["stop_reason"], "no new evidence")
