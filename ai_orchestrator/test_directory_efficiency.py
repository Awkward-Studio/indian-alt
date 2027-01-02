import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
from .directory_brave import Memory, analyze, unique_hits
from .directory_page_cache import team_archive
from .directory_verification import labelled_degrees


class EfficiencyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Memory(self.root / "source")
        self.addCleanup(self.store.db.close)
        self.url = "https://atlas.com/team"
        self.body = b"<div><h2>Ada Roy</h2>Director</div>"

    def test_capture_time_and_no_resend(self):
        self.store.put("page", self.url, "ok", self.body)
        stamp, _, _ = self.store.get("page", self.url, 60)
        m = Memory(self.root / "banker-campaign-v1")
        self.addCleanup(m.db.close)
        m.team_cache = team_archive(self.root)
        reader = Mock(side_effect=AssertionError)
        self.assertEqual(m.page(self.url, reader), ("ok", self.body))
        self.assertEqual(m.page_stamps[self.url], stamp)
        self.assertFalse(team_archive(self.root, now=stamp+8*86400))
        reader.assert_not_called()

    def test_identical_shell_only_and_never_after_failure(self):
        shell = b'<script src="/app.js"></script><div id="root"></div>'
        self.store.put("raw_shell", self.url, "ok", shell)
        self.store.put("rendered", self.url, "ok", self.body)
        self.store.put("page", self.url, "ok", shell)
        self.assertEqual(zlib.decompress(team_archive(self.root)[self.url][1]), self.body)
        self.store.put("page", self.url, "ok", shell.replace(b"app.js", b"new.js"))
        self.assertNotIn(self.url, team_archive(self.root))
        self.store.put("page", self.url, "403", b"")
        self.assertNotIn(self.url, team_archive(self.root))

    def test_repeated_hits_preserve_a_changed_title(self):
        a = dict(title="Ada Roy", description="Director", url=self.url)
        b = dict(a, description="Partner")
        self.assertEqual(unique_hits([a, a, b]), [a, b])

    @patch("ai_orchestrator.directory_brave.gemma", side_effect=AssertionError)
    def test_exact_employer_title_needs_no_model(self, predict):
        bundle = dict(fields={"title": {self.url: "Director"}, "education": {}}, conflict=False)
        analyze(self.store, {"name":"Ada Roy", "firm":"Atlas"}, [], bundle)
        self.assertEqual(bundle["grounded"]["title"]["url"], self.url)
        predict.assert_not_called()

    def test_degree_labels_are_scoped_and_screened(self):
        def extract(body):
            return labelled_degrees(BeautifulSoup(body, "html.parser"), "Ada Roy")
        heading = "<h1>Ada Roy</h1>"
        self.assertEqual(extract(heading+"<h3>Degree</h3><p>MSc. Finance</p>"), ["MSc. Finance"])
        self.assertFalse(extract(heading+"<h3>Degree</h3><p>MBA candidate</p>"))
        self.assertFalse(extract(heading+"<h1>Someone Else</h1><h3>Degree</h3><p>MBA</p>"))

    @patch("ai_orchestrator.directory_evidence._read")
    def test_complete_card_does_not_hide_named_conflict(self, read):
        from .directory_evidence import collect
        urls = ["https://atlas.com/team", "https://atlas.com/"]
        read.side_effect = lambda u: ("ok", (
            "<div><h2>Ada Roy</h2><p>"+("Director" if u == urls[0] else "Partner")+
            "</p><p>MBA</p></div>").encode())
        hits = [dict(url=u, title="Ada Roy", description="Atlas team") for u in urls]
        b = collect("Ada Roy", "Atlas", urls, hits=hits, primary_only=True)
        self.assertEqual(read.call_count, 2)
        self.assertTrue(b["title_conflict"])
        self.assertFalse(b["fields"]["title"])
