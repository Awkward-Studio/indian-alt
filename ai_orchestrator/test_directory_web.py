from unittest import TestCase
from unittest.mock import patch

from .directory_evidence import collect
from .directory_web import public_url, read_public, candidate


class DiscoveryTests(TestCase):
    def test_untrusted_links(self):
        for raw in ("http://example.com", "https://user@example.com", "https://127.0.0.1",
                    "https://a.com:8080", "https://a.com/../admin", "https://[::1]/"):
            self.assertIsNone(public_url(raw))
        self.assertIsNone(candidate("https://example.com.evil.org/team", "Example"))
        self.assertIsNone(candidate("https://example.net/team", "Example", "example.com"))

    @patch("ai_orchestrator.directory_web.urllib3.HTTPSConnectionPool")
    @patch("ai_orchestrator.directory_web.socket.getaddrinfo")
    def test_reject_mixed_dns(self, dns, pool):
        dns.return_value = [(2, 1, 6, "", (ip, 443)) for ip in ("8.8.8.8", "169.254.169.254")]
        self.assertEqual(read_public("https://example.com")[0], "blocked_address")
        pool.assert_not_called()

    @patch("ai_orchestrator.directory_evidence._read")
    def test_follow_and_scope(self, read):
        read.side_effect = [("ok", b'<a href="/people">Team</a><a href="https://fake.org/team">People</a>'),
            ("ok", b'<article><header><h3>Jane Doe</h3></header><p>MBA, X</p><div>Role</div>'
                   b'<span>Senior Associate</span></article><article><h3>Max Ray</h3><p>B.Com</p></article>')]
        data = collect("Jane Doe", "Example Ltd", ["https://example.com/"])
        self.assertEqual(read.call_count, 2)
        self.assertEqual(data["fields"]["title"], {"https://example.com/people": "Senior Associate"})
        self.assertEqual(data["fields"]["education"], {"https://example.com/people": "MBA, X"})

    @patch("ai_orchestrator.directory_evidence._read")
    def test_external_evidence_is_a_lead(self, read):
        read.return_value = ("ok", b"<p>Jane Doe is CEO of Example.</p>")
        data = collect("Jane Doe", "Example", ["https://news.org/profile/jane-doe"])
        self.assertEqual(len(data["related"]), 1)
        self.assertFalse(data["fields"]["title"])

    @patch("ai_orchestrator.directory_evidence._read")
    def test_conflicting_role(self, read):
        read.return_value = ("ok", b"<div><h3>Jane Doe</h3><p>Position: Vice President</p>"
                            b"<p>Jane is an Associate with Example.</p><p>MBA</p></div>")
        data = collect("Jane Doe", "Example", ["https://example.com/team"])
        self.assertFalse(data["fields"]["title"])
        self.assertTrue(data["fields"]["education"])

    @patch("ai_orchestrator.directory_sync.search")
    def test_budget_shares_team_search(self, search):
        from .directory_sync import Budget
        budget = Budget(1)
        budget.lookup("company team")
        budget.lookup("company team")
        self.assertEqual(budget.used, 1)
        search.assert_called_once()
        with self.assertRaises(RuntimeError):
            budget.lookup("new company")

    @patch("ai_orchestrator.directory_evidence._read")
    def test_skip_other_bios(self, read):
        read.return_value = ("ok", b'<a href="/team/max-ray">Max Ray</a><a href="/team/jane-doe">Jane Doe</a>')
        collect("Jane Doe", "Example", ["https://example.com/team"])
        self.assertEqual(read.call_count, 2)
        read.assert_called_with("https://example.com/team/jane-doe")

    @patch("ai_orchestrator.directory_evidence._read")
    def test_adjacent_unwrapped_people(self, read):
        read.return_value = ("ok", b'<div><h2>Jane Doe</h2><h2>Max Ray</h2><p>Associate</p></div>')
        data = collect("Jane Doe", "Example", ["https://example.com/team"])
        self.assertFalse(data["fields"]["title"])
