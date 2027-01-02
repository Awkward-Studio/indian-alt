"""Pi session regression suite. All providers, page readers and browsers are mocked."""

import json
import os
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

from .assessment import VERSION
from .evidence import Source
from .pi_session import ToolBridge, run_pi_session
from .pi_workflow import restore_state
from .research import Case, Ledger


C = dict(id="c1", name="Ria Das", firm="Elm Capital")
URL = "https://elmcapital.com/team"
QUERY = dict(query='"Ria Das" "Elm Capital" team', reason="Verify current role")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "session.sqlite3"
        self.db = Ledger(self.root, live=True, cap=5, per_person=1)
        self.addCleanup(self.db.db.close)
        self.db.pace = Mock()
        self.case = self.fresh()
        self.bridge = ToolBridge(self.case)
        for name in ("requests.get", "read_resource", "render"):
            target = patch(f"ai_orchestrator.banker_agent.research.{name}", side_effect=AssertionError(name))
            self.addCleanup(target.stop)
            setattr(self, name.split(".")[-1], target.start())

    def fresh(self):
        return Case(C, self.db, {}, limit=0)

    def call(self, name, **kwargs):
        response = self.bridge.dispatch(name, kwargs)
        self.assertTrue(response["ok"], response)
        return json.loads(response["text"])

    def test_ranked_batches_and_budget(self):
        self.assertEqual(self.call("get_case_state")["remaining_page_reads"], "unlimited")
        self.bridge = ToolBridge(self.case, max_page_reads=12)
        self.read_resource.side_effect = lambda *a, **k: ("ok", b"<body>No evidence</body>")
        for i in range(14):
            self.case.offer(f"https://example.org/team-{i}", "directory")
        self.case.offer(URL, "Ria Das profile")
        self.assertEqual(self.call("list_unread_pages")["urls"][0]["url"], URL)
        counts = [self.call("open_all_eligible_pages")["attempted"] for _ in range(6)]
        self.assertEqual(counts, [4, 2, 2, 2, 2, 0])
        self.assertEqual(self.read_resource.call_count, 12)
        self.assertEqual(self.call("get_case_state")["remaining_page_reads"], 0)

    def test_browser_budget_and_pdf_query(self):
        html = b'<div id="root"></div><script src="/app.js"></script>'
        self.read_resource.side_effect = lambda *a, **k: ("ok", html)
        self.render.side_effect = lambda *a: ("rendered", b"<body>Rendered data</body>")
        for i in range(3):
            url = f"{URL}/{i}"
            self.case.offer(url, "Team")
            self.call("open_page", url=url)
        self.assertEqual(self.render.call_count, 2)
        url = URL + "/report.pdf?year=2024"
        self.case.routes[url] = "Report"
        self.call("open_page", url=url)
        self.assertTrue(self.read_resource.call_args.kwargs["pdf"])
        self.assertEqual(self.render.call_count, 2)

    def test_long_document_windows_and_id_recovery(self):
        text = "x " * 3200 + "Ria Das is Director at Elm Capital. " + "more " * 2000
        self.case.sources.append(Source("page", URL, "Ria Das", time.time()))
        self.case.full_pages[URL] = dict(text=text)
        for _ in range(2):
            row = self.call("read_sources", source_ids=[1, 300, True])
            self.assertIn("Ria Das", row["sources"][0]["text"])
            self.assertEqual(row["invalid_ids"], [300, True])
        self.assertTrue(row["sources"][0]["already_read"])
        page = self.call("read_sources", source_ids=[1], offset=row["sources"][0]["next_offset"])
        self.assertEqual(page["sources"][0]["start"], row["sources"][0]["end"])
        result = self.call("find_evidence", phrase="Director")
        self.assertEqual(result["total"], 1)
        self.assertIn("Director", result["matches"][0]["text"])
        self.assertEqual(self.call("compare_claims")["status"], self.call("check_evidence")["status"])
        self.assertIn("list_sources", self.bridge.dispatch("read_sources", {"source_ids":[300]})["text"])

    @patch("ai_orchestrator.banker_agent.research.config", return_value="test")
    def test_search_allowed_without_reading_all_pages_or_check_evidence(self, _config):
        self.get.side_effect = None
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = {"web": {"results": [dict(url=URL, title="Ria Das")]}}
        self.case.offer(URL, "Ria Das profile")
        reply = self.bridge.dispatch("search_brave", QUERY)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.get.call_count, 1)
        # Duplicate query is still rejected.
        dup = self.bridge.dispatch("search_brave", QUERY)
        self.assertFalse(dup["ok"])
        self.assertEqual(self.get.call_count, 1)

    @patch("ai_orchestrator.banker_agent.research.config", return_value="test")
    def test_cold_start_first_search_overrides_py_to_any(self, _config):
        self.get.side_effect = None
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = {"web": {"results": []}}
        reply = self.bridge.dispatch("search_brave", {**QUERY, "freshness": "py"})
        self.assertTrue(reply["ok"], reply)
        data = json.loads(reply["text"])
        self.assertEqual(data["freshness"], "any")
        self.assertIn("cold-start", data["freshness_note"])

    @patch("ai_orchestrator.banker_agent.research.config", return_value="test")
    def test_durable_paid_receipt_and_resumption(self, _config):
        self.get.side_effect = None
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = {"web":{"results":[dict(url=URL,title="Ria Das")]}}
        restore_state(self.bridge, self.path, True)
        ev = self.call("check_evidence")
        q = {**QUERY, "gap":ev["unresolved_questions"][0]}
        self.call("search_brave", **q)
        fresh = ToolBridge(self.fresh())
        self.assertTrue(restore_state(fresh, self.path, True))
        self.assertEqual(fresh.new_searches, 1)
        self.assertEqual(self.db.spent(), 1)
        self.assertEqual(fresh.case.sources, self.case.sources)
        self.assertFalse(fresh.dispatch("search_brave", q)["ok"])
        self.get.assert_called_once()

    def test_restore_stable_ids_and_invalidate_changed_evidence(self):
        body = b"<h2>Ria Das</h2><p>Ria Das Director</p>"
        self.read_resource.side_effect = lambda *a, **k: ("ok", body)
        restore_state(self.bridge, self.path, True)
        self.case.offer(URL, "Team")
        self.call("open_page", url=URL)
        ev = self.call("check_evidence")
        fresh = ToolBridge(self.fresh())
        self.assertTrue(restore_state(fresh, self.path, True))
        self.assertEqual(fresh.case.sources, self.case.sources)
        self.assertEqual(fresh.checked, ev["snapshot"])
        self.assertEqual(fresh.new_reads, 1)
        self.assertNotIn(URL, fresh.case.routes)
        self.db.put("page", URL, "ok", body.replace(b"Director", b"Partner"))
        self.path.write_bytes(b"old session")
        changed = ToolBridge(self.fresh())
        self.assertFalse(restore_state(changed, self.path, True))
        self.assertIsNone(changed.checked)
        self.assertEqual(changed.new_reads, 1)
        self.assertEqual(next(self.root.glob("*.archive-*/session.sqlite3")).read_bytes(), b"old session")
        self.read_resource.assert_called_once()

    def test_stalls_consolidation_and_turn_limit(self):
        self.assertIn("No sources", self.bridge.dispatch("read_sources", {"source_ids":[1]})["text"])
        for action in ("check_evidence","finish_investigation"):
            data = self.bridge.dispatch("read_sources", {"source_ids":[1]})
            self.assertEqual(json.loads(data["text"])["recovery"]["action"], action)
        self.assertEqual(self.call("get_investigation_summary")["action"], "finish_investigation")
        self.bridge.turns = 24
        result = run_pi_session(self.path, self.bridge, max_turns=24)
        self.assertEqual(result["reason"], "turn_limit")
        self.assertFalse(result["accepted"])

    def test_incompatible_assessment_never_reuses_transcript(self):
        restore_state(self.bridge, self.path, True)
        path = self.bridge.checkpoint
        old = json.loads(path.read_text())
        self.assertEqual(old["assessment_version"], VERSION)
        old.update(assessment_version="obsolete", accepted={"status":"review"})
        path.write_text(json.dumps(old))
        bridge = ToolBridge(self.fresh())
        self.assertFalse(restore_state(bridge, self.path, True))
        self.assertIsNone(bridge.accepted_result)

    def test_cold_ignores_history_and_domains(self):
        with patch("ai_orchestrator.banker_agent.research.history", side_effect=AssertionError):
            case = Case(C, self.db, {URL:(time.time(), b"x")}, cold_start=True)
        self.assertFalse(case.routes or case.sources or case.queries or case.pages)

    def test_rejected_cached_html_is_not_a_profile(self):
        self.case.pages[URL] = (time.time(), "ok", zlib.compress(
            b"<title>Request Rejected</title>Ria Das Director"))
        self.case.offer(URL, "team")
        self.case.open(URL)
        self.assertEqual(self.case.trace[-1]["result"], "access_blocked")
        self.assertNotIn(URL, self.case.full_pages)
        self.assertNotIn(URL, self.case.pages)

    def test_appointment_requires_exact_employer_headline(self):
        quote = "Elm Capital elevates Ria Das to Head of Investment Banking"
        self.case.sources = [Source("snippet", URL, quote, time.time())]
        args = dict(source_id=1, quote=quote, employer=C["firm"], title="Head of Investment Banking")
        self.assertTrue(self.bridge.dispatch("propose_claim", args)["ok"])
        ev = json.loads(self.bridge.dispatch("check_evidence", {})["text"])
        self.assertEqual((ev["status"], ev["title"]), ("title_lead", args["title"]))
        for invalid in (dict(title="Director"), dict(quote="invented"), dict(source_id=2)):
            self.assertFalse(self.bridge.dispatch("propose_claim", {**args, **invalid})["ok"])

    def test_blocked_live_never_renders(self):
        for i, response in enumerate([("ok", b"<title>Request Rejected</title>"), ("403", b"")]):
            self.read_resource.side_effect = lambda *args, **kwargs: response
            url = f"https://blocked-{i}.example/team"
            self.case.offer(url, "Team")
            self.assertEqual(self.call("open_page",url=url)["result"], "access_blocked")
            self.assertNotIn(url, self.case.full_pages)
        self.render.assert_not_called()

    def test_duplicate_lists_attempts_even_on_recovery(self):
        from .research import key
        q = QUERY["query"]
        self.case.used.add(key(q))
        self.case.queries[q] = (time.time(), [])
        for _ in range(2):
            result = self.bridge.dispatch("search_brave", dict(QUERY, gap=""))
            self.assertTrue(result["isError"])
            self.assertEqual(json.loads(result["text"])["queries_attempted"], [q])
        self.assertEqual(self.db.spent(), 0)

    def test_namesake_guidance_prioritizes_readable_then_paid_then_hold(self):
        self.case.sources = [Source("snippet", f"https://www.linkedin.com/in/ria-{i}/",
                                  "Ria Das - "+employer+" | LinkedIn", time.time())
                             for i, employer in enumerate(["Acme", "Delta"])]
        self.case.offer(URL, "Team")
        ev = self.call("check_evidence")
        self.assertEqual(ev["disagreement_type"], "identity")
        self.assertIn("unread page",ev["next_step"])
        self.case.routes.clear()
        self.assertIn("search_brave",self.call("check_evidence")["next_step"])
        self.db.live=False
        self.assertIn("finish_investigation",self.call("check_evidence")["next_step"])

    def test_official_elevated_headline(self):
        self.case.sources = [Source("page", "https://elmcapital.com/press/news",
                           "Elm Capital has elevated Ria Das as Managing Director and Head of Investment Banking.", time.time())]
        ev = self.call("check_evidence")
        self.assertEqual(ev["title"],"Managing Director and Head of Investment Banking")
        self.assertEqual(ev["status"],"title_lead")

    def test_four_empty_reads_give_finish_guidance(self):
        for i in range(6):
            url=f"{URL}/{i}"
            self.case.pages[url]=(time.time(),"ok",zlib.compress(b"<p>Unrelated</p>"))
            self.case.offer(url,"Team")
        self.db.live=False
        for i in range(4):
            result=self.call("open_page",url=f"{URL}/{i}")
        self.assertIn("Stop browsing",result["next_step"])
        self.assertIn("Stop now",self.call("check_evidence")["next_step"])
        self.assertEqual(self.db.spent(),0)

    def test_namesake_query_candidates_are_scoped_and_untried(self):
        from .next_checks import signature
        self.case.sources=[Source("snippet", f"https://www.linkedin.com/in/ria-{i}/",
                        f"Ria Das - {company} | LinkedIn",time.time())
                            for i,company in enumerate(("North Securities","Delta Group"))]
        first=self.call("check_evidence")["identity_query_candidates"]
        self.assertTrue(any("North Securities" in q for q in first))
        self.assertTrue(all("Ria Das" in q and "Elm Capital" in q for q in first))
        self.bridge.seen_queries.add(signature(first[0]))
        self.assertNotIn(first[0],self.call("check_evidence")["identity_query_candidates"])
        self.assertEqual(self.db.spent(),0)

    def test_complete_role_and_different_region(self):
        from .assessment import different
        title="Managing Director & Co-Head, Southeast Asia, Digital Investment Banking"
        quote=f"Ria Das | {title}"
        self.case.sources=[Source("page",URL,quote,time.time())]
        result=self.call("check_evidence")
        self.assertEqual(result["title"],title)
        self.assertFalse(different(title,title.replace("Southeast Asia","SEA")))
        self.assertTrue(different(title,title.replace("Southeast Asia","Europe")))
        self.assertTrue(different(title,title.replace("Managing Director","Director")))
        self.call("propose_claim",source_id=1,quote=quote,title=title,employer=C["firm"])

    def test_move_requires_explicit_bridge(self):
        quote="Ria Das Managing Director"
        args=dict(source_id=1,quote=quote,title="Managing Director",employer="RBSA Advisors")
        self.case.sources=[Source("page","https://rbsa.in/team",quote,time.time())]
        self.assertFalse(self.bridge.dispatch("propose_claim",args)["ok"])
        self.case.sources=[Source("page","https://rbsa.in/team",quote+". She previously worked with Elm Capital.",time.time())]
        result=self.call("propose_claim",**args)
        self.assertEqual(result["claim"]["relationship"],"potential_move")
        self.assertTrue(result["review_required"])

    def test_profile_header_keeps_leadership_scope(self):
        self.case.sources=[Source("snippet","https://elmcapital.com/meet-our-people/ria-das",
                        "Ria Das | Meet our people | Elm Capital · Partner and Deals Lifecycle Leader",time.time())]
        ev=self.call("check_evidence")
        self.assertEqual(ev["title"],"Partner and Deals Lifecycle Leader")
        self.assertEqual(ev["status"],"title_lead")

    def test_reported_departure_requires_individual_review(self):
        self.case.sources=[Source("page", URL, "Ria Das Director", time.time()),
                           Source("snippet", "https://example.org/roster", "The following have exited Elm Capital: Ria Das.",time.time())]
        result=self.call("check_evidence")
        self.assertEqual(result["disagreement_type"],"timeline")
        self.assertEqual(result["field_assessments"]["employer"]["status"],"disputed")
        self.assertEqual(result["status"],"title_lead")
        self.assertEqual(result["source_ids"],[1,2])
        self.assertEqual(result["title"],"Director")

    def test_neighbor_cannot_extend_scoped_title(self):
        from .appointment import scoped_card
        text = "Ria Das Managing Director Sara Roy Director Investment Banking"
        self.assertIsNone(scoped_card(C,Source("page",URL,text,time.time())))
