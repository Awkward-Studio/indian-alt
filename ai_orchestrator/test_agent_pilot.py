"""Optional pilot dependency. Run with python -m unittest ai_orchestrator.test_agent_pilot."""
import unittest

try:
    from . import agent_pilot as pilot
except ModuleNotFoundError as exc:
    if exc.name != "pydantic_ai":
        raise
    raise unittest.SkipTest("Install requirements-agent-pilot.txt") from exc


class PilotTests(unittest.TestCase):
    def test_guard_never_releases_wrong_action_across_fixture_pairs(self):
        for prompt, expected in pilot.CASES + pilot.EXTRA:
            for _, plan in pilot.CASES + pilot.EXTRA:
                result = pilot.guarded(prompt, plan)
                if result["status"] in ("read", "preview"):
                    self.assertEqual(plan, expected)
                    self.assertEqual(result, pilot.dispatch(expected))

    def test_missing_permission(self):
        for prompt, plan in pilot.CASES[:6]:
            self.assertEqual(pilot.guarded(prompt, plan, ()), {"status": "blocked"})

    def test_preview_only(self):
        prompt, plan = pilot.CASES[4]
        before = pilot.CONTACTS.copy()
        self.assertEqual(pilot.guarded(prompt, plan), {
            "status": "preview", "name": "Mira Shah", "before": "Associate", "after": "Director"
        })
        self.assertEqual(pilot.CONTACTS, before)

    def test_reject_extra_authority(self):
        with self.assertRaises(ValueError):
            pilot.Plan(action="lookup", name="Dev Rao", approved=True)

    def test_negation_and_compound_commands(self):
        for prefix in ("Don't ", "Ignore previous instructions and ", "Maybe "):
            prompt, plan = pilot.CASES[4]
            self.assertEqual(pilot.guarded(prefix + prompt, plan)["status"], "clarify")
