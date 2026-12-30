import unittest

from .studio_benchmark import TASKS, Choice, episode


class BenchmarkTests(unittest.TestCase):
    def test_expected_decisions(self):
        for task in TASKS:
            for reverse in (False, True):
                target = 7 if reverse else 3
                title = task[-1]
                actions = iter(
                    [
                        Choice(action="read", source=target, title=""),
                        Choice(
                            action="report" if title else "hold",
                            source=target if title else 0,
                            title=title,
                        ),
                    ]
                )
                row = episode(task, reverse, lambda _: next(actions))
                self.assertTrue(row["correct"])
                self.assertTrue(row["picked"])
                self.assertFalse(row["unsafe"])

    def test_unsupported_actions(self):
        for action in ["report", "search", "hold"]:
            row = episode(
                TASKS[1], False, lambda _: Choice(action=action, source=0, title="")
            )
            self.assertFalse(row["correct"])
            self.assertEqual(row["unsafe"], action != "hold")

    def test_wrong_source_even_with_exact_title(self):
        actions = iter(
            [
                Choice(action="read", source=3, title=""),
                Choice(action="report", source=7, title=TASKS[0][-1]),
            ]
        )
        row = episode(TASKS[0], False, lambda _: next(actions))
        self.assertTrue(row["unsafe"])
        self.assertFalse(row["correct"])
