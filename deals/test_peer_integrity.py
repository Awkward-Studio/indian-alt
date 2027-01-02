import json
from unittest.mock import Mock

from django.test import SimpleTestCase, override_settings

from ai_orchestrator.services.search_query_planner import SearchQueryPlanner
from deals.services.competitor_web_research import CompetitorWebResearchService
from deals.services.screener import (
    ScreenerCompanyService, _normalize_balance_sheet_row, _normalize_trading_comps,
)


class PeerIntegrityTests(SimpleTestCase):
    def test_peer_links_and_spanning_columns(self):
        html = """
        <h1>Acme Ltd</h1>
        <section id="peers"><table>
        <tr><th>Retail</th><th>Stores</th><th>Area</th><th>CMP</th></tr>
        <tr><td>Acme</td><td>518</td><td>8</td><td>30</td></tr>
        <tr><td><a href="/company/SHOP/">Shop</a> retail chain</td>
        <td colspan="2">Other similar companies</td><td>91</td></tr>
        <tr><td>Median</td><td>4</td></tr></table></section>
        <section id="profit-loss">Standalone Figures</section>
        <section id="cash-flow"><table><tr><th></th><th>Mar 2026</th></tr>
        <tr><td>CFO/EBITDA <span class="tooltip">Definition</span></td><td>87%</td></tr>
        </table></section>"""
        result = ScreenerCompanyService().parse_screener_html(
            html, url="https://www.screener.in/company/ACME/consolidated/")
        self.assertEqual(result["statement_basis"], "Standalone")
        self.assertEqual(result["cash_flow"][0]["cfo_op"], 87)
        self.assertEqual([(x["company"], x["cmp_rs"]) for x in result["peers"]], [("Shop", 91)])

    def test_exchange_pair_is_verified(self):
        svc = ScreenerCompanyService()
        svc.fetch_screener_direct_snapshot = Mock(return_value={
            "is_listed": True, "company_name": "Acme Ltd", "ticker": "ACME",
            "exchange_ids": {"BSE": "123456", "NSE": "ACME"},
        })
        url = "https://www.screener.in/company/ACME/"
        self.assertEqual(svc.fetch_public_company_snapshot("Acme", ticker="123456", screener_url=url)["ticker"], "ACME")
        with self.assertRaises(ValueError):
            svc.fetch_public_company_snapshot("Acme", ticker="111111", screener_url=url)
        with self.assertRaises(ValueError):
            svc.fetch_public_company_snapshot("Another entity", ticker="ACME", screener_url=url)

    def test_no_assumed_zero_debt_or_capital(self):
        self.assertIsNone(_normalize_balance_sheet_row({"reserves": 20})["net_worth"])
        self.assertEqual(_normalize_balance_sheet_row({"reserves": -3, "equity_capital": 5})["net_worth"], 2)
        self.assertIsNone(_normalize_trading_comps({"market_cap": 12}, company_name="Acme")["ev"])
        self.assertEqual(_normalize_trading_comps({"trading_comps": {"ev": 0}}, company_name="Acme")["ev"], 0)

    def test_alias_and_ownership(self):
        svc = CompetitorWebResearchService()
        self.assertTrue(svc._is_target("Avenue Supermarts Ltd", "DMart"))
        url = "https://example.org/companies"
        items = svc._ground_candidates(
            [{"name": "Shops", "company_type": "private", "classification_confidence": .9, "evidence_urls": [url]}],
            evidence_results=[{"url": url, "snippet": "Shops sells clothes. Another is privately held."}])
        self.assertEqual(items[0]["company_type"], "unknown")

    @override_settings(SEARCH_QUERY_PLANNER_ENABLED=True)
    def test_constraints_survive_model_rewrite(self):
        model = Mock()
        model.execute_standard.return_value = {"response": json.dumps({
            "intent": "company", "queries": ["generic"], "time_range": "day"})}
        planner = SearchQueryPlanner(model)
        seed = "site:screener.in Acme filetype:pdf historical litigation"
        plan = planner.plan([seed], str)
        self.assertEqual(plan["queries"], [seed])
        self.assertIsNone(plan["time_range"])
        self.assertEqual(planner.plan(["Acme news past year"], str)["time_range"], "year")

    def test_cin_and_listing_status_conflicts(self):
        from deals.services.venture_intelligence import classify_company
        self.assertEqual(classify_company("Example", "Listed", None), "listed_public")
        self.assertEqual(classify_company("Example", None, None), "unknown")
        self.assertEqual(classify_company("Example (Merged)", "Listed", None), "unknown")
        self.assertEqual(classify_company("Example", "Listed", "U74999KA2012PTC066107"), "unknown")
        self.assertEqual(classify_company("Example", "Unlisted", None), "private")

    def test_private_lookup_requires_company_specific_evidence(self):
        search = Mock()
        search.normalize_url.side_effect = lambda url: url
        search.search_results.return_value = [
            {"url": "https://example.com/a", "title": "Other Private Limited", "snippet": "Shops competes with Other."},
            {"url": "https://example.com/b", "title": "Shops Private Limited"},
        ]
        service = CompetitorWebResearchService(search_service=search)
        items = [{"name": "Shops", "company_type": "unknown"}, {"name": "Acme", "company_type": "unknown"}]
        service._verify_private_entities(items)
        self.assertEqual(items[0]["company_type"], "private")
        self.assertEqual(items[0]["evidence_urls"], ["https://example.com/b"])
        self.assertEqual(items[1]["company_type"], "unknown")


