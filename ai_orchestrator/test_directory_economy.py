from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
from .directory_brave import Memory, person_text
from .directory_web import read_public
from .directory_economy import missing, restrict


class EconomyTests(TestCase):
    def test_fields(self):
        b = dict(identity={"status":"employer supported"}, linkedin={"candidate":"url"},
                 grounded={"title":{"value":"Partner"}, "education":{"value":"MBA","excerpt":"MBA"}})
        self.assertEqual(missing(b), [])
        self.assertEqual(restrict("test", b, [1]), {})
        b["grounded"]["education"]["excerpt"] = "Pursuing MBA"
        b["linkedin"].clear()
        self.assertEqual(missing(b), [])
        self.assertEqual(restrict("test", b, [1]), {})
        self.assertEqual(missing(b, "Willow Capital"), ["title"])
        b["linkedin"]["ambiguous"] = True
        self.assertEqual(missing(b), ["identity"])

    @patch("ai_orchestrator.directory_brave.config", return_value="fake")
    @patch("ai_orchestrator.directory_brave.requests.get")
    def test_restart_budget(self, get, config):
        get.return_value = Mock(status_code=200)
        get.return_value.json.return_value = {"web":{"results":[]}}
        with TemporaryDirectory() as tmp:
            for i in range(2):
                s = Memory(Path(tmp)/"sample")
                s.economy = True
                try:
                    s.search("example")
                    with self.assertRaisesRegex(RuntimeError, "cap"):
                        s.search("another")
                finally:
                    s.db.close()
        get.assert_called_once()

    @patch("ai_orchestrator.directory_web._resource_hop")
    def test_redirect(self, hop):
        hop.side_effect = [("redirect", "/bio"), ("ok", b"bio")]
        self.assertEqual(read_public("https://example.org/start"), ("ok", b"bio"))
        hop.side_effect = [("redirect", "https://other.org/")]
        self.assertEqual(read_public("https://example.org/start")[0], "redirect_blocked")

    def test_structured(self):
        body = b'<script type="application/ld+json">{"@graph":[{"@type":"Person","name":"Ada Roy","worksFor":{"name":"Willow Capital"},"jobTitle":"Director"}]}</script>'
        self.assertIn("Director", person_text(body, "Ada Roy", {"firm":"Willow Capital","name":"Ada Roy"})[0])
        self.assertFalse(person_text(body, "Ada Roy", {"firm":"Other","name":"Ada Roy"}))

    @patch("ai_orchestrator.directory_brave.enrich_saved", side_effect=lambda s, rows: rows)
    @patch("ai_orchestrator.directory_brave.read_before_choice", return_value={})
    @patch("ai_orchestrator.directory_brave.collect")
    @patch("ai_orchestrator.directory_brave.analyze")
    def test_extract_before_second_search_and_stop(self, analyze, collect, read, enrich):
        from .directory_brave import run
        from types import SimpleNamespace
        c = {"name": "Ada Roy", "id": "1", "firm": "Willow Capital"}
        with TemporaryDirectory() as tmp:
            for complete in [True, False]:
                sequence = []
                store = SimpleNamespace(economy=True, adaptive=True, pi_led=True,
                    planner_model="qwen3:4b", page_stamps={}, reused=False, paid_limit=2,
                    search_error=None, once=lambda k,i,f:f(), path=Path(tmp)/"db")
                def search(q):
                    sequence.append("search")
                    return [{"title":"Ada Roy", "description":q, "url":"https://example.org/"}]
                store.search = search
                collect.side_effect = lambda *a, **kw: dict(conflict=False, linkedin={"candidate":"url"},
                    identity={"status":"employer supported"}, fields={"title":{"url":"Partner"}})
                def extract(s, contact, hits, bundle):
                    sequence.append("extract")
                    bundle["grounded"] = {}
                    if complete or len(hits) > 1:
                        bundle["grounded"]["title"] = {"value":"Partner","url":"https://willowcapital.com/team"}
                    return {}
                analyze.side_effect = extract
                with patch("ai_orchestrator.directory_pi.subprocess.run", return_value=Mock(stdout='{"action":"employer"}')):
                    result = run(store,[c])[0]
                self.assertEqual(sequence, ["search","extract"] * (1 if complete else 2))
                self.assertEqual(result["selected"]["stop_reason"], "coverage reached")
                self.assertFalse(result["incomplete"])

    def test_current_position_is_sufficient_without_linkedin_or_education(self):
        b = {"identity":{"status":"employer supported"},
             "grounded":{"title":{"value":"Director","url":"https://willowcapital.com/team"}}}
        self.assertEqual(missing(b, "Willow Capital"), [])
        self.assertEqual(restrict("Ada", b, [{"query":"first"}], firm="Willow Capital"), {})
        b["change_leads"] = [{"match":"full name"}]
        options = restrict("Ada", b, [{"query":"first"}], name="Ada Roy", firm="Willow Capital")
        self.assertIn("independent", options)
        self.assertNotIn("history", options)
        self.assertNotIn("education", options)
