import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .agent import run
from .model import Brain
from .research import Case, Ledger

C = {"id": "abc", "name": "Ria Das", "firm": "Elm Capital"}
URL = "https://elmcapital.com/team/"
HIT = {"url": URL, "title": "Elm Capital team", "description": "Ria Das Director"}
ANSWER = {
    "action": "finish",
    "page": 0,
    "query": "",
    "employer": "Elm Capital",
    "title": "Director",
    "sources": [1],
    "reason": "Team page",
}
SEARCH = dict(
    ANSWER, action="search", query='"Ria Das" appointment Elm Capital', sources=[]
)
YES = {"worthwhile": True, "reason": "New evidence"}
CHECK = {"title": "Director", "quote": "Ria Das Director", "reason": "Current role"}


class AgentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Ledger(Path(directory.name), live=True, cap=1)
        self.addCleanup(self.store.db.close)
        self.store.pace = lambda *a: None
        self.sent = []

        def search(*args, **kw):
            self.sent.append(kw["params"]["q"])
            return type(
                "Reply",
                (),
                {"status_code": 200, "json": lambda _: {"web": {"results": [HIT]}}},
            )()

        for target, fn in (
            ("requests.get", search),
            ("config", lambda *a, **k: "test"),
            ("read_resource", lambda *a, **k: ("ok", b"<h2>Ria Das</h2>Director")),
        ):
            p = patch("ai_orchestrator.banker_agent.research." + target, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)

    def simulate(self, *actions):
        replies = iter(actions)
        self.case = Case(C, self.store, {})
        return run(
            self.case,
            Brain(self.store, "test", lambda *args: json.dumps(next(replies))),
        )

    def test_search_read_and_verify_after_budget(self):
        report = self.simulate(
            SEARCH,
            YES,
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            CHECK,
        )
        self.assertEqual(self.sent, [SEARCH["query"]])
        self.assertEqual(report["status"], "review")
        self.assertEqual(self.store.remaining_paid("other"), 0)
        self.assertFalse(report["automatic_update"])
        resumed = Case(C, self.store, {})
        self.assertIn(URL, resumed.pages)
        with self.assertRaises(ValueError):
            resumed.query("appointment Ria Das Elm Capital")

    def test_veto_then_replan(self):
        self.simulate(
            SEARCH,
            dict(YES, worthwhile=False),
            dict(SEARCH, query="Ria Das investment banking"),
            YES,
            ANSWER,
        )
        self.assertEqual(self.sent, ["Ria Das investment banking"])

    def test_offline_never_spends(self):
        self.store.live = False
        self.assertEqual(self.simulate(SEARCH)["stop"], "offline")
        self.assertFalse(self.sent)

    def test_repeat_no_progress(self):
        a = dict(ANSWER, action="read", page=99)
        self.assertEqual(self.simulate(a, a)["stop"], "no progress")
        self.assertFalse(self.sent)

    def test_interrupt_keeps_reservation(self):
        with (
            patch(
                "ai_orchestrator.banker_agent.research.requests.get",
                side_effect=TimeoutError,
            ),
            self.assertRaises(TimeoutError),
        ):
            self.simulate(SEARCH, YES)
        self.assertEqual(self.store.spent(), 1)
        self.store.cap = self.store.per_person = 5
        with self.assertRaises(RuntimeError):
            self.store.search(C["id"], "alternative")
        self.assertFalse(self.sent)

    def test_reject_private_or_injected_queries(self):
        case = Case(C, self.store, {})
        for raw in (
            "Ria Das phone number",
            "site:https://secret/path",
            "Ria @company",
            "Ria 9000123456",
        ):
            with self.assertRaises(ValueError):
                case.query(raw)

    def test_uncited_or_wrong_ids(self):
        self.assertEqual(self.simulate(ANSWER)["status"], "unresolved")

    def test_read_when_search_budget_is_gone(self):
        report = self.simulate(
            SEARCH,
            YES,
            dict(SEARCH, query="Ria Das leader"),
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            CHECK,
        )
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(report["status"], "review")

    def test_fabricated_title_not_retained_as_lead(self):
        report = self.simulate(SEARCH, YES, dict(ANSWER, title="Managing Partner"))
        self.assertEqual(report["status"], "lead")
        self.assertEqual(report["title"], "")

    def test_review_requires_title_and_citation(self):
        report = self.simulate(
            SEARCH,
            YES,
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            dict(CHECK, quote="Ria Das CEO"),
        )
        self.assertEqual(report["status"], "employer_only")
        self.assertFalse(report["title"])

    def test_passage_selection_after_copy_error(self):
        report = self.simulate(
            SEARCH,
            YES,
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            dict(CHECK, quote="Ria Das Director of the company"),
            {"source": 2, "reason": "Named team card"},
        )
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["trace"][-1]["audit"]["quote"], "Ria Das Director")

    def test_bad_selection_cannot_approve(self):
        report = self.simulate(
            SEARCH,
            YES,
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            dict(CHECK, quote="Ria Das Director of the company"),
            {"source": 1, "reason": "Snippet"},
        )
        self.assertEqual(report["status"], "employer_only")

    def test_disagreement_holds_title(self):
        with patch(
            "ai_orchestrator.banker_agent.research.read_resource",
            return_value=("ok", b"Ria Das Director, formerly a Partner"),
        ):
            report = self.simulate(
                SEARCH,
                YES,
                dict(ANSWER, action="read", page=1),
                dict(ANSWER, sources=[2]),
                dict(
                    CHECK, title="Partner", quote="Ria Das Director, formerly a Partner"
                ),
            )
        self.assertEqual(report["status"], "conflict")

    def test_review_format(self):
        from .report import observation

        report = self.simulate(
            SEARCH,
            YES,
            dict(ANSWER, action="read", page=1),
            dict(ANSWER, sources=[2]),
            CHECK,
        )
        obs = observation(report)
        self.assertEqual(obs["field"], "designation")
        self.assertIn(obs["proposed"], obs["excerpt"])
        self.assertIsNone(observation(dict(report, status="lead")))
        self.assertIsNone(observation(dict(report, sources=[1])))

    def test_legacy_reservations_still_count(self):
        with self.store.db:
            self.store.db.execute("INSERT INTO steps VALUES('old','search','q',1,NULL)")
        self.assertEqual(self.store.remaining_paid(C["id"]), 0)
        self.assertEqual(self.simulate(SEARCH)["stop"], "paid cap")
        self.assertFalse(self.sent)

    def test_empty_result_spent_once_after_restart(self):
        with patch("ai_orchestrator.banker_agent.research.requests.get") as provider:
            provider.return_value.status_code = 200
            provider.return_value.json.return_value = {}
            self.simulate(SEARCH, YES, ANSWER)
            self.assertEqual(provider.call_count, 1)
        with self.assertRaises(ValueError):
            Case(C, self.store, {}).query(SEARCH["query"])

    def test_throttle_stops_requests(self):
        with patch("ai_orchestrator.banker_agent.research.requests.get") as provider:
            provider.return_value.status_code = 429
            provider.return_value.headers = {"Retry-After": "60"}
            with self.assertRaisesRegex(RuntimeError, "429"):
                self.simulate(SEARCH, YES)
            self.assertGreater(self.store.delay("brave_blocked"), 0)
            self.assertEqual(self.store.spent(), 1)
            self.assertEqual(provider.call_count, 1)

    def test_no_unseen_url(self):
        case = Case(C, self.store, {})
        with self.assertRaises(ValueError):
            case.open("https://unseen.example/team/")

    def test_offline_pages_never_load_over_http(self):
        self.store.live = False
        case = Case(C, self.store, {})
        case.add_hits([HIT], 1)
        self.assertFalse(case.routes)
        self.assertEqual(case.sources[0].kind, "snippet")

    def test_format_errors_never_invoke_provider(self):
        with self.assertRaisesRegex(ValueError, "Invalid model"):
            self.simulate({}, {"action": "search"})
        self.assertFalse(self.sent)

    def test_no_billing_for_cached_model(self):
        self.simulate(ANSWER)
        self.assertEqual(self.simulate()["model_calls"], 0)

    def test_employer_page_checked_when_model_cites_directory(self):
        from .agent import Decision, verify
        from .evidence import Source

        primary = Source("page", URL, "Ria Das Director", 1)
        secondary = Source(
            "snippet", "https://example.org/", "Ria Das Director at Elm Capital", 1
        )
        ask = Brain(self.store, "test", lambda *args: json.dumps(CHECK))
        event = {}
        level, _, result = verify(
            ask, C, [secondary, primary], Decision(**ANSWER), "lead", "", event, {1, 2}
        )
        self.assertEqual(level, "review")
        self.assertEqual(result.sources, [2])
        self.assertEqual(event["primary_sources"], [2])

    def test_reconsider_other_employer_with_no_explicit_history(self):
        from .evidence import Source

        case = Case(C, self.store, {})
        case.sources = [
            Source("page", "https://oakcapital.com/team/", "Ria Das Partner", 1)
        ]
        replies = iter(
            [
                dict(ANSWER, sources=[]),
                dict(ANSWER, employer="Oak Capital", title="Partner"),
            ]
        )
        result = run(
            case, Brain(self.store, "test", lambda *args: json.dumps(next(replies)))
        )
        self.assertEqual(result["status"], "lead")
        self.assertEqual(result["employer"], "Oak Capital")
        self.assertEqual(self.sent, [])
