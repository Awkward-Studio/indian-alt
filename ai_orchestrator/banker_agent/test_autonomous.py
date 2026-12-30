import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from .autonomous import Audit, Finding, Route, loop, sweep
from .research import Case, Ledger


class AutonomousTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Ledger(Path(tmp.name), live=True, cap=5)
        self.addCleanup(db.db.close)
        db.pace = lambda *a: None
        db.search = Mock(return_value=[])
        self.case = Case(
            {"id": "x", "name": "Ria Das", "firm": "Elm Capital"}, db, {}, limit=0
        )
        self.page = "https://elmcapital.com/team"
        self.find = Finding(source=0, employer="", title="", reason="Unknown")
        self.audit = Audit(
            **self.find.model_dump(),
            outcome="unknown",
            query='"Ria Das" Elm Capital team',
        )

    @patch(
        "ai_orchestrator.banker_agent.research.read_resource",
        return_value=("ok", b"Ria Das Director"),
    )
    def test_reads_every_eligible_hit_before_blind_check(self, read):
        self.case.ledger.search.return_value = [
            {"url": u}
            for u in [
                self.page,
                self.page,
                "https://example.org/other",
                "https://www.linkedin.com/in/ria-das/",
            ]
        ]
        found = Finding(
            source=1, employer="Elm Capital", title="Director", reason="Named entry"
        )
        audit = Audit(**found.model_dump(), outcome="listing", query="")
        decisions = iter([self.find, self.audit, found, audit])

        def ask(schema, rules, data):
            if schema == Audit:
                self.assertNotIn("finding", data)
            return next(decisions)

        result = loop(self.case, ask, lambda: 5)
        self.assertEqual(result["status"], "review")
        self.assertEqual(read.call_count, 2)
        self.assertEqual(self.case.ledger.search.call_count, 1)
        self.assertFalse(result["automatic_update"])

    def test_no_paid_retry(self):
        def ask(schema, *args):
            if schema == Route:
                return Route(strategy="stop", reason="No useful alternatives")
            return self.find if schema == Finding else self.audit

        result = loop(self.case, ask, lambda: 5)
        self.assertEqual(self.case.ledger.search.call_count, 1)
        self.assertEqual(result["stop"], "no further route")

    def test_alternate_strategy_after_duplicate(self):
        def ask(schema, rules, state):
            if schema == Route:
                return Route(
                    strategy=next(iter(state["available"])), reason="Different source"
                )
            return self.find if schema == Finding else self.audit

        result = loop(self.case, ask, lambda: 5)
        self.assertEqual(
            len({call.args[1] for call in self.case.ledger.search.call_args_list}), 3
        )
        self.assertEqual(result["stop"], "three unsuccessful strategies")

    def test_budget_zero(self):
        result = loop(
            self.case,
            lambda schema, *_: self.find if schema == Finding else self.audit,
            lambda: 0,
        )
        self.case.ledger.search.assert_not_called()
        self.assertEqual(result["stop"], "budget exhausted")

    @patch(
        "ai_orchestrator.banker_agent.research.read_resource",
        return_value=("ok", b"Ria Das Director"),
    )
    def test_disagreement_holds_title(self, read):
        sweep(self.case, [{"url": self.page}])
        self.audit = Audit(
            source=1,
            title="Director",
            employer="Elm Capital",
            reason="Team",
            outcome="listing",
            query="",
        )
        result = loop(
            self.case,
            lambda schema, *_: self.find if schema == Finding else self.audit,
            lambda: 0,
        )
        self.assertEqual(result["title"], "")
        self.assertNotEqual(result["status"], "review")