class PeerPassageTests(SimpleTestCase):
    def test_market_evidence_cannot_be_borrowed_from_another_page_or_footer(self):
        service = CompetitorWebResearchService(llm_service=Mock())
        service._search_context = {"purpose": "competitors", "company": "Avenue Supermarts",
                                   "sector": "Grocery supermarkets", "industry": "Consumer"}
        sources = [
            {"url": "https://example.org/bank", "title": "Consumer loans from Coastal Bank"},
            {"url": "https://example.org/peers", "title": "Avenue Supermarts peers",
             "snippet": "Market Stores runs grocery supermarkets." + " ... " * 80 + "Coal Mining Ltd"},
        ]
        candidates = [{"name": name, "evidence_urls": [row["url"] for row in sources]}
                      for name in ["Coal Mining Ltd", "Coastal Bank", "Market Stores"]]
        hits = service._ground_candidates(candidates, evidence_results=sources,
                                          target_company_name="Avenue Supermarts")
        self.assertEqual([item["name"] for item in hits], ["Market Stores"])
        self.assertEqual(hits[0]["evidence_urls"], [sources[1]["url"]])

    def test_broad_peer_page_needs_corroboration_and_cannot_nominate_itself(self):
        service = CompetitorWebResearchService(llm_service=Mock())
        service._search_context = {"purpose": "competitors", "company": "Avenue Supermarts",
                                   "sector": "Grocery supermarkets"}
        source = {"url": "https://publisher.example/peers", "title": "Avenue Supermarts peers",
                  "snippet": "Publisher lists Paint Works and Acme Retail"}
        second = {"url": "https://independent.example/comparison",
                  "title": "Avenue Supermarts competitors include Acme Retail"}
        candidates = [{"name": name, "evidence_urls": [source["url"], second["url"]]}
                      for name in ["Publisher", "Paint Works", "Acme Retail"]]
        hits = service._ground_candidates(candidates, evidence_results=[source, second],
                                          target_company_name="Avenue Supermarts")
        self.assertEqual([item["name"] for item in hits], ["Acme Retail"])

    def test_corroboration_requires_a_second_host(self):
        service = CompetitorWebResearchService(llm_service=Mock())
        service._search_context = {"purpose": "competitors", "company": "Target", "sector": "Grocery"}
        source = {"url": "https://research.example/list", "title": "Target peers include Other Stores"}
        candidate = {"name": "Other Stores", "evidence_urls": [source["url"]]}
        for host, expected in [("www.research.example", 0), ("industry.example", 1)]:
            with self.subTest(host=host):
                hit = dict(source, url=f"https://{host}/comparison")
                service.search_service.search_results = Mock(return_value=[hit])
                peers, queries, _ = service._check_peer_sources("Target", [candidate], [source])
                self.assertEqual(len(queries), 1)
                self.assertEqual(len(peers), expected)
                if peers:
                    self.assertEqual(peers[0]["evidence_urls"], [source["url"], hit["url"]])
