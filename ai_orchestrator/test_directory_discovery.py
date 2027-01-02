import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from contacts.services.directory_store import Store
from .directory_audit import replay
from .directory_discovery import classify
from .directory_evidence import collect, passages
from .directory_web import candidate


class DiscoveryReplayTests(TestCase):
    @patch("ai_orchestrator.directory_evidence._read")
    def test_short_name_requires_page_brand(self, read):
        url = "https://abc.global/people/amy-roy"
        body = b"<div><h1>Amy Roy</h1><p>Partner</p></div>"
        read.return_value = "ok", body
        self.assertFalse(passages(collect("Amy Roy","ABC",[url])))
        read.return_value = "ok", b"<title>Amy Roy - ABC</title>" + body
        self.assertEqual(collect("Amy Roy","ABC",[url])["fields"]["title"], {url:"Partner"})

    @patch("ai_orchestrator.directory_evidence._read")
    def test_upgrade_and_honorific(self, read):
        read.return_value = "ok", b"<div><h3>Ms. Amy Roy</h3><p>Vice President</p></div>"
        url = "https://example.org/the_group.php"
        bundle = collect("Amy Roy","Example Ltd",["http://example.org/the_group.php"])
        read.assert_called_once_with(url)
        self.assertEqual(bundle["fields"]["title"], {url:"Vice President"})
        self.assertIsNone(candidate("http://example.org@localhost/team","Example Ltd"))
        self.assertIsNone(candidate("http://example.org.evil.com/team","Example Ltd"))

    def test_snippets_are_not_verified(self):
        hit = dict(title="Amy Roy, Partner at Example",url="https://press.org/bio")
        post = dict(hit,url="https://www.linkedin.com/posts/hiring")
        news = dict(hit,url="https://example.org/portfolio/amy-roy")
        named,leads = classify("Amy Roy","Example Ltd",[hit,hit,post,news])
        self.assertEqual(len(leads),1)
        self.assertFalse(named)
        self.assertEqual(leads[0]["confidence"],"unverified")
        self.assertFalse(passages(collect("Amy Roy","Example Ltd",[],hits=[hit])))

    def test_offline_replay_recovers_filtered_result(self):
        with TemporaryDirectory() as d:
            store = Store("offline",Path(d))
            url = "https://example.org/board"
            hits = [dict(title="Amy Roy, Director at Example",url=url)]
            store.put("search","query","local",json.dumps(dict(results=hits)).encode())
            store.put("page",url,"ok",b"<div><h2>Amy Roy</h2><p>Director</p></div>")
            record = dict(contact=dict(name="Amy Roy",firm="Example"),queries=["query","absent"])
            row = replay([record],store=store)[0]
            self.assertEqual(row["raw_hits"],1)
            self.assertEqual(row["missing_queries"],1)
            self.assertEqual(row["selected"]["fields"]["title"],{url:"Director"})
            self.assertEqual(store.calls,0)
