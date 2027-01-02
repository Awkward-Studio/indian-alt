from unittest import TestCase
from unittest.mock import patch

from .banker_pages import biography


class BiographyTests(TestCase):
    @patch("ai_orchestrator.banker_pages.requests.get")
    def test_scope(self, get):
        for url in ("https://avendus.com.evil.test/mira-shah", "https://avendus.com/different-name",
                    "https://avendus.com@evil.test/mira-shah", "http://avendus.com/mira-shah"):
            self.assertIsNone(biography(url, "Mira Shah", "Avendus"))
        get.assert_not_called()

    @patch("ai_orchestrator.banker_pages.requests.get")
    def test_heading_and_links(self, get):
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        response.iter_content.return_value = iter([
            b'<h1>Mira Shah</h1><p>Director</p><a href="https://in.linkedin.com/in/mira/">Profile</a>'
            b'<footer><a href="https://in.linkedin.com/in/other/">Other</a></footer>'])
        page = biography("https://avendus.com/mira-shah", "Mira Shah", "Avendus")
        self.assertEqual(page["profile_links"], ["https://www.linkedin.com/in/mira/"])
        self.assertEqual(page["preview"][0], "Director")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch("ai_orchestrator.banker_pages.requests.get")
    def test_refusal(self, get):
        get.return_value.__enter__.return_value.status_code = 403
        page = biography("https://avendus.com/mira-shah", "Mira Shah", "Avendus")
        self.assertNotIn("preview", page)

    @patch("ai_orchestrator.banker_pages.requests.get")
    def test_team_page_separates_people(self, get):
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        response.iter_content.return_value = iter([
            b'<html><body>', b'<div><h2>Jane Shah</h2><p>Associate</p></div>'
            b'<div><h2>Ben Ray</h2><p>Partner</p><a href="https://in.linkedin.com/in/ben/">Ben</a></div>'])
        page = biography("https://fundtq.com/our-leadership/", "Jane Shah", "FundTQ")
        self.assertEqual(page["preview"], ["Associate"])
        self.assertEqual(page["profile_links"], [])
