import os
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from .directory_brave import Memory
from .directory_browser import shell, render
from .directory_evidence import scoped_card


URL = "https://example.org/team"
SHELL = b'<div id="root"></div><script src="/main.js"></script><noscript>Enable JavaScript</noscript>'


class BrowserTests(TestCase):
    def test_gates(self):
        self.assertTrue(shell(URL, SHELL))
        for url in ("http://example.org", "https://www.linkedin.com/in/abc", "https://127.0.0.1/"):
            self.assertFalse(shell(url, SHELL))
        for raw in (b"Verify you are human", b"CAPTCHA", b"Access denied", b"Blog " * 200):
            self.assertFalse(shell(URL, raw + SHELL))

    def test_blocked_asset_stops_without_cross_origin(self):
        load = Mock(return_value=("429", b""))
        state, body = render(URL, b'<script src="https://other.org/x.js"></script>'+SHELL, load)
        load.assert_called_once_with("https://example.org/main.js")
        self.assertEqual((state, body), ("asset_blocked", b'<script src="https://other.org/x.js"></script>'+SHELL))

    @patch("ai_orchestrator.directory_browser.render", return_value=("rendered", b"visible"))
    def test_cache_and_cap(self, browser):
        with tempfile.TemporaryDirectory() as folder:
            store = Memory(Path(folder))
            store.browser = True
            store.pace = Mock()
            self.addCleanup(store.db.close)
            reader = Mock(return_value=("ok", SHELL))
            self.assertEqual(store.page(URL, reader), ("ok", b"visible"))
            self.assertEqual(store.page(URL, reader), ("ok", b"visible"))
            reader.assert_called_once()
            self.assertEqual(store.get("raw_shell", URL, 30)[2], SHELL)
            store.page(URL+"2", reader)
            self.assertEqual(store.page(URL+"3", reader), ("ok", SHELL))
            self.assertEqual(browser.call_count, 2)
            self.assertEqual(store.page(URL+"4", lambda u: ("403", b"")), ("403", b""))
            self.assertEqual(browser.call_count, 2)

    @skipUnless(Path(os.getenv("PLAYWRIGHT_BROWSERS_PATH", Path(sys.prefix)/"pw-browsers")).exists(),
                "optional Chromium missing")
    def test_offline_browser_extracts_one_card(self):
        script = b"""document.getElementById('root').innerHTML =
          '<section><h2>Ada Roy</h2><p>Partner, Corporate Finance</p>' +
          '<a href="https://www.linkedin.com/in/ada-roy/">Profile</a></section>' +
          '<section><h2>Other Person</h2><p>Director</p></section>';"""
        status, body = render(URL, SHELL, lambda url: ("ok", script))
        self.assertEqual(status, "rendered")
        role, _, links = scoped_card(BeautifulSoup(body, "html.parser"), "Ada Roy")
        self.assertIn("Partner", role)
        self.assertNotIn("Director", role)
        self.assertEqual(links, ["https://www.linkedin.com/in/ada-roy/"])
