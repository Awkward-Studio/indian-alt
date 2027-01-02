from unittest import TestCase
from unittest.mock import patch
from .directory_evidence import collect, grounded, parse, source_span


class SelectionTests(TestCase):
    def test_source_span(self):
        text = "She holds an MBA from X and is also a Chartered Accountant."
        self.assertEqual(source_span(text, "MBA from X, Chartered Accountant", "education"), text[13:-1])
        self.assertIsNone(source_span("MBA from X but not a Chartered Accountant",
                                     "MBA from X, Chartered Accountant", "education"))
        self.assertIsNone(source_span("Directorate", "Director", "title"))

    def test_citation_binding(self):
        bundle = dict(conflict=False, fields={"title": {"a": "Partner"}, "education": {"b": "MBA"}})
        answer = dict(title="Partner", title_source=2, education="MBA", education_source=0)
        self.assertFalse(grounded(bundle, answer))
        answer.update(title_source=1, education_source=2)
        self.assertEqual(set(grounded(bundle, answer)), {"title","education"})
        bundle["conflict"] = True
        self.assertFalse(grounded(bundle, answer))

    @patch("ai_orchestrator.directory_evidence._read")
    def test_alumni_and_host_boundaries(self, read):
        read.return_value = ("403", b"")
        collect("Jane Doe", "Avendus", ["https://blog.ibsindia.org.evil.test/notable-alumni-jane-doe/"])
        read.assert_called_once_with("https://www.avendus.com/about/leadership/jane-doe")
        collect("Jane Doe", "Unknown", ["https://unknown.com/team/jane-doe"])
        self.assertEqual(read.call_count, 1)

    @patch("ai_orchestrator.directory_evidence._read")
    def test_profile_conflict(self, read):
        read.return_value = ("ok", b'<h1>Jane Doe</h1><div>Director</div><a href="https://www.linkedin.com/in/other/">Profile</a>')
        result = collect("Jane Doe", "Avendus", [], "https://www.linkedin.com/in/jane/")
        self.assertTrue(result["conflict"])
        self.assertFalse(result["fields"]["title"])

    def test_directory_boundary(self):
        body = b'<div><h2>Jane Doe</h2>Partner</div><div><h2>Jo Doe</h2>MBA from Z</div>'
        self.assertEqual(parse(body,"Jane Doe","fundtq.com"),("Partner","",[]))
        self.assertEqual(parse(body,"Jane Roe","fundtq.com"),("","",[]))

    def test_move_hint_is_not_an_identity_match(self):
        from .directory_evidence import change_leads
        rows = [dict(url="https://example.org/people/?ref=x",
                     description="Prior to joining the firm, Jane worked at Avendus.")]
        self.assertEqual(change_leads("Jane Doe", "Avendus", rows)[0]["match"], "first name only")
        self.assertFalse(change_leads("Jane Doe", "DC Advisory", rows))
        self.assertFalse(change_leads("Jo Doe", "Avendus", rows))

    @patch("ai_orchestrator.directory_sync.gemma")
    @patch("ai_orchestrator.directory_evidence._read")
    @patch("ai_orchestrator.banker_research.time.sleep")
    def test_live_path_withholds_stale_title(self, sleep, read, gemma):
        from unittest.mock import Mock
        from .directory_sync import enrich
        planner, extractor, budget = Mock(), Mock(), Mock()
        planner.run_sync.return_value.output.model_dump.return_value = {}
        budget.lookup.side_effect = lambda q: [dict(url="https://example.org/bio",
            description="Jane previously worked at Avendus.")] if "previously" in q else []
        read.return_value = ("ok", b"<h1>Jane Doe</h1><p>Director</p>")
        gemma.return_value.model_dump.return_value = dict(title="Director", title_source=1,
                                                          education="", education_source=0)
        row = dict(name="Jane Doe", type="BANKER", firm="Avendus", profile=None)
        result = enrich(row, (planner, extractor), budget, 5, select=True)
        self.assertEqual(budget.lookup.call_count, 5)
        self.assertEqual(result["status"], "employer_change_review")
        self.assertNotIn("title", result["selected"]["grounded"])

    def test_dont_mistake_current_firm_for_former_employer(self):
        from .directory_evidence import change_leads
        for text in (
            "Jane Doe is an Associate at FundTQ. Previously, Jane was at Another Firm.",
            "Prior to joining FundTQ, Jane Doe worked at Another Firm.",
            "Jane Doe previously worked at Another Firm and now works at FundTQ.",
        ):
            with self.subTest(text=text):
                self.assertEqual(change_leads("Jane Doe", "FundTQ", [
                    dict(url="https://example.org/profile", description=text)]), [])

    def test_former_employer_in_same_sentence_still_flagged(self):
        from .directory_evidence import change_leads
        leads = change_leads("Jane Doe", "DC Advisory", [
            dict(url="https://example.org/team", description=(
                "Prior to joining Another Firm, Jane held banking roles at DC Advisory (India)."))])
        self.assertEqual(leads[0]["match"], "first name only")

    @patch("ai_orchestrator.directory_sync.research")
    @patch("ai_orchestrator.directory_sync.collect")
    @patch("ai_orchestrator.directory_sync.gemma")
    def test_direct_evidence_can_recover_missing_search_results(self, gemma, collect, research):
        from .directory_sync import enrich
        research.return_value = {"sources": [], "claims": [], "name": "Jane Doe", "recorded_firm": "FundTQ"}
        collect.return_value = dict(fields={"title": {"https://fundtq.com/our-leadership/": "Partner"},
                                           "education": {}}, conflict=False)
        gemma.return_value.model_dump.return_value = dict(title="Partner",title_source=1,
                                                         education="",education_source=0)
        data = enrich({"name":"Jane Doe","firm":"FundTQ","profile":None}, (None,None), None, select=True)
        self.assertEqual(data["search_status"], "no_matching_source")
        self.assertEqual(data["status"], "source_evidence_review")
        self.assertFalse(data["identity_verified"])
