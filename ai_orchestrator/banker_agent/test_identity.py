import json
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from .identity import (
    FOLDERS,
    Finding,
    Source,
    adjudicate,
    complete_biographies,
    identify,
    primary_cards,
    replay,
    resolve,
    shortlist,
)

PERSON = {"name": "Ria Das", "id": "case", "firm": "KPMG"}
URL = "https://kpmg.com/in/en/people/r/ria-das"
PAGE = Source("page", URL, "Ria Das Partner", 123)
FINDING = Finding(
    source=1,
    employer="KPMG",
    title="Partner",
    prior_source=0,
    prior_employer="",
    relation="current",
    reason="Direct listing",
)
READ = dict(disposition="current", title="Partner")


class IdentityTests(unittest.TestCase):
    def test_exact_card_two_reads(self):
        r = adjudicate(PERSON, [PAGE], FINDING, READ)
        self.assertEqual((r["status"], r["title"]), ("page_match", "Partner"))
        self.assertFalse(r["automatic_update"])

    def test_disagreement_withholds_title(self):
        for read in [
            dict(READ, title="Senior Partner"),
            dict(READ, disposition="reject"),
        ]:
            r = adjudicate(PERSON, [PAGE], FINDING, read)
            self.assertEqual((r["status"], r["title"]), ("page_hold", ""))
            self.assertEqual(r["page"]["quote"], PAGE.text)

    def test_neighbor_title_is_never_applied(self):
        s = Source("page", URL, "Sam Roy Director Ria Das Partner", 123)
        self.assertEqual(primary_cards(PERSON, [s]), [(1, "KPMG", "Partner")])
        self.assertFalse(
            adjudicate(PERSON, [s], FINDING, dict(READ, title="Director"))["title"]
        )

    def test_reject_unlinked_sources(self):
        for s in (
            Source("snippet", URL, PAGE.text, 0),
            Source("page", "https://example.org/ria", PAGE.text, 0),
            Source("page", URL, "Ria Das previously worked at KPMG.", 0),
            Source("page", "https://kpmg.com/news/interview", PAGE.text, 0),
        ):
            self.assertFalse(resolve(PERSON, [s], FINDING)["title"])
            self.assertFalse(primary_cards(PERSON, [s]))

    def test_name_absent_and_invalid_model_id(self):
        s = Source("page", URL, "Someone Else Partner", 0)
        self.assertEqual(shortlist(PERSON, [s]), {})
        self.assertFalse(
            resolve(PERSON, [PAGE], FINDING.model_copy(update={"source": -1}))["title"]
        )

    def test_collision_blocks_resolution_and_profile(self):
        url = "https://www.linkedin.com/in/ria-das"
        from contacts.services.profile_discovery import profile_url

        s = Source("snippet", url, "Ria Das - Partner at KPMG | LinkedIn", 0)
        r = adjudicate(PERSON, [PAGE, s], FINDING, READ, {profile_url(url)})
        self.assertEqual(r["status"], "identity_hold")
        self.assertFalse(r["profile_source"])
        self.assertFalse(r["title"])

    def test_explicit_move(self):
        s = Source("page", URL, "Ria Das Partner. She previously worked at BDO.", 0)
        c = dict(PERSON, firm="BDO")
        r = adjudicate(c, [s], FINDING, READ)
        self.assertEqual(r["status"], "move_review")
        self.assertFalse(primary_cards(c, [PAGE]))

    def test_only_same_capture_can_restore_history(self):
        html = b"<h1>Ria Das</h1>Partner. She previously worked at BDO."
        for timestamp, ok in ((123, True), (140, False)):
            with patch(
                "ai_orchestrator.banker_agent.research.history",
                return_value=({}, {URL: (timestamp, "ok", zlib.compress(html))}),
            ):
                sources = [PAGE]
                complete_biographies(dict(PERSON, firm="BDO"), sources, None)
                self.assertEqual("BDO" in sources[0].text, ok)

    def test_report_only_missing_never_invokes_worker(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run:
            with self.assertRaises(FileNotFoundError):
                identify(PERSON, [PAGE], Path(tmp), cached_only=True)
            run.assert_not_called()

    def test_offline_empty_evidence_export(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("subprocess.run") as run,
            patch("requests.get") as get,
        ):
            root = Path(tmp)
            path = root / FOLDERS[0]
            path.mkdir()
            (path / "case.json").write_text(
                json.dumps(dict(contact=dict(PERSON, name="=1+1"), evidence=[]))
            )
            result = replay(root, cached_only=True)
            self.assertEqual(result[0]["status"], "unresolved")
            self.assertEqual(result[0]["model_calls"], 0)
            wb = load_workbook(root / "identity-ollama" / "review.xlsx")
            self.assertEqual(wb["Manual review"]["A2"].data_type, "s")
            wb.close()
            run.assert_not_called()
            get.assert_not_called()

    def test_author_pages_are_never_staff_verification(self):
        author = Source("page", "https://kpmg.com/blogs/authors/ria-das", PAGE.text, 0)
        self.assertEqual(
            adjudicate(PERSON, [author], FINDING, READ)["status"], "page_hold"
        )

    def test_missing_reread_holds_exact_role(self):
        self.assertFalse(adjudicate(PERSON, [PAGE], FINDING, None)["title"])

    def test_same_firm_dated_end_needs_review(self):
        old = Source(
            "snippet",
            "https://example.com/profile",
            "Ria Das previously worked at KPMG from June 2019 to July 2021.",
            0,
        )
        r = adjudicate(PERSON, [PAGE, old], FINDING, READ)
        self.assertEqual((r["status"], r["title"]), ("conflict", ""))

    def test_cached_request_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps({"result": FINDING.model_dump()})
            path = Path(tmp)
            self.assertEqual(identify(PERSON, [PAGE], path), (FINDING, 1))
            self.assertEqual(
                identify(PERSON, [PAGE], path, cached_only=True), (FINDING, 0)
            )
            run.assert_called_once()
            receipt = next((path / "inference").glob("*.json"))
            data = json.loads(receipt.read_text())
            data["request"]["model"] = "other"
            receipt.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                identify(PERSON, [PAGE], path, cached_only=True)

    def test_short_role_repeated_in_biography(self):
        page = Source(
            "page",
            URL,
            "Ria Das Director (Investment Banking) Ria Das is Director in our Investment Banking practice.",
            0,
        )
        proposal = FINDING.model_copy(update={"title": "Director (Investment Banking)"})
        self.assertEqual(resolve(PERSON, [page], proposal)["status"], "page_match")

    def test_rejected_firm_never_remains_in_the_summary(self):
        from .identity import align_candidate

        row = dict(
            fields={"firm": {"value": "", "source": None}},
            employer="Old Guess",
            status="lead",
            profile_source=None,
            sources=[3],
        )
        align_candidate(row)
        self.assertEqual(
            (row["employer"], row["sources"], row["status"]), ("", [], "unresolved")
        )
        row["fields"]["firm"].update(value="Recorded Firm", source=4)
        align_candidate(row)
        self.assertEqual(row["employer"], "Recorded Firm")
        self.assertEqual(row["sources"], [4])


class DisputedProfileTests(unittest.TestCase):
    def test_model_picks_different_profile_from_unique_match(self):
        profiles = [
            Source(
                "snippet",
                "https://www.linkedin.com/in/" + slug,
                "Ria Das Director at KPMG " + slug,
                1,
            )
            for slug in ("ria-das", "ria-das-2")
        ]
        with patch(
            "ai_orchestrator.banker_agent.discovery.profile_match",
            return_value=(1, False),
        ):
            result = resolve(PERSON, profiles, FINDING.model_copy(update={"source": 2}))
        self.assertEqual(result["status"], "identity_hold")
        self.assertIsNone(result["profile_source"])
        self.assertFalse(result["linked"])
