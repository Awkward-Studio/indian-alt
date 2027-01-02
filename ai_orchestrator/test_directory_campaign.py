import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from .directory_brave import Memory
from .directory_campaign import execute, prepare
from .directory_navigation import navigate
from .directory_verification import move_leads, verify

C = dict(id="1", name="Ada Roy", firm="Atlas India", type="BANKER", profile=None)
PROFILE = "https://www.linkedin.com/in/ada-roy/"
HOME = "https://orioncapital.com/"
HITS = [
    dict(title="Ada Roy - Orion Capital | LinkedIn", description="Investment Banking at Atlas India", url=PROFILE),
    dict(title="Ada Roy | Orion Capital", description="Ada Roy brings experience from previous roles at Atlas India.",
         url="https://directory.org/ada"),
    dict(title="Orion Capital", description="Home", url=HOME),
]
PAGES = {
    HOME: '<a href="https://wrong.org/team">Team</a><a href="/people">Our people</a>',
    HOME+"people": '<a href="/people/another">Bob Doe</a><a href="/people/ada-roy">View</a>',
    HOME+"people/ada-roy": f'<div><h1>Ada Roy</h1>Investment Professional<a href="{PROFILE}">Profile</a>'
                           '<p>Before Orion, she spent 4 years at Atlas India, advising on transactions.</p></div>',
}


class NavigationTests(TestCase):
    def test_follow_only_the_matching_person_on_the_employer_site(self):
        store = Mock()
        store.page.side_effect = lambda u, reader: ("ok", PAGES[u])
        navigate(store, C, HITS, move_leads(C, HITS))
        self.assertEqual([call.args[0] for call in store.page.call_args_list], list(PAGES))
        report = dict(contact=C, documents=[])
        v = verify(report, HITS, PAGES)
        self.assertEqual(v["status"], "employer transition")
        self.assertEqual(v["biographies"][0]["profile"], PROFILE)
        self.assertEqual(v["biographies"][0]["history"], ["Atlas India"])
        self.assertFalse(v["automatic_update"])
        for old, new in [(PROFILE, PROFILE+"x"), ("Atlas India", "Atlas India Partners"), ("Ada Roy", "Ada Ray")]:
            wrong = {u: s.replace(old, new) for u, s in PAGES.items()}
            self.assertFalse(verify(report, HITS, wrong)["biographies"])

    def test_no_cross_profile_title_or_move(self):
        other = dict(url="https://www.linkedin.com/in/bob/", title="Bob Doe - Director | LinkedIn",
                     description="Related: Ada Roy Associate at Atlas India")
        v = verify(dict(contact=C, documents=[]), [other], {})
        self.assertFalse(v["findings"])
        self.assertFalse(move_leads(C, [HITS[0]]))
        self.assertFalse(move_leads(dict(C, profile=other["url"]), HITS))

    def test_screen(self):
        rows = [C, dict(C, id="2"), dict(C, id="3", name="Jo R"), dict(C, id="4", name="Person Unknown"),
                dict(C, id="5", name="John James", firm="Not explicitly stated"), dict(C, id="6", type="OTHER")]
        result = prepare(rows)
        self.assertEqual(len(result["held"]), 5)
        self.assertFalse(result["ready"])


class CampaignTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, value in [
            ("directory_campaign.ROOT", self.root),
            ("directory_brave.config", Mock(return_value="test")),
            ("directory_brave.Memory.pace", Mock()),
            ("directory_brave.requests.get", Mock(return_value=Mock(status_code=200))),
            ("directory_brave.collect", Mock(side_effect=lambda *a, **kw: dict(conflict=False, fields={"title": {}}))),
        ]:
            self.start = patch("ai_orchestrator."+target, value)
            self.start.start()
            self.addCleanup(self.start.stop)
            if target.endswith("requests.get"):
                self.get = value
                self.get.return_value.json.return_value = {"web": {"results": []}}

    def test_zero_hit_retry_budget_across_restarts(self):
        people = [C, dict(C, id="2", name="Sara Roy")]
        first = execute(self.root, people, 2, 10, 2)
        self.assertEqual(first["completed"], 1)
        self.assertEqual([c.kwargs["params"]["q"] for c in self.get.call_args_list],
                         ['"Ada Roy" "atlas india"', '"Ada Roy" atlas investment banking'])
        self.assertEqual(execute(self.root, people, 2, 10, 2)["batch_completed"], 0)
        self.assertEqual(execute(self.root, people, 3, 10, 2)["completed"], 2)
        self.assertEqual(self.get.call_count, 3)
        self.assertTrue((self.root/"review-00002/verification.xlsx").exists())
        with self.assertRaises(ValueError):
            execute(self.root, people[::-1], 8, 10, 1)

    def test_export_interruption_reuses_pending_work(self):
        with patch("ai_orchestrator.directory_campaign.write_review", side_effect=OSError):
            with self.assertRaises(OSError):
                execute(self.root, [C], 1, 1, 1)
        self.assertEqual(execute(self.root, [C], 1, 1, 1)["completed"], 1)
        self.get.assert_called_once()

    def test_failed_provider_stops_then_can_be_skipped(self):
        people = [C, dict(C, id="2", name="Sara Roy")]
        self.get.return_value.status_code = 402
        with self.assertRaisesRegex(RuntimeError, "Provider stopped"):
            execute(self.root, people, 3, 10, 1)
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            execute(self.root, people, 3, 10, 1)
        self.get.assert_called_once()
        self.get.return_value.status_code = 200
        result = execute(self.root, people, 3, 10, 1, skip_failed=True)
        self.assertEqual(result["interrupted"], 1)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["paid_or_reserved"], 2)
        self.assertEqual(json.loads((self.root/"interrupted.json").read_text())[0]["name"], "Ada Roy")

    def test_reserved_request_is_never_sent_again(self):
        m = Memory(self.root)
        m.economy = True
        m.person = "1"
        try:
            with self.assertRaises(TimeoutError):
                m.once("search", "query", Mock(side_effect=TimeoutError))
            self.assertEqual(m.spent(), 1)
            with self.assertRaisesRegex(RuntimeError, "Interrupted"):
                m.search("query")
            self.get.assert_not_called()
        finally:
            m.db.close()
