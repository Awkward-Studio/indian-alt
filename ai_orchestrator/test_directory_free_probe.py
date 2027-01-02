from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from contacts.services.directory_store import Store
from .directory_free_probe import probe
from .test_directory_store import response


class FreeProbeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store("auto", Path(tmp.name), limit=3)
        self.store.endpoint = lambda side: "https://example.org"
        self.store.engines = {"local": ["bing"], "hosted": ["duckduckgo"]}

    @patch("contacts.services.directory_store.requests.get")
    def test_single_engine_cache_and_isolation(self, get):
        get.return_value = response({"results": [{"url": "https://example.org"}]})
        self.assertEqual(probe(self.store, "local", "bing", "Example")[1], "live")
        self.assertEqual(probe(self.store, "local", "bing", "Example")[1], "cached")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs["params"]["engines"], "bing")
        self.assertIsNone(self.store.get("search", "Example", 30))

    @patch("contacts.services.directory_store.requests.get")
    def test_captcha_persists_across_servers(self, get):
        get.return_value = response({"results": [], "unresponsive_engines": [["duckduckgo","CAPTCHA"]]})
        probe(self.store, "hosted", "duckduckgo", "A")
        other = Store("local", self.store.path.parent)
        other.endpoint = self.store.endpoint
        other.engines["local"] = ["duckduckgo"]
        with self.assertRaises(RuntimeError):
            other.fetch("local", "B")
        self.assertEqual(get.call_count, 1)

    @patch("contacts.services.directory_store.requests.get")
    def test_http_rate_limit_pauses_both(self, get):
        get.return_value = response({}, 429)
        probe(self.store, "local", "bing", "A")
        self.assertEqual(probe(self.store, "hosted", "duckduckgo", "B")[1], "paused")
        self.assertEqual(get.call_count, 1)
