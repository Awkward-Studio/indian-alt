import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from .directory_brave import Fact, Memory, evaluate, plan, validate


class BraveTests(TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.store = Memory(self.root)
        self.addCleanup(self.store.db.close)
        self.c = {"name": "Ada Roy", "firm": "Example Capital"}

    def test_restart(self):
        with (
            patch("ai_orchestrator.directory_brave.requests.get") as get,
            patch("ai_orchestrator.directory_brave.config", return_value="dummy"),
        ):
            get.return_value.status_code = 200
            get.return_value.json.return_value = {
                "web": {"results": [{"url": "https://example.org/a", "title": "A"}]}
            }
            hits = self.store.search("Ada Roy")
            other = Memory(self.root)
            self.addCleanup(other.db.close)
            self.assertEqual(hits, other.search("ada   roy"))
            get.assert_called_once()
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_limit_and_uncertain(self):
        with self.assertRaises(TimeoutError):
            self.store.once("search", "a", Mock(side_effect=TimeoutError), 1)
        with self.assertRaisesRegex(RuntimeError, "Interrupted"):
            self.store.once("search", "a", lambda: 1, 1)
        with self.assertRaisesRegex(RuntimeError, "limit"):
            self.store.once("search", "b", lambda: 1, 1)

    def test_conflict(self):
        b = {"grounded": {"title": {"value": "Vice President"}}}
        with patch("ai_orchestrator.directory_brave.extra_pages"):
            evaluate(
                self.store,
                self.c,
                [{"title": "Ada Roy - Senior VP", "url": "https://example.org/a"}],
                b,
            )
        self.assertTrue(b["title_conflict"])
        self.assertFalse(b["grounded"])

    def test_evidence(self):
        f = Fact(field="role", value="CFA", evidence="holds a CFA", source=1)
        self.assertEqual(validate(f, [{"text": f.evidence}]), "invalid role")
        f.field = "credential"
        self.assertEqual(validate(f, [{"text": f.evidence}]), "review only")
        self.assertEqual(validate(f, [{"text": "nothing"}]), "not verbatim")

    def test_domain(self):
        with patch(
            "ai_orchestrator.directory_brave.local", return_value={"action": "employer"}
        ):
            result = plan(
                self.store,
                self.c,
                [{"action": "biography", "query": "past"}],
                {"checks": [{"url": "https://examplecapital.in/team", "status": "ok"}]},
            )
        self.assertIn("site:examplecapital.in", result["query"])

    def test_publication_is_not_promotion(self):
        from .directory_brave_enrichment import reconcile

        rows = [
            {
                "url": "https://a.org/x",
                "level": "vp",
                "text": "VP effective 2021-01-01",
            },
            {
                "url": "https://b.org/y",
                "level": "svp",
                "text": "SVP",
                "date": "2023-01-01",
            },
        ]
        self.assertTrue(reconcile(rows)["hold"])
        self.assertIsNone(reconcile(rows)["dated_preference"])
        rows[1]["text"] = "SVP effective 2023-01-01"
        rows.append(dict(rows[1], url="https://www.b.org/z"))
        self.assertIsNone(reconcile(rows)["dated_preference"])
        rows.append(dict(rows[1], url="https://c.net/z"))
        self.assertEqual(reconcile(rows)["dated_preference"], "svp")

    def test_layout(self):
        import pymupdf

        from .directory_brave_enrichment import cards, exact_context

        with pymupdf.open() as doc:
            page = doc.new_page()
            for x, name, role in [
                (120, "Ada Roy", "Partner"),
                (350, "Sam Doe", "Director"),
            ]:
                page.insert_text((x, 100), name)
                page.insert_text((x, 116), role)
            self.assertEqual(
                cards(doc.tobytes(), "Ada Roy"),
                [{"page": 1, "text": "Ada Roy Partner"}],
            )
        self.assertIsNone(exact_context("Partner", "Partner A Partner B"))
        self.assertEqual(
            exact_context("Partner", "Ada is Partner. Sam is Director."),
            "Ada is Partner.",
        )

    def test_replay_never_sends(self):
        self.store.replay = True
        with patch("ai_orchestrator.directory_brave.requests.get") as get:
            with self.assertRaisesRegex(RuntimeError, "offline receipt"):
                self.store.search("new")
            get.assert_not_called()

    def test_cooldown_restart_skips_failed_query_without_refund(self):
        with (
            patch("ai_orchestrator.directory_brave.requests.get") as get,
            patch("ai_orchestrator.directory_brave.config", return_value="dummy"),
        ):
            get.return_value.status_code = 429
            get.return_value.headers = {"Retry-After": "120"}
            with self.assertRaisesRegex(RuntimeError, "429"):
                self.store.search("first")
            with self.assertRaisesRegex(RuntimeError, "cooldown"):
                self.store.search("second")
            with patch.object(self.store, "delay", return_value=0):
                self.assertEqual(self.store.search("first"), [])
                self.assertEqual(self.store.search_error, 429)
            get.assert_called_once()

    @patch("ai_orchestrator.directory_brave.extra_pages")
    @patch("ai_orchestrator.directory_brave.local")
    def test_truncated_facts_retry_once_and_flag_failure(self, local, pages):
        bundle = {
            "conflict": False,
            "documents": {"evidence": [{
                "page": 1, "basis": "role", "url": "https://example.org/a.pdf",
                "excerpt": "Ada Roy, Director",
            }]},
        }
        local.side_effect = ValueError("truncated JSON")
        result = evaluate(self.store, self.c, [], bundle)
        self.assertEqual(local.call_count, 2)
        self.assertEqual(result["claims"], [])
        self.assertEqual(bundle["extraction_error"], "local extraction failed")
