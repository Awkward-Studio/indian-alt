import sqlite3
import tempfile
import zlib
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from .directory_history import compare, logo_text


class HistoryTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_saved_title_conflict(self):
        path = self.root / "research.sqlite3"
        db = sqlite3.connect(path)
        db.execute("create table snapshots(kind, lookup, stamp, source, payload)")
        body = zlib.compress(b"<title>ITI Capital</title><div><h3>Ada Roy</h3><p>Vice President</p></div>")
        for host in ("iticapital.in", "unrelated.example"):
            db.execute("insert into snapshots values('page',?,100,'ok',?)", ("https://" + host + "/", body))
        db.commit()
        db.close()
        original = path.read_bytes()
        report = dict(contact=dict(name="Ada Roy", firm="ITI Capital Ltd.", id="1"),
                      role_evidence=[dict(level="svp", text="Senior Vice President")],
                      resolution=dict(hold=False), selected=dict(grounded=dict(title="SVP")))
        compare([report], [path, path])
        self.assertEqual(len(report["saved_titles"]), 1)
        self.assertTrue(report["resolution"]["hold"])
        self.assertTrue(report["selected"]["title_conflict"])
        self.assertIsNone(report["resolution"]["dated_preference"])
        self.assertNotIn("title", report["selected"]["grounded"])
        self.assertEqual(path.read_bytes(), original)

    @patch("ai_orchestrator.directory_history.requests.post")
    def test_logo_requires_opt_in_and_reuses_cache(self, post):
        self.assertIsNone(logo_text("image", self.root, False))
        post.assert_not_called()
        post.return_value.json.return_value = {"response": "ABC"}
        self.assertEqual(logo_text("image", self.root, True), "ABC")
        self.assertEqual(logo_text("image", self.root, False), "ABC")
        post.assert_called_once()

    @patch("ai_orchestrator.directory_history.requests.post")
    def test_bad_response_does_not_block_retry(self, post):
        post.return_value.json.side_effect = ValueError
        self.assertIsNone(logo_text("image", self.root, True))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_named_employer_card_preserves_profile_and_latest_capture(self):
        path = self.root / "research.sqlite3"
        db = sqlite3.connect(path)
        db.execute("create table snapshots(kind, lookup, stamp, source, payload)")
        body = zlib.compress(b'<title>ITI Capital</title><div><h3>Ada Roy</h3><p>Vice President</p>'
                             b'<a href="https://www.linkedin.com/in/ada-roy/">Profile</a></div>')
        for stamp in (100, 200):
            db.execute("insert into snapshots values('page',?,?, 'ok',?)", ("https://iticapital.in/",stamp,body))
        db.commit()
        db.close()
        report = dict(contact=dict(name="Ada Roy", firm="ITI Capital Ltd.", id="1"),
                      role_evidence=[], resolution=dict(hold=False), selected={})
        compare([report], [path, path])
        self.assertEqual(report["saved_profiles"], [dict(source="https://iticapital.in/",
                         profile="https://www.linkedin.com/in/ada-roy/",captured="1970-01-01T00:03:20+00:00")])
