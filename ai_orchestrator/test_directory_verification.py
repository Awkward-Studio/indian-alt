from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from openpyxl import load_workbook

from .directory_brave import Memory, plan, run
from .directory_verification import verify, write_review, follow_up


class VerificationTests(TestCase):
    def setUp(self):
        self.contact = dict(name="Ada Roy", firm="Atlas Capital", id="one")
        self.report = dict(contact=self.contact, documents=[])
        self.move = dict(
            title="Ada Roy - Vice President at Orion Advisory LLP | Directory",
            description="Previously, Ada worked at Atlas Capital.",
            url="https://directory.org/ada",
        )

    def test_movement_query_and_cached_choice(self):
        with TemporaryDirectory() as folder:
            store = Memory(Path(folder))
            try:
                prior = [{"query": "first", "action": "biography"}]
                with patch("ai_orchestrator.directory_brave.local") as model:
                    choice = plan(store, self.contact, prior, {}, [self.move])
                    self.assertEqual(choice["query"], '"Ada Roy" "atlas capital" "Orion Advisory LLP" current role team')
                    self.assertEqual(choice, plan(store, self.contact, prior, {}, []))
                    model.assert_not_called()
                self.assertIsNone(follow_up(self.contact, [self.move], prior + [choice]))
            finally:
                store.db.close()

    def test_first_party_announcement_is_still_review_only(self):
        hit = dict(title="Team news", url="https://orionadvisory.com/news",
                   description="Ada Roy has joined us as Vice President.")
        v = verify(self.report, [self.move, hit], {})
        self.assertEqual(v["status"], "appointment excerpt")
        self.assertFalse(v["automatic_update"])

    def test_namesake_without_old_firm(self):
        self.move["description"] = "Previously a director at Elsewhere."
        v = verify(self.report, [self.move], {})
        self.assertFalse(v["moves"])
        self.assertEqual(v["excluded"], [self.move["url"]])

    def test_member_biography_beyond_excerpt(self):
        url = "https://example.org/ada"
        body = "<h1>Ada Roy</h1><p>" + "Intro " * 500 + "</p>"
        body += "<p>Ada joined Atlas Capital in March 2021 as Vice President.</p>"
        v = verify(self.report, [], {url: body})
        self.assertEqual(v["findings"][0]["date"], "March 2021")
        self.assertFalse(verify(self.report, [], {url: body.replace("Ada Roy", "Sue Doe")})["findings"])

    def test_transition_requires_matching_domain_and_same_card(self):
        text = ("Ada Roy is Director. Prior to joining Orion, Ada worked at Atlas Capital.")
        doc = dict(text=text, url="https://orion.com/team")
        self.report["documents"] = [doc]
        self.assertEqual(verify(self.report, [], {})["status"], "employer transition")
        doc["text"] = text.replace("Prior", "Read More Prior")
        self.assertFalse(verify(self.report, [], {})["findings"])
        doc.update(text=text, url="https://unrelated.com/team")
        self.assertFalse(verify(self.report, [], {})["findings"])

    def test_script_shell_and_duplicate_result(self):
        url = "https://atlascapital.com/"
        hit = dict(title="Team", description="Ada Roy · Partner · Details", url=url)
        v = verify(self.report, [hit, dict(hit, url=url+"team")], {url: b"Enable JavaScript"})
        self.assertEqual(v["javascript"], [url])
        self.assertEqual(len(v["findings"]), 1)
        self.assertEqual(v["status"], "employer search excerpt")
        self.assertFalse(v["automatic_update"])

    def test_initial_stops_before_search(self):
        with TemporaryDirectory() as folder:
            store = Memory(Path(folder))
            store.adaptive = True
            try:
                with patch.object(store, "search") as search:
                    report = run(store, [dict(self.contact, name="Ada R")])[0]
                    search.assert_not_called()
                report["verification"] = verify(report, [], {})
                self.assertEqual(report["verification"]["status"], "full name required")
                write_review(Path(folder), [report])
                self.assertEqual(load_workbook(Path(folder)/"verification.xlsx").active.max_row, 2)
            finally:
                store.db.close()

    def test_adaptive_batch_restarts_without_repeat_calls(self):
        from .directory_verification import audit
        from unittest.mock import Mock

        appointment = dict(title="Team", url="https://orionadvisory.com/news",
                           description="Ada Roy has joined us as Vice President.")
        responses = []
        for hit in (self.move, appointment):
            response = Mock(status_code=200)
            response.json.return_value = {"web": {"results": [hit]}}
            responses.append(response)
        with (
            TemporaryDirectory() as tmp,
            patch("ai_orchestrator.directory_brave.config", return_value="test"),
            patch("ai_orchestrator.directory_brave.requests.get", side_effect=responses) as get,
            patch("ai_orchestrator.directory_brave.collect") as collect,
            patch("ai_orchestrator.directory_brave.extract"),
            patch("ai_orchestrator.directory_brave.extra_pages"),
        ):
            root = Path(tmp) / "pilot"
            for replay in (False, True):
                collect.side_effect = [{"conflict": False, "fields": {"title": {}}},
                                       {"conflict": True, "fields": {"title": {}}}]
                store = Memory(root)
                store.adaptive = True
                store.replay = replay
                try:
                    with patch.object(store, "pace"):
                        reports = audit(root, run(store, [self.contact]))
                    write_review(root, reports)
                    self.assertEqual(reports[0]["verification"]["status"], "appointment excerpt")
                    self.assertTrue(reports[0]["resolution"]["hold"])
                    self.assertEqual(get.call_count, 2)
                finally:
                    store.db.close()
