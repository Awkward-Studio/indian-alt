"""Regression tests covering AGP-01..AGP-15 upgrades offline."""

import time
import unittest

from .assessment import assess
from .employer_registry import build_registry, export_feedback_fixtures, lookup_employer
from .evidence import (
    Source,
    extract_event_year,
    extract_published_date,
    extract_role_event_date,
    extract_text_date,
    extract_url_date,
)
from .frozen_replay import DEFAULT_SNAPSHOT, check_expectation, evaluate
from .model_routing import compare_model_runs, select_model
from .pi_session import _source_summary
from .pi_workflow import window


NOW = time.time()


class AssessmentRegressionTests(unittest.TestCase):
    def test_employer_quote_vs_external_directory_warns(self):
        contact = {"id": "a1", "name": "Aanchal Malhotra", "firm": "FundTQ"}
        sources = [
            Source(
                "page",
                "https://fundtq.com/fundtq-advises-alofrut-for-strategic-investment/",
                "Commenting on this move, Aanchal Malhotra, Growth Partner at FundTQ said the deal positions the firm.",
                NOW,
            ),
            Source(
                "page",
                "https://www.easyleadz.com/people/aanchal-malhotra-7803529",
                "Aanchal Malhotra Email & Phone Number | Founder & Ceo at Fundtq | EasyLeadz Founder & Ceo @ Fundtq",
                NOW,
            ),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertEqual(ev["status"], "review")
        self.assertEqual(ev["title"], "Growth Partner")
        self.assertEqual(ev["disagreement_type"], "external")
        self.assertEqual(ev["field_assessments"]["designation"]["status"], "supported_with_disagreement")
        self.assertTrue(ev["title_discrepancies"])

    def test_same_employer_domain_disagreement_is_internal_conflict(self):
        contact = {"id": "a2", "name": "Abhay Anand", "firm": "Grant Thornton"}
        sources = [
            Source(
                "page",
                "https://www.grantthornton.in/press-room/deal-note/",
                "Abhay Anand, Partner and Medical Devices Industry Leader at Grant Thornton Bharat.",
                NOW,
            ),
            Source(
                "page",
                "https://www.grantthornton.in/insights/case-study/capital/",
                "Abhay Anand Partner, Deals Lifecycle",
                NOW,
            ),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertEqual(ev["status"], "conflict")
        self.assertEqual(ev["disagreement_type"], "internal")
        self.assertEqual(ev["title"], "")

    def test_published_at_ignores_copyright_and_capture_time(self):
        contact = {"id": "a3", "name": "Ria Das", "firm": "Elm Capital"}
        sources = [
            Source("page", "https://elmcapital.com/team", "Ria Das Director Copyright 2026 Elm Capital", NOW),
            Source("page", "https://elmcapital.com/news", "Published on 2025-11-10. Ria Das spoke on M&A.", NOW),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertIsNone(ev["evidence_register"][0]["published_at"])
        self.assertEqual(ev["evidence_register"][1]["published_at"], "2025-11-10")
        self.assertIsNone(ev["newest_year_mentioned"])

    def test_founder_and_md_are_compatible(self):
        contact = {"id": "a4", "name": "Pankaj Karna", "firm": "Maple Capital Advisors"}
        sources = [
            Source("snippet", "https://contactout.com/Pankaj-Karna-1", "Pankaj Karna serves as Managing Director at Maple Capital Advisors.", NOW),
            Source("snippet", "https://www.easyleadz.com/people/pankaj-karna", "Pankaj Karna - Managing Director - Maple Capital Advisors", NOW),
            Source("snippet", "https://www.insightssuccess.in/pankaj-karna", "Pankaj Karna is Founder at Maple Capital Advisors.", NOW),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertEqual(ev["status"], "corroborated")
        self.assertEqual(ev["title"], "Managing Director")
        self.assertEqual(ev["title_discrepancies"], [])

    def test_uniform_claim_fields_separate_sources_and_fuzzy_dedupe(self):
        contact = {"id": "a5", "name": "Ria Das", "firm": "Elm Capital"}
        sources = [
            Source("page", "https://elmcapital.com/team", "Ria Das Vice President, Investment Banking", NOW),
            Source(
                "snippet",
                "https://www.zoominfo.com/p/Ria-Das/1",
                "Ria Das works as Vice President Investment Banking at Elm Capital advisory Mumbai transactions private equity deals.",
                NOW,
            ),
            Source(
                "snippet",
                "https://rocketreach.co/ria-das-email_2",
                "Email & Phone Number free contact Ria Das works as Vice President Investment Banking at Elm Capital advisory Mumbai transactions private equity deals. Signup free no credit card required.",
                NOW,
            ),
            Source(
                "snippet",
                "https://in.linkedin.com/in/ria-das-elm",
                "Ria Das - Vice President - Elm Capital | LinkedIn",
                NOW,
            ),
            Source(
                "snippet",
                "https://in.linkedin.com/in/ria-das-other-999",
                "Ria Das - Dentist at Smile Clinic Mumbai | LinkedIn",
                NOW,
            ),
        ]
        ev = assess(contact, sources, [], [], 2026)
        # ZoomInfo (2) and RocketReach (3) share identical core text after boilerplate stripping.
        self.assertEqual(ev["evidence_register"][1]["evidence_group_id"], ev["evidence_register"][2]["evidence_group_id"])
        # Wrong-person LinkedIn profile (5) is explicitly marked rejected.
        self.assertIn(5, ev["rejected_sources"])
        self.assertEqual(ev["evidence_register"][4]["subject_identity"], "rejected")
        # Employer and designation keep distinct source_ids arrays.
        emp_ids = ev["field_assessments"]["employer"]["source_ids"]
        des_ids = ev["field_assessments"]["designation"]["source_ids"]
        self.assertIn(4, emp_ids)
        self.assertNotIn(4, des_ids)
        self.assertIn(1, des_ids)
        # Every employment claim carries division, start, end, date_precision.
        self.assertTrue(ev["employment_claims"])
        for claim in ev["employment_claims"]:
            for key in ("division", "start", "end", "date_precision", "person", "relationship", "identity"):
                self.assertIn(key, claim)
        self.assertEqual(ev["employment_claims"][0]["division"], "Investment Banking")

    def test_extract_published_date_and_fetch_date_isolation(self):
        html_meta = b'<meta property="article:published_time" content="2023-08-14T10:00:00Z"><meta property="article:modified_time" content="2026-12-30T01:00:00Z">'
        self.assertEqual(extract_published_date(html_meta), "2023-08-14")
        html_ld = b'<script type="application/ld+json">{"datePublished": "2022-05-03"}</script>'
        self.assertEqual(extract_published_date(html_ld), "2022-05-03")
        html_time = b'<article><time datetime="2024-11-20">Nov 20, 2024</time></article>'
        self.assertEqual(extract_published_date(html_time), "2024-11-20")
        html_footer = b'<footer>Copyright 2026 Elm Capital</footer>'
        self.assertIsNone(extract_published_date(html_footer))

        src = Source("page", "https://example.com/news", "Ria Das Vice President at Elm Capital", NOW)
        summary = _source_summary(1, src, "Elm Capital", full_pages={"https://example.com/news": {"published_at": "2023-08-14"}})
        self.assertEqual(summary["published_at"], "2023-08-14")
        self.assertIn("fetched_at", summary)
        self.assertIn("fetch_age_days", summary)
        self.assertNotIn("observed_at", summary)

    def test_dated_secondary_conflict_resolves_and_records_past_work(self):
        contact = {"id": "a6", "name": "Ria Das", "firm": "Elm Capital"}
        old_fetch = NOW - 86400 * 30
        new_fetch = NOW
        sources = [
            Source("page", "https://alpha-news.example/ria-2026", "Ria Das is Vice President at Elm Capital.", old_fetch),
            Source("page", "https://beta-news.example/ria-2022", "Ria Das is Associate at Elm Capital.", new_fetch),
        ]
        # Without published_dates, different fetch dates must NOT resolve the conflict.
        undated = assess(contact, sources, [], [], 2026)
        self.assertEqual(undated["status"], "conflict")
        self.assertEqual(undated["disagreement_type"], "external")
        self.assertIn("published_at", undated["how_decided"])
        # With real publication dates, newer 2026 article wins even though fetched earlier.
        dated = assess(
            contact,
            sources,
            [],
            [],
            2026,
            published_dates={
                "https://alpha-news.example/ria-2026": "2026-02-10",
                "https://beta-news.example/ria-2022": "2022-05-01",
            },
        )
        self.assertEqual(dated["status"], "title_lead")
        self.assertEqual(dated["title"], "Vice President")
        self.assertEqual(dated["disagreement_type"], "superseded")
        self.assertEqual(len(dated["past_work"]), 1)
        self.assertIn("Associate", dated["past_work"][0]["employer"])
        self.assertEqual(dated["past_work"][0]["observed_on"], "2022-05-01")
        self.assertEqual(dated["past_work"][0]["end"], "")
        self.assertEqual(dated["source_roles"]["2"]["role"], "superseded_previous_work")
        self.assertEqual(dated["source_roles"]["2"]["published_at"], "2022-05-01")

    def test_window_prefers_full_bio_over_grid_header(self):
        grid = ("Executive One Director Know More Envelope Linkedin " * 20)
        card = "Bhavin Vakil Director (Investment Banking) Know More Envelope Linkedin "
        other_bios = ("Other Leader Managing Director specializes in valuation. " * 120)
        bio = (
            "Bhavin Vakil Director (Investment Banking) Mr. Bhavin Vakil has 15 years of experience. "
            "Prior to joining RBSA, Bhavin worked with ICICI Securities, Karvy and New Age Financial Advisory."
        )
        page = grid + card + other_bios + bio
        win = window(page, "Bhavin Vakil", 1200)
        self.assertIn("Prior to joining RBSA", win["text"])
        self.assertIn("New Age Financial Advisory", win["text"])

    def test_refresh_pages_bypasses_cache_and_extracts_published_date(self):
        import tempfile, zlib
        from pathlib import Path
        from unittest.mock import patch
        from .research import Case, Ledger

        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp), live=True, cap=0, per_person=0)
            try:
                self.assertEqual(db.remaining_paid("c1"), 0)
                case = Case({"id": "c1", "name": "Ria Das", "firm": "Elm Capital"}, db, {}, limit=1)
                url = "https://elmcapital.com/news"
                case.pages[url] = (time.time(), "ok", zlib.compress(b"<html><body>Old cached text</body></html>"))
                case.offer(url, "News")
                case.refresh_pages = True
                fresh_html = (
                    b'<html><head><meta property="article:published_time" content="2025-07-15T08:00:00Z"></head>'
                    b'<body>Ria Das is Director at Elm Capital.</body></html>'
                )
                with patch("ai_orchestrator.banker_agent.research.read_resource", return_value=("ok", fresh_html)) as mock_fetch:
                    case.open(url)
                self.assertEqual(mock_fetch.call_count, 1)
                self.assertEqual(case.published_dates[url], "2025-07-15")
                self.assertEqual(case.full_pages[url]["published_at"], "2025-07-15")
                self.assertFalse(case.trace[-1]["cached"])
            finally:
                db.db.close()

    def test_four_safe_text_and_url_date_extractors(self):
        # 1. Appointment / promotion / joining phrases
        ev1 = extract_role_event_date("Ria Das was promoted to Senior Vice President in May 2024.", "Ria Das", max_year=2026)
        self.assertEqual(ev1["date"], "2024-05")
        self.assertEqual(ev1["date_source"], "role_event")
        ev2 = extract_role_event_date("Ria Das joined Elm Capital in March 2023 as Director.", "Ria Das", max_year=2026)
        self.assertEqual(ev2["date"], "2023-03")
        ev3 = extract_role_event_date("Elm Capital named Ria Das Director in 2025.", "Ria Das", max_year=2026)
        self.assertEqual(ev3["date"], "2025")

        # 2. Article datelines and update/dated labels
        self.assertEqual(extract_text_date("Mumbai, May 14, 2025: Elm Capital announced...", max_year=2026), "2025-05-14")
        self.assertEqual(extract_text_date("New Delhi, 12 Jan 2024 - Leadership update", max_year=2026), "2024-01-12")
        self.assertEqual(extract_text_date("Updated: March 2025", max_year=2026), "2025-03")
        self.assertEqual(extract_text_date("Dated: 10 Feb 2026", max_year=2026), "2026-02-10")
        self.assertIsNone(extract_text_date("Copyright 2026 Elm Capital", max_year=2026))

        # 3. URL date paths (day and month precision, never query strings)
        self.assertEqual(extract_url_date("https://news.example.com/2024/05/12/deal-note", max_year=2026), "2024-05-12")
        self.assertEqual(extract_url_date("https://news.example.com/blog/2023/11/appointment", max_year=2026), "2023-11")
        self.assertIsNone(extract_url_date("https://news.example.com/team?year=2026", max_year=2026))

        # 4. Event years directly tied to the banker's credit
        ey = extract_event_year(
            "Business Excellence Summit 2026 | XIMB Srinivas Baratam, Managing Director, Stakeboat Capital",
            "Srinivas Baratam",
            max_year=2026,
        )
        self.assertEqual(ey["date"], "2026")
        self.assertEqual(ey["date_source"], "event_year")

        # End-to-end: url_date resolves an otherwise undated secondary conflict and moves older role to past_work.
        contact = {"id": "a7", "name": "Ria Das", "firm": "Elm Capital"}
        sources = [
            Source("page", "https://news-one.example/2025/09/10/ria-promo", "Ria Das is Vice President at Elm Capital.", NOW - 86400 * 10),
            Source("page", "https://news-two.example/2021/04/ria-profile", "Ria Das is Associate at Elm Capital.", NOW),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertEqual(ev["evidence_register"][0]["published_at_source"], "url_date")
        self.assertEqual(ev["title"], "Vice President")
        self.assertEqual(ev["disagreement_type"], "superseded")
        self.assertEqual(len(ev["past_work"]), 1)
        self.assertEqual(ev["past_work"][0]["date_source"], "url_date")

    def test_linkedin_sidebar_noise_rejected_while_real_profile_kept(self):
        contact = {"id": "a8", "name": "Ashish Pandey", "firm": "Ambit Capital"}
        sources = [
            Source(
                "snippet",
                "https://www.linkedin.com/in/debayangd/",
                "Debayan Ghosh Dastidar - Ambit Private Limited | LinkedIn Ashish Pandey Investment Professional | Ambit Capital | Ex-J.P. Morgan",
                NOW,
            ),
            Source(
                "snippet",
                "https://www.linkedin.com/in/ashish-pandey-65652571/",
                "Ashish Pandey - Mental Health Care Professional | LinkedIn Others named Ashish Pandey in India: Ashish Pandey Investment Banking Associate at Rothschild & Co | Ex - Ambit, J.P. Morgan",
                NOW,
            ),
            Source(
                "snippet",
                "https://www.linkedin.com/in/pandeyashish/",
                "Ashish Pandey - Senior Consultant - Capgemini | LinkedIn Investment Banking Associate at Rothschild & Co | Ex - Ambit, J.P. Morgan",
                NOW,
            ),
            Source(
                "snippet",
                "https://in.linkedin.com/in/ashishpandey17",
                "Ashish Pandey - Investment Banking Associate at Rothschild & Co | LinkedIn",
                NOW,
            ),
        ]
        ev = assess(contact, sources, [], [], 2026)
        self.assertNotEqual(ev["disagreement_type"], "identity")
        self.assertEqual(sorted(ev["rejected_sources"]), [1, 2, 3])
        self.assertNotEqual(ev["evidence_register"][3]["subject_identity"], "rejected")

    def test_confirmed_moves_use_db_firm_as_previous_work(self):
        # Ashish Pandey: RocketReach bridges DB firm Ambit Capital -> Rothschild & Co
        ashish = {"id": "m1", "name": "Ashish Pandey", "firm": "Ambit Capital"}
        ashish_sources = [
            Source(
                "snippet",
                "https://rocketreach.co/ashish-pandey-email_438648842",
                "Ashish Pandey Email & Phone Number | Rothschild & Co Investment Banking Associate Contact Information Ashish Pandey brings experience from previous roles at Ambit Private Limited and JPMorgan Chase & Co..",
                NOW,
            ),
        ]
        ev_a = assess(ashish, ashish_sources, [], [], 2026)
        self.assertEqual(ev_a["status"], "review")
        self.assertEqual(ev_a["disagreement_type"], "employer_move")
        self.assertEqual(ev_a["employer"], "Rothschild & Co")
        self.assertEqual(ev_a["title"], "Investment Banking Associate")
        self.assertEqual(ev_a["field_assessments"]["employer"]["status"], "potential_move")
        self.assertEqual(ev_a["past_work"][0]["employer"], "Ambit Capital")

        # Premal Thar: VCCircle bridges DB firm Kotak Mahindra Bank -> 360 ONE Capital
        premal = {"id": "m2", "name": "Premal Thar", "firm": "Kotak Mahindra Bank"}
        premal_sources = [
            Source(
                "page",
                "https://www.vccircle.com/tag/premal-thar",
                "Latest Premal Thar News - vccircle 360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking as managing director and co-head.",
                NOW,
            ),
        ]
        ev_p = assess(premal, premal_sources, [], [], 2026, published_dates={"https://www.vccircle.com/tag/premal-thar": "2026-08-27"})
        self.assertEqual(ev_p["status"], "review")
        self.assertEqual(ev_p["disagreement_type"], "employer_move")
        self.assertEqual(ev_p["employer"], "360 ONE Capital")
        self.assertEqual(ev_p["title"], "Managing Director and Co-Head")
        self.assertEqual(ev_p["past_work"][0]["employer"], "Kotak Mahindra Bank")
        self.assertEqual(ev_p["past_work"][0]["observed_on"], "2026-08-27")
        self.assertEqual(ev_p["past_work"][0]["end"], "")

        # Duplicate VCCircle snippet + full page with headline prefix must collapse to one destination (360 ONE Capital)
        premal_dup_sources = [
            Source(
                "snippet",
                "https://www.vccircle.com/tag/premal-thar",
                "Premal Thar Fund - vccircle 360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking as managing director and co-head.",
                NOW,
            ),
            Source(
                "page",
                "https://www.vccircle.com/tag/premal-thar/all",
                "Banking veteran as MD, co-head 360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking as managing director and co-head.",
                NOW,
            ),
        ]
        ev_pd = assess(premal, premal_dup_sources, [], [], 2026)
        self.assertEqual(ev_pd["status"], "review")
        self.assertEqual(ev_pd["disagreement_type"], "employer_move")
        self.assertEqual(ev_pd["employer"], "360 ONE Capital")
        self.assertEqual(ev_pd["title"], "Managing Director and Co-Head")

    def test_same_source_truncated_role_does_not_self_conflict(self):
        # Sanjay Doshi: KPMG page gives "Partner and Head, Transaction Services"; shorter fallback on same source must not conflict.
        sanjay = {"id": "s1", "name": "Sanjay Doshi", "firm": "KPMG"}
        sanjay_sources = [
            Source(
                "page",
                "https://kpmg.com/in/en/insights/2026/09/pulse-of-fintech-h1-2026.html",
                "Sanjay Doshi Partner and Head, Transaction Services KPMG in India mail",
                NOW,
            ),
        ]
        ev = assess(sanjay, sanjay_sources, [], [], 2026, published_dates={sanjay_sources[0].url: "2026-09-07"})
        self.assertEqual(ev["status"], "review")
        self.assertNotEqual(ev["disagreement_type"], "internal")
        self.assertEqual(ev["title"], "Partner and Head, Transaction Services")

    def test_official_page_title_before_name(self):
        siddhartha = {"id": "sn1", "name": "Siddhartha Nigam", "firm": "Grant Thornton"}
        sources = [
            Source(
                "page",
                "https://www.grantthornton.in/en/meet-our-people/siddhartha-nigam/",
                "New Delhi Partner and Private Capital Ecosystem Leader Siddhartha Nigam Add to address book",
                NOW,
            ),
        ]
        ev = assess(siddhartha, sources, [], [], 2026)
        self.assertEqual(ev["status"], "review")
        self.assertEqual(ev["employer"], "Grant Thornton")
        self.assertEqual(ev["title"], "Partner and Private Capital Ecosystem Leader")

    def test_unseen_batch_pitfalls_gaurav_rajat_pradeep_prashant(self):
        # Gaurav Deepak: employer newsroom snippet with Co-founder and CEO
        gaurav = {"id": "gd1", "name": "Gaurav Deepak", "firm": "Avendus"}
        ev_g = assess(
            gaurav,
            [Source("snippet", "https://www.avendus.com/about/newsroom/mizuho", "Gaurav Deepak, Co-founder and CEO, Avendus Group said, Indian entrepreneurs...", NOW)],
            [], [], 2026,
        )
        self.assertEqual(ev_g["status"], "review")
        self.assertIn("CEO", ev_g["title"])

        # Rajat Ranjan: press quote naming Kotak Mahindra Capital Company
        rajat = {"id": "rr1", "name": "Rajat Ranjan", "firm": "Kotak Mahindra Bank"}
        ev_r = assess(
            rajat,
            [Source("page", "https://wiretel.in/udaan", "said Rajat Ranjan, managing director, Kotak Mahindra Capital Company (KMCC).", NOW)],
            [], [], 2026,
        )
        self.assertEqual(ev_r["status"], "title_lead")
        self.assertEqual(ev_r["title"], "Managing Director")

        # Pradeep Tewani: LinkedIn "I've worked with Investec" bridge to Nomura
        pradeep = {"id": "pt1", "name": "Pradeep Tewani", "firm": "Investec India"}
        ev_p = assess(
            pradeep,
            [Source("snippet", "https://www.linkedin.com/in/pbtewani/", "Pradeep Tewani - Nomura | LinkedIn I've worked with Investec, Edelweiss · Experience: Nomura", NOW)],
            [], [], 2026,
        )
        self.assertEqual(ev_p["status"], "review")
        self.assertEqual(ev_p["disagreement_type"], "employer_move")
        self.assertEqual(ev_p["employer"], "Nomura")

        # Prashant Jain: official DC Advisory PDF beats unrelated LinkedIn namesakes
        prashant = {"id": "pj1", "name": "Prashant Jain", "firm": "DC Advisory"}
        ev_j = assess(
            prashant,
            [
                Source("snippet", "https://www.dcadvisory.com/media/fumpbl1q/prashantjain.pdf", "Prashant Jain Director SECTORS Healthcare LOCATION Prashant Jain biography Prashant is part of our DC Advisory India team.", NOW),
                Source("snippet", "https://www.linkedin.com/in/prashantvjain/", "Prashant Jain - Ground Capital | LinkedIn Prashant can introduce you to 10+ people at DC Advisory", NOW),
                Source("snippet", "https://in.linkedin.com/in/prashant-jain-3a8601170", "Prashant jain - Gold investor | LinkedIn As a Gold Investment Specialist", NOW),
            ],
            [], [], 2026,
        )
        self.assertEqual(ev_j["status"], "review")
        self.assertEqual(ev_j["employer"], "DC Advisory")
        self.assertEqual(ev_j["title"], "Director")

        # Sachin Sharma: RocketReach "Prithvi Partners Growth Partner" must keep full firm and role
        sachin = {"id": "ss1", "name": "Sachin Sharma", "firm": "FundTQ"}
        ev_s = assess(
            sachin,
            [Source("snippet", "https://rocketreach.co/sachin-sharma-email_457169186", "Sachin Sharma Email & Phone Number | Prithvi Partners Growth Partner Contact Information Sachin Sharma brings experience from previous roles at FundTQ and Godrej Properties Limited.", NOW)],
            [], [], 2026,
        )
        self.assertEqual(ev_s["status"], "review")
        self.assertEqual(ev_s["disagreement_type"], "employer_move")
        self.assertEqual(ev_s["employer"], "Prithvi Partners")
        self.assertEqual(ev_s["title"], "Growth Partner")

    def test_atul_javeri_founder_ceo_and_fairnorth_domain_alias(self):
        from .evidence import owns

        self.assertTrue(owns("https://fairnorthadvisory.com/leadership-team/", "FairNorth Advisory"))
        atul = {"id": "aj1", "name": "Atul Javeri", "firm": "Eaglewings"}
        ev = assess(
            atul,
            [Source("page", "https://inforcapital.com/companies/eaglewings-ventures/", "Atul Javeri is the Founder & CEO, with Poojit Jain also identified as a Co-founder.", NOW)],
            [], [], 2026,
        )
        self.assertEqual(ev["status"], "title_lead")
        self.assertEqual(ev["title"], "Founder & CEO")


class EmployerRegistryAndRoutingTests(unittest.TestCase):
    def test_registry_separates_confirmed_and_observed(self):
        reports = [
            {
                "schema_version": 2,
                "contact": {"id": "c1", "name": "Maulik Sanghavi", "firm": "BDO India"},
                "employer": "BDO India",
                "identity_assessment": {"status": "confirmed"},
                "sources": [1],
                "evidence": [{"url": "https://www.bdo.in/en-gb/team/maulik"}],
                "trace": [{"action": "search", "query": 'site:bdo.in "Maulik Sanghavi"', "result": "3 results"}],
            },
            {
                "schema_version": 2,
                "contact": {"id": "c2", "name": "Unknown Person", "firm": "Fake Firm"},
                "employer": "Fake Firm",
                "identity_assessment": {"status": "unknown"},
                "sources": [1],
                "evidence": [{"url": "https://fakefirm.com/team"}],
                "trace": [],
            },
        ]
        proposals = [
            {
                "contact_id": "c1",
                "name": "Maulik Sanghavi",
                "firm": "BDO India",
                "field": "designation",
                "proposed": "Partner",
                "saved": "Partner",
                "source": "https://www.bdo.in/en-gb/team/maulik",
                "reviewed_at": "2026-12-30T10:00:00Z",
                "note": "Verified on team page.",
                "agent_meta": {"reviewer_feedback": {"decision": "accept", "field": "designation", "reason": ""}},
            },
        ]
        reg = build_registry(reports=reports, reviewed_proposals=proposals)
        bdo = lookup_employer(reg, "BDO India")
        self.assertIsNotNone(bdo)
        self.assertEqual(bdo["confirmed_count"], 1)
        self.assertEqual(bdo["observed_count"], 1)
        self.assertIn("bdo.in", bdo["domains"])
        self.assertIn("https://www.bdo.in/en-gb/team/maulik", bdo["team_pages"])
        self.assertIsNone(lookup_employer(reg, "Fake Firm"))
        fixtures = export_feedback_fixtures(proposals)
        self.assertEqual(len(fixtures), 1)
        self.assertEqual(fixtures[0]["reviewer_decision"], "accept")

    def test_model_routing_defaults_to_baseline_and_escalates_opt_in(self):
        base = select_model("query_creation")
        self.assertEqual(base["model"], "qwen/qwen3.5-9b")
        self.assertFalse(base["escalated"])
        off = select_model("identity_resolution", escalation_enabled=False)
        self.assertFalse(off["escalated"])
        on = select_model(
            "identity_resolution",
            escalation_enabled=True,
            available_models=("qwen/qwen3.5-9b", "qwen/qwen3.8-27b"),
        )
        self.assertTrue(on["escalated"])
        self.assertEqual(on["model"], "qwen/qwen3.8-27b")
        missing = select_model(
            "identity_resolution",
            escalation_enabled=True,
            available_models=("qwen/qwen3.5-9b",),
        )
        self.assertFalse(missing["escalated"])
        self.assertEqual(select_model("citation_validation")["model"], "deterministic")

    def test_check_expectation_and_compare_models(self):
        ok, _ = check_expectation(
            {"status": "review", "title": "VP", "employer": "ITI", "disagreement_type": "external", "title_discrepancies": [{"title": "SVP"}]},
            {"rule": "warn", "title": "VP"},
        )
        self.assertTrue(ok)
        comp = compare_model_runs({
            "by_run": {
                "r1": {"model": "m1", "investigations": 2, "accepted": 2, "fallbacks": 0, "expectation_passed": 2, "expectation_failed": 0, "expectation_errors": 0, "tool_calls": [4, 6], "contact_ids": ["a", "b"]},
                "r2": {"model": "m2", "investigations": 2, "accepted": 1, "fallbacks": 1, "expectation_passed": 1, "expectation_failed": 1, "expectation_errors": 0, "tool_calls": [8, 12], "contact_ids": ["b", "c"]},
            }
        })
        self.assertEqual(comp["overlapping_contact_ids"], ["b"])
        self.assertEqual(comp["models"]["m1"]["accepted_rate"], 1.0)
        self.assertEqual(comp["models"]["m2"]["accepted_rate"], 0.5)

    def test_frozen_snapshot_evaluates_cleanly(self):
        if not DEFAULT_SNAPSHOT.is_dir():
            self.skipTest("Frozen snapshot not present")
        report = evaluate(DEFAULT_SNAPSHOT)
        self.assertEqual(report["expectation_errors"], 0)
        self.assertEqual(report["expectation_failed"], 0)
        self.assertEqual(report["unsupported_dates_count"], 0)
        self.assertEqual(report["namesake_edu_leaks"], 0)
        self.assertEqual(report["automatic_updates"], 0)


if __name__ == "__main__":
    unittest.main()
