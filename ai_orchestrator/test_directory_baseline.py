import json
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from contacts.services.directory_store import Store
from .directory_baseline import baseline, digest, measure, offline
from .directory_identity import resolve
from .directory_sources import linkedin_profiles


class OfflineControlTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store("offline", self.root, limit=0)
        self.net = offline()
        self.net.__enter__()
        self.addCleanup(self.net.__exit__, None, None, None)

    def test_missing_snapshot_is_not_departure(self):
        checkpoint = self.root / "input.json"
        reference = self.root / "audit.json"
        person = dict(name="Ada Roy", firm="Willow Capital")
        checkpoint.write_text(json.dumps([dict(contact=person, queries=["missing"])]))
        reference.write_text(json.dumps([dict(**person, status="missing_snapshot")]))
        original = digest(self.store.path)
        report = baseline(checkpoint, reference)
        self.assertEqual(digest(self.store.path), original)
        self.assertEqual(report["counts"]["missing_queries"], 1)
        self.assertEqual(report["counts"]["verified"], 0)
        self.assertNotIn("Ada Roy", json.dumps(report))

    def test_duplicate_alias_and_namesake(self):
        first = dict(title="Ada Roy - Partner at Willow Capital",
                     url="https://www.linkedin.com/in/ada-roy/")
        alias = dict(first, url="https://in.linkedin.com/in/ada-roy?trk=foo")
        other = dict(first, url="https://www.linkedin.com/in/ada-roy-two/")
        profiles = linkedin_profiles("Ada Roy", "Willow Capital", [first, alias, first])
        self.assertEqual(len(profiles["profiles"]), 1)
        bundle = dict(fields={"title": {}, "education": {}}, links=[], conflict=False)
        resolve("Ada Roy", "Willow Capital", None, bundle, [first, alias, other])
        self.assertTrue(bundle["conflict"])
        self.assertFalse(bundle["identity"]["verified"])

    def test_source_order_change_invalidates_prediction(self):
        person = dict(name="Ada Roy", firm="Willow Capital")
        sources = {"https://a.example": "Partner", "https://b.example": "Director"}
        before = dict(fields={"title": sources}, extraction={"title": "Partner"})
        after = dict(fields={"title": dict(reversed(sources.items()))})
        old = dict(**person, selected=before, status="passages")
        with patch("ai_orchestrator.directory_baseline.replay",
                   return_value=[dict(selected=after, status="passages")]):
            result = measure([dict(contact=person)], [old], self.store)
        self.assertEqual(result["drift"][0]["changes"], ["packet"])

    def test_candidate_change_is_reported(self):
        person = dict(name="Ada Roy", firm="Willow Capital")
        old = dict(**person, status="passages", selected={"linkedin": {"candidate": None}})
        new = dict(status="passages", selected={"linkedin": {"candidate": "https://example.org"}})
        with patch("ai_orchestrator.directory_baseline.replay", return_value=[new]):
            result = measure([dict(contact=person)], [old], self.store)
        self.assertEqual(result["drift"], [{"row": 1, "changes": ["candidate"]}])


class AccessGuardTests(TestCase):
    def test_even_swallowed_network_attempts_fail(self):
        with self.assertRaisesRegex(AssertionError, "external access"):
            with offline():
                with self.assertRaises(AssertionError):
                    socket.getaddrinfo("example.invalid", 443)
