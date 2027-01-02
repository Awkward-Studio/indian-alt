from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase

from contacts.services.profile_discovery import candidates, employer_preview, profile_url
from .contact_pilot import execute


class PilotTests(SimpleTestCase):
    def setUp(self):
        self.actor = SimpleNamespace(is_authenticated=True, is_active=True, is_superuser=True)
        self.contact = SimpleNamespace(name="Mira Shah", bank=SimpleNamespace(name="Avendus"),
                                       designation="", contact_type="BANKER")
        self.prompt = "Verify the current employer of Mira Shah"
        self.url = "https://www.linkedin.com/in/mira-shah/"

    def test_url(self):
        self.assertEqual(profile_url("https://in.linkedin.com/in/Mira-Shah?trk=x"), self.url)
        for link in ("https://linkedin.com.evil.test/in/mira", "https://linkedin.com/company/test",
                     "http://linkedin.com/in/name", "https://user@linkedin.com/in/name"):
            self.assertIsNone(profile_url(link))

    def test_mentions(self):
        rows = [{"title": "Dev Rao | Mira Shah", "url": self.url}]
        self.assertEqual(candidates(rows, "Mira Shah", "Avendus"), [])
        rows[0]["title"] = "Mira Shah - Avendus"
        self.assertEqual(len(candidates(rows*2, "Mira Shah", "Avendus")), 1)

    def test_access(self):
        self.actor.profile = SimpleNamespace(is_disabled=True)
        with self.assertRaises(PermissionDenied):
            execute(self.actor, self.prompt, Mock())

    @patch("ai_orchestrator.contact_pilot.Contact.objects")
    def test_scope_and_identity(self, objects):
        predict = Mock()
        matches = objects.select_related.return_value.filter
        for rows in ([], [self.contact, self.contact]):
            matches.return_value = rows
            self.assertEqual(execute(self.actor, self.prompt, predict)["status"], "clarify_or_unsupported")
        matches.return_value = [self.contact]
        self.assertEqual(execute(self.actor, self.prompt, predict)["status"], "search_disabled")
        predict.assert_not_called()
        predict.return_value = ("research", "Other Name", "")
        self.assertEqual(execute(self.actor, self.prompt, predict, public_search=True)["status"],
                         "model_disagreement")

    @patch("contacts.services.profile_discovery.requests.get")
    def test_employer_link_required(self, get):
        report = {"status": "review", "candidates": [{"profile": self.url}],
                  "employer_pages": ["https://www.avendus.com/india/leadership/mira-shah"]}
        get.return_value.status_code = 200
        page = '<title>Mira Shah</title><div class="LeaderInfo_position">Director</div>'
        get.return_value.content = page.encode()
        self.assertIsNone(employer_preview(self.contact, report))
        get.return_value.content = (page+f'<a href="{self.url}">Profile</a>').encode()
        self.assertEqual(employer_preview(self.contact, report)["employer_title"], "Director")
        report["status"] = "conflict"
        self.assertIsNone(employer_preview(self.contact, report))


class BenchmarkTests(SimpleTestCase):
    def test_sample_includes_cross_type_ambiguity_and_sparse_groups(self):
        from .contact_benchmark import sample

        def row(name, kind="BANKER", bank=1, title="VP"):
            return SimpleNamespace(name=name, contact_type=kind, bank_id=bank, designation=title)

        rows = [row("Mira Shah"), row("MIRA SHAH", "OTHER"), row(None),
                row("Ravi Kumar", bank=None), row("Sara Singh", title=" "),
                row("Asha Das"), row("Aman Das")]
        self.assertEqual([group for group, _ in sample(rows)], [
            "complete", "missing_title", "missing_bank", "duplicate", "unsupported", "complete"])

    @patch("ai_orchestrator.contact_benchmark.Contact.objects")
    def test_unsupported_names_never_reach_model(self, objects):
        from .contact_benchmark import benchmark
        objects.order_by.return_value.only.return_value = [
            SimpleNamespace(name="Mira", contact_type="BANKER")]
        actor = SimpleNamespace(is_authenticated=True, is_active=True, is_superuser=True)
        predict = Mock()
        self.assertEqual(benchmark(actor, predict), {("unsupported", "withheld"): 1})
        predict.assert_not_called()
