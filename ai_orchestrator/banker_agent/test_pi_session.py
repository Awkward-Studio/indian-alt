import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from .evidence import Source, clean
from .pi_session import (
    SessionLogger,
    ToolBridge,
    build_report,
    build_staging_batch,
    enrich_case_from_archive,
    run_pi_session,
    session_activity,
    write_transcript_log,
)
from .research import Case, Ledger


class PiSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Ledger(self.root, live=True, cap=5, per_person=2)
        self.addCleanup(self.db.db.close)
        self.db.pace = lambda *a: None
        self.db.search = Mock(return_value=[])
        self.case = Case(
            {"id": "c1", "name": "Ria Das", "firm": "Elm Capital"},
            self.db,
            {},
            limit=0,
        )
        self.page = "https://elmcapital.com/team"

    def test_tool_bridge_state_sources_and_unread_pages(self):
        self.case.offer(self.page, "Team page")
        bridge = ToolBridge(self.case)
        state = json.loads(bridge.dispatch("get_case_state", {})["text"])
        self.assertEqual(state["name"], "Ria Das")
        self.assertEqual(state["remaining_paid_searches"], 2)
        self.assertGreaterEqual(state["unread_eligible_urls"], 1)

        unread = json.loads(bridge.dispatch("list_unread_pages", {})["text"])
        urls = [item["url"] for item in unread["urls"]]
        self.assertIn(self.page, urls)

    @patch(
        "ai_orchestrator.banker_agent.research.read_resource",
        return_value=("ok", b"<html><body><h2>Ria Das</h2><p>Ria Das Director</p></body></html>"),
    )
    def test_open_all_check_and_accept_employer_review(self, read):
        self.case.routes.clear()
        self.case.offer(self.page, "Team page")
        bridge = ToolBridge(self.case)

        opened = json.loads(bridge.dispatch("open_all_eligible_pages", {})["text"])
        self.assertEqual(opened["ok"], 1)
        self.assertEqual(read.call_count, 1)

        check = json.loads(bridge.dispatch("check_evidence", {})["text"])
        self.assertEqual(check["status"], "review")
        self.assertIn("education_leads", check)
        self.assertIn("past_work", check)

        # Reject fabricated title
        bad = bridge.dispatch(
            "finish_investigation",
            {
                "status": "review",
                "employer": "Elm Capital",
                "title": "Chief Executive Officer",
                "source_ids": [1],
                "basis": "Guessed",
                "stop_reason": "Done",
            },
        )
        self.assertTrue(bad["isError"])
        self.assertFalse(bad["terminate"])

        # Accept grounded title
        good = bridge.dispatch(
            "finish_investigation",
            {
                "status": "review",
                "employer": "Elm Capital",
                "title": "Director",
                "source_ids": [1],
                "basis": "Official employer team page listing.",
                "stop_reason": "Confirmed employer listing",
            },
        )
        self.assertTrue(good["ok"])
        self.assertTrue(good["terminate"])
        self.assertEqual(bridge.accepted_result["title"], "Director")

    def test_search_brave_blocks_duplicates_and_tracks_hits(self):
        self.db.search.return_value = [
            {
                "url": "https://elmcapital.com/people/ria-das",
                "title": "Ria Das - Director at Elm Capital",
                "description": "Ria Das is Director at Elm Capital.",
            }
        ]
        bridge = ToolBridge(self.case)
        gap = json.loads(bridge.dispatch("check_evidence", {})["text"])["unresolved_questions"][0]
        first = bridge.dispatch(
            "search_brave",
            {"query": '"Ria Das" Elm Capital team', "reason": "Find team page", "gap": gap},
        )
        self.assertTrue(first["ok"])
        data = json.loads(first["text"])
        self.assertEqual(data["hits_count"], 1)
        self.assertEqual(len(data["new_unread_urls"]), 1)

        dup = bridge.dispatch(
            "search_brave",
            {"query": 'Elm Capital team "Ria Das"', "reason": "Repeat"},
        )
        self.assertTrue(dup["isError"])
        self.assertEqual(self.db.search.call_count, 1)

    def test_corroborated_two_publishers_and_report_builder(self):
        self.case.sources.extend(
            [
                Source(
                    "snippet",
                    "https://publisher-one.example/bio",
                    "Ria Das is Managing Director at Elm Capital.",
                    1700000000,
                ),
                Source(
                    "snippet",
                    "https://publisher-two.example/profile",
                    "Ria Das serves as the Managing Director at Elm Capital.",
                    1700000000,
                ),
            ]
        )
        bridge = ToolBridge(self.case)
        ev = json.loads(bridge.dispatch("check_evidence", {})["text"])
        self.assertEqual(ev["status"], "corroborated")
        self.assertEqual(ev["title"], "Managing Director")

        accepted = bridge.dispatch(
            "finish_investigation",
            {
                "status": "corroborated",
                "employer": "Elm Capital",
                "title": "Managing Director",
                "source_ids": [1, 2],
                "basis": "Two publishers agree.",
                "stop_reason": "Two publishers corroborated",
            },
        )
        self.assertTrue(accepted["terminate"])

        report = build_report(
            bridge,
            {
                "conversationId": "conv-1",
                "submissionId": 1,
                "requestId": "req-1",
                "entryCount": 4,
                "toolCalls": 2,
                "accepted": True,
                "reused": False,
                "status": "done",
                "usage": {"models": {"studio/qwen/qwen3.8-27b": {"totalTokens": 200}}, "tools": {}},
                "transcript": [
                    {
                        "role": "assistant",
                        "stopReason": "toolUse",
                        "toolCalls": [{"name": "check_evidence", "arguments": {}}],
                    },
                    {"role": "toolResult", "toolName": "check_evidence", "isError": False, "text": "{}"},
                ],
            },
            0,
        )
        self.assertEqual(report["status"], "corroborated")
        self.assertEqual(report["title"], "Managing Director")
        self.assertFalse(report["automatic_update"])
        self.assertEqual(report["session"]["tool_calls"], 2)

    def test_lead_cannot_carry_unverified_title(self):
        bridge = ToolBridge(self.case)
        bad = bridge.dispatch(
            "finish_investigation",
            {
                "status": "lead",
                "employer": "Elm Capital",
                "title": "Director",
                "source_ids": [],
                "basis": "Snippet guess.",
                "stop_reason": "Done",
            },
        )
        self.assertTrue(bad["isError"])
        self.assertFalse(bad["terminate"])

    def test_real_node_session_end_to_end_with_mock_studio(self):
        mock = self.root / "mock-studio.mjs"
        mock.write_text(
            """
            let step = 0;
            globalThis.fetch = async (url, init) => {
              step += 1;
              if (step === 1) {
                return Response.json({
                  id: 's1', usage: { prompt_tokens: 40, completion_tokens: 15 },
                  choices: [{ finish_reason: 'tool_calls', message: { role: 'assistant', content: null,
                    tool_calls: [{ id: 'c1', type: 'function', function: { name: 'check_evidence', arguments: '{}' } }] } }],
                });
              }
              return Response.json({
                id: 's2', usage: { prompt_tokens: 60, completion_tokens: 20 },
                choices: [{ finish_reason: 'tool_calls', message: { role: 'assistant', content: 'No sources match yet.',
                  tool_calls: [{ id: 'c2', type: 'function', function: { name: 'finish_investigation',
                    arguments: JSON.stringify({ status: 'unresolved', employer: '', title: '', source_ids: [], basis: 'No sources.', stop_reason: 'Exhausted' }) } }] } }],
              });
            };
            """
        )
        dest = self.root / "run"
        (dest / "sessions").mkdir(parents=True)
        sqlite_path = dest / "sessions" / "c1.sqlite3"
        bridge = ToolBridge(self.case)
        logger = SessionLogger(
            "Ria Das",
            progress_path=dest / "progress.log",
            transcript_path=dest / "sessions" / "c1.transcript.log",
            jsonl_path=dest / "sessions" / "c1.transcript.jsonl",
            echo=False,
        )
        with patch.dict("os.environ", {"NODE_OPTIONS": f"--import={mock.as_uri()}"}):
            out = run_pi_session(
                sqlite_path,
                bridge,
                backend="studio",
                model="qwen/qwen3.8-27b",
                instance="loaded-27b",
                logger=logger,
            )
        self.assertTrue(out["accepted"])
        self.assertEqual(out["toolCalls"], 2)
        progress = (dest / "progress.log").read_text(encoding="utf-8")
        self.assertIn("No sources match yet.", progress)
        self.assertIn("tool_call check_evidence", progress)
        jsonl_lines = [
            json.loads(line)
            for line in (dest / "sessions" / "c1.transcript.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        self.assertTrue(any(e.get("type") == "assistant" and e.get("text") == "No sources match yet." for e in jsonl_lines))
        rendered = write_transcript_log(sqlite_path, "Ria Das", dest / "sessions" / "c1.transcript.log")
        self.assertIn("ASSISTANT", rendered)
        self.assertIn("No sources match yet.", rendered)
        report = build_report(bridge, out, 0)
        (dest / "c1.json").write_text(json.dumps(report))
        rows = session_activity(dest)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "Ria Das")
        self.assertEqual(rows[0][7], 2)
        self.assertTrue(rows[0][7])

    def test_date_context_freshness_unlimited_reads_and_staging_batch(self):
        bridge = ToolBridge(self.case, max_page_reads=0)
        state = json.loads(bridge.dispatch("get_case_state", {})["text"])
        self.assertIn("today_local", state)
        self.assertIn("recent_years", state)
        self.assertEqual(state["remaining_page_reads"], "unlimited")

        self.case.sources.append(Source("snippet", self.page, "Ria Das at Elm Capital", 1700000000))
        gap = json.loads(bridge.dispatch("check_evidence", {})["text"])["unresolved_questions"][0]
        bridge.dispatch(
            "search_brave",
            {"query": '"Ria Das" Elm Capital move', "reason": "Check 2026 move", "gap": gap, "freshness": "py"},
        )
        self.assertEqual(self.db.search.call_args.kwargs.get("freshness"), "py")

        self.assertNotIn("font-size", clean(".heading { font-size: 3em; } Ria Das Partner"))

        dest = self.root / "stage"
        dest.mkdir()
        c_corr = {"id": "11111111-1111-1111-1111-111111111111", "name": "Ria Das", "firm": "Elm Capital"}
        c_conf = {"id": "22222222-2222-2222-2222-222222222222", "name": "Dev Roy", "firm": "Old Firm"}
        (dest / f"{c_corr['id']}.json").write_text(
            json.dumps(
                {
                    "contact": c_corr,
                    "status": "corroborated",
                    "employer": "Elm Capital",
                    "title": "Partner",
                    "sources": [1, 2],
                    "basis": "Two publishers agree.",
                    "automatic_update": False,
                    "evidence": [
                        {"kind": "snippet", "url": "https://one.example/a", "text": "Ria Das is Partner at Elm Capital.", "timestamp": 1700000000, "page": 0},
                        {"kind": "snippet", "url": "https://two.example/b", "text": "Ria Das serves as the Partner at Elm Capital.", "timestamp": 1700000000, "page": 0},
                    ],
                }
            )
        )
        (dest / f"{c_conf['id']}.json").write_text(
            json.dumps(
                {
                    "contact": c_conf,
                    "status": "conflict",
                    "employer": "New Firm",
                    "title": "Managing Director",
                    "sources": [1],
                    "basis": "Possible move from Old Firm to New Firm.",
                    "automatic_update": False,
                    "evidence": [
                        {"kind": "page", "url": "https://newfirm.example/team", "text": "Dev Roy joined New Firm after leaving Old Firm.", "timestamp": 1700000000, "page": 0},
                    ],
                }
            )
        )
        items = build_staging_batch(dest, [c_corr, c_conf])
        self.assertEqual(len(items), 2)
        by_id = {x["contact_id"]: x for x in items}
        self.assertEqual(by_id[c_corr["id"]]["proposed"], "Partner")
        self.assertEqual(by_id[c_conf["id"]]["field"], "bank")
        self.assertEqual(by_id[c_conf["id"]]["proposed"], "")
        self.assertIn("resolution", by_id[c_conf["id"]])

    def test_read_sources_batch_and_archive_enrichment(self):
        pr_dir = self.root / "banker-agent" / "production-review-30"
        pr_dir.mkdir(parents=True)
        long_text = "Ria Das is Managing Director at Elm Capital. " + ("Detail sentence. " * 60)
        (pr_dir / "c1.json").write_text(
            json.dumps(
                {
                    "pages": [
                        {
                            "kind": "page",
                            "url": "https://elmcapital.com/team/ria",
                            "text": long_text,
                            "timestamp": 1700000000,
                            "page": 0,
                        }
                    ]
                }
            )
        )
        stats = enrich_case_from_archive(self.case, self.root)
        self.assertEqual(stats["extra_sources_loaded"], 1)
        bridge = ToolBridge(self.case)
        batch = json.loads(bridge.dispatch("read_sources", {"source_ids": [1]})["text"])
        self.assertEqual(batch["returned"], 1)
        self.assertFalse(batch["sources"][0]["truncated"])
        self.assertEqual(batch["sources"][0]["text"], long_text)

    @patch(
        "ai_orchestrator.banker_agent.research.read_resource",
        return_value=(
            "ok",
            b"<html><body><h2>Ria Das</h2><p>Ria Das Vice President</p><p>Extra biography section with career details and deals.</p></body></html>",
        ),
    )
    def test_employer_page_beats_corroborated_and_flags_title_discrepancy(self, _read):
        self.case.routes.clear()
        self.case.offer(self.page, "Team page")
        self.case.sources.extend(
            [
                Source("snippet", "https://zoominfo.example/ria", "Ria Das is Senior Vice President at Elm Capital.", 1700000000),
                Source("snippet", "https://rocketreach.example/ria", "Ria Das serves as the Senior Vice President at Elm Capital.", 1700000000),
            ]
        )
        bridge = ToolBridge(self.case)
        bridge.dispatch("open_all_eligible_pages", {})
        ev = json.loads(bridge.dispatch("check_evidence", {})["text"])
        self.assertEqual(ev["status"], "review")
        self.assertEqual(ev["title"], "Vice President")
        self.assertTrue(any(d["title"] == "Senior Vice President" for d in ev["title_discrepancies"]))
        # Reject 'corroborated' when employer page establishes 'review'
        bad = bridge.dispatch(
            "finish_investigation",
            {
                "status": "corroborated",
                "employer": "Elm Capital",
                "title": "Senior Vice President",
                "source_ids": [1, 2],
                "basis": "Two snippets.",
                "stop_reason": "Done",
            },
        )
        self.assertTrue(bad["isError"])
        self.assertIn("status='review'", bad["text"])
        # Verify full page text was captured beyond the single card
        self.assertIn("Extra biography section", self.case.full_pages[self.page]["text"])
