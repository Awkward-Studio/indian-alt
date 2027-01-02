"""Adversarial checks for named employer hints and dated employment evidence."""
from unittest import TestCase

from .directory_strategy import prefer_saved, strategies, variants
from .directory_timeline import build


C = {"name": "Ada Roy", "firm": "Centrum Capital Limited"}
PROFILE = "https://www.linkedin.com/in/ada-roy/"
HIT = {"url": PROFILE, "title": "Ada Roy - Centrum India | LinkedIn", "description": ""}


class StrategyEdgeTests(TestCase):
    def test_related_division_needs_the_same_owner(self):
        self.assertEqual(variants(C, [HIT])[1], "centrum india")
        for hit in [
            dict(HIT, url="https://news.example/bio", title="Ada Roy Kumar - Centrum India"),
            dict(HIT, title="Ada Roy - Analyst", description="People also viewed: Ben Jones, Centrum India"),
            dict(HIT, url="https://www.linkedin.com/in/ada-roy-2/"),
        ]:
            with self.subTest(hit=hit):
                self.assertFalse(variants(dict(C, profile=PROFILE), [hit])[1])

    def test_no_cross_result_employer_phrase(self):
        hits = [dict(HIT, title="Ada Roy - Consultant", description="Centrum"),
                dict(HIT, title="Ada Roy - Analyst", description="India")]
        self.assertFalse(variants(C, hits)[1])

    def test_early_choices_cannot_repeat_queries_or_bypass_length_limit(self):
        options = {"profile": "x"}
        for query in ['"Ada Roy" "Centrum Capital" "Willow" current role team', "x"*301]:
            prior = [{"query": query}] if len(query) < 300 else []
            follow = {"action": "appointment", "query": query, "basis": {"unique_move": True}}
            with self.subTest(query=query):
                menu = strategies(C, [HIT], prior, {}, None, dict(missing=["employer"], verifiedProfile=False),
                                  follow, options)
                self.assertNotIn(query, menu.values())
        prior = [{"query": '"Ada Roy" Investec investment banking'}]
        menu = strategies(dict(C, firm="Investec India"), [], prior, {}, None,
                          dict(missing=["employer"], verifiedProfile=False), None, options)
        self.assertNotIn('"Ada Roy" investec investment banking', menu.values())

    def test_fresh_excerpt_on_same_url_remains_useful(self):
        cache = {"duplicate": [HIT], "empty": [], "different": [dict(HIT, description="New role")]}
        menu = {k: k for k in [*cache, "unseen"]}
        self.assertEqual(prefer_saved(menu, [HIT], cache.get), ({"different": "different"}, True))
        del menu["different"]
        self.assertEqual(prefer_saved(menu, [HIT], cache.get), ({"unseen": "unseen"}, False))


class DatedEvidenceEdges(TestCase):
    def timeline(self, *dates, selected=None):
        hits = [dict(title="Announcement", url=f"https://publisher{i}.org/news",
                     description="Ada Roy was promoted from VP to Director at Centrum Capital, effective " + d)
                for i, d in enumerate(dates)]
        report = dict(contact=C, selected=selected or {})
        return build(report, hits, dict(status="conflicting titles", findings=[]))

    def test_day_order_normalization(self):
        recommendation = self.timeline("3 Mar 2025", "March 3, 2025")["dated_recommendation"]
        self.assertEqual(recommendation["effective"], "2025-03-03")
        self.assertTrue(recommendation["review_only"])
        self.assertEqual(recommendation["role"], "Director")

    def test_disputed_days_or_precision_require_manual_review(self):
        for date in ("March 4, 2025", "March 2025", "31 February 2025"):
            with self.subTest(date=date):
                self.assertIsNone(self.timeline("March 3, 2025", date)["dated_recommendation"])

    def test_future_dates_or_ambiguous_identity_block_recommendation(self):
        for selected in ({"linkedin": {"ambiguous": True}}, {"conflict": True},
                         {"profile_change_review": {"url": PROFILE}}):
            self.assertIsNone(self.timeline("March 2025", "March 2025", selected=selected)["dated_recommendation"])
        self.assertIsNone(self.timeline("March 2025", "March 2025", "June 2099")["dated_recommendation"])

    def test_unrelated_widgets_cannot_supply_dated_evidence(self):
        hit = dict(HIT, description="Other similar profiles: Ada Roy was promoted from VP to Director "
                   "at Centrum Capital starting May 2024.")
        timeline = build(dict(contact=C, selected={}), [hit], dict(status="unresolved", findings=[]))
        self.assertFalse(timeline["events"])


class SearchEconomyTests(TestCase):
    def test_named_related_business_only_guides_discovery(self):
        c = dict(C, firm="Kotak Mahindra Bank")
        hit = dict(url="https://example.org/contact", title="Contact Ada Roy",
                   description="Ada Roy is an Executive Director at Kotak Investment Banking.")
        self.assertEqual(variants(c, [hit])[1], "kotak investment banking")
        self.assertFalse(variants(c,[dict(hit,description="Mia Shah is a Director at Kotak Investment Banking.")])[1])
        self.assertEqual(c["firm"], "Kotak Mahindra Bank")

    def test_negative_receipt_and_newest_origin(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .directory_economy import cached_search
        from .directory_brave import Memory
        with TemporaryDirectory() as tmp, patch("time.time", return_value=900000):
            root = Path(tmp)
            for folder, hits, age in [("banker-pilot-20-v1", [HIT], 4500), ("brave-ten-v12", [], 600)]:
                store = Memory(root/folder)
                store.person = "person"
                store.once("search", "key", lambda: dict(hits=hits,original_time=900000-age))
                store.db.close()
            self.assertEqual(cached_search(root,"person","key")["hits"], [])
            self.assertIsNone(cached_search(root,"another","key"))
            with patch("time.time",return_value=900000+8*86400):
                self.assertIsNone(cached_search(root,"person","key"))

    def test_generic_suffix_is_not_a_new_strategy(self):
        from .directory_strategy import distinct
        base = '"Ada Roy" "Centrum Capital"'
        menu = distinct({"team":base+" leadership team", "filing":"filetype:pdf "+base}, [{"query":base}])
        self.assertEqual(set(menu), {"filing"})
