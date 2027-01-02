import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from .directory_brave import plan
from .directory_pi import choose


class PlannerTest(TestCase):
    def setUp(self):
        self.store = SimpleNamespace(pi=True, path=Path("local.db"), person="private-id",
                                     once=lambda kind, key, fn: fn())
        self.contact = {"name": "Example Person", "firm": "Example Bank"}
        self.prior = [{"action": "biography", "query": "initial"}]

    @patch("ai_orchestrator.directory_pi.subprocess.run")
    def test_private_input_and_python_query(self, run):
        run.return_value.stdout = '{"action":"profile"}'
        result = plan(self.store, self.contact, self.prior, {"checks": []})
        self.assertIn("site:linkedin.com/in/", result["query"])
        self.assertEqual(result["basis"]["planner"], "pi")
        sent = run.call_args.kwargs
        self.assertEqual(set(sent["env"]), {"PATH"})
        self.assertNotIn("Example", sent["input"])
        self.assertNotIn("biography", json.loads(sent["input"])["options"])

    @patch("ai_orchestrator.directory_pi.subprocess.run")
    def test_invalid_timeout_and_stop(self, run):
        for action in ["biography", "https://example.org"]:
            run.return_value.stdout = json.dumps({"action": action})
            result = plan(self.store, self.contact, self.prior, {})
            self.assertEqual(result["basis"]["planner"], "fallback")
            self.assertEqual(result["action"], "employer")
        run.return_value.stdout = '{"action":"stop"}'
        self.assertIsNone(plan(self.store, self.contact, self.prior, {})["query"])
        run.side_effect = subprocess.TimeoutExpired("node", 35)
        self.assertEqual(plan(self.store, self.contact, self.prior, {})["basis"]["planner"], "fallback")

    @patch("ai_orchestrator.directory_pi.subprocess.run")
    def test_single_option_skips_model(self, run):
        facts = dict(candidate=False, conflict=False, fields=[])
        self.assertEqual(choose(self.store, {"profile": "x"}, facts, None), ("profile", "single"))
        run.assert_not_called()

    @patch("ai_orchestrator.directory_pi.subprocess.run")
    def test_pi_led_can_start_with_profile(self, run):
        self.store.pi_led = True
        run.return_value.stdout = '{"action":"profile"}'
        choice = plan(self.store, self.contact, [], {})
        self.assertEqual(choice["basis"]["planner"], "pi")
        self.assertIn("site:linkedin.com/in/", choice["query"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["remaining"], 4)
        run.return_value.stdout = '{"action":"profile"}'
        next_step = plan(self.store, self.contact, [choice], {})
        self.assertNotEqual(next_step["query"], choice["query"])
        self.assertEqual(next_step["basis"]["planner"], "fallback")

    @patch("ai_orchestrator.directory_brave.follow_up")
    @patch("ai_orchestrator.directory_pi.subprocess.run")
    def test_followup_is_optional_and_private(self, run, follow):
        self.store.pi_led = True
        follow.return_value = {"action":"appointment", "query":"private lead"}
        run.return_value.stdout = '{"action":"followup"}'
        result = plan(self.store, self.contact, self.prior, {}, [{"url":"private"}])
        self.assertEqual(result["query"], "private lead")
        self.assertNotIn("private", run.call_args.kwargs["input"])
        run.return_value.stdout = '{"action":"education"}'
        self.assertEqual(plan(self.store, self.contact, self.prior, {}, [{}])["basis"]["planner"], "fallback")

    @patch("ai_orchestrator.directory_brave.enrich_saved", side_effect=lambda store, reports: reports)
    @patch("ai_orchestrator.directory_brave.plan")
    def test_payment_decline_stops_entire_batch(self, planner, enrich):
        from .directory_brave import PaymentRequired, run
        from unittest.mock import Mock
        planner.return_value = {"action": "profile", "query": "example"}
        self.store.page_stamps = {}
        self.store.search = Mock(side_effect=PaymentRequired())
        rows = run(self.store, [dict(self.contact, id=i) for i in range(3)])
        self.store.search.assert_called_once()
        self.assertEqual([len(r["queries"]) for r in rows], [1, 0, 0])
        self.assertTrue(all(r["incomplete"] and r["blocked"] for r in rows))
