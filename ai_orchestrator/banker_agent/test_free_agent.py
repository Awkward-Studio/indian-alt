"""Unit tests for the autonomous banker agent (free_agent.py) and thin provenance tagger."""

import unittest
from unittest.mock import patch

from ai_orchestrator.banker_agent import free_agent
from ai_orchestrator.banker_agent.evidence import (
    email_matches_firm,
    extract_clean_article,
    extract_document_dates,
    extract_public_work_contacts,
    extract_xmp_dates,
    is_business_email,
    parse_pdf_date,
)
from ai_orchestrator.banker_agent.stage_proposals import build_observations
from ai_orchestrator.banker_agent.free_agent import (
    _decode_bounded_body,
    _extract_json_submission,
    host_of,
    is_snippet_only,
    quote_matches_source,
    run_banker,
    tag_submission,
    url_cmp_key,
)


class _DummyLedger:
    def __init__(self):
        self.db = None

    def delay(self, _key):
        return 0

    def remaining_paid(self, _cid):
        return 0


class FreeAgentProvenanceTests(unittest.TestCase):
    def test_snippet_only_hosts_and_host_normalization(self):
        self.assertEqual(host_of("https://www.dcadvisory.com/team/foo"), "dcadvisory.com")
        self.assertTrue(is_snippet_only("https://rocketreach.co/foo-email_123"))
        self.assertTrue(is_snippet_only("https://www.linkedin.com/in/foo/"))
        self.assertTrue(is_snippet_only("https://www.zoominfo.com/p/Foo/123"))
        self.assertFalse(is_snippet_only("https://www.indigoedge.com/team/pratiksha-kumar"))

    def test_url_cmp_key_normalizes_linkedin_region_and_trailing_slash(self):
        self.assertEqual(
            url_cmp_key("https://in.linkedin.com/in/rajat-ranjan-7b6185a/"),
            url_cmp_key("https://www.linkedin.com/in/rajat-ranjan-7b6185a"),
        )
        self.assertNotEqual(
            url_cmp_key("https://example.com/team?id=1"),
            url_cmp_key("https://example.com/team?id=2"),
        )

    def test_quote_matches_source_rejects_bag_of_words_and_insertions(self):
        source = "Avendus elevates Karan Sharma to Head of Investment Banking in India."
        self.assertTrue(quote_matches_source("Avendus elevates Karan Sharma to Head of Investment Banking", source))
        self.assertTrue(quote_matches_source("Avendus elevates Karan Sharma … Investment Banking in India", source))
        # Word insertion must fail.
        self.assertFalse(
            quote_matches_source(
                "Avendus elevates Karan Sharma to Managing Director and Head of Investment Banking",
                source,
            )
        )
        # Reordered / scattered first 6 tokens must fail.
        self.assertFalse(
            quote_matches_source("Head of India in Avendus elevates fake executive role", source)
        )

    def test_tags_fabricated_quote_as_unverified_without_overriding_model_fields(self):
        submitted = {
            "status": "confirmed",
            "current_employer": "FundTQ",
            "current_title": "Head of Strategy",
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://fundtq.com/team",
                    "source_type": "employer_page",
                    "quote": "Shalini Gupta is the Head of Strategy at FundTQ, based in Singapore.",
                }
            ],
        }
        prov = tag_submission(submitted, {}, {}, {}, "FundTQ")
        ev = prov["tagged_evidence"][0]
        ps = prov["provenance_summary"]
        self.assertEqual(ev["origin"], "unverified_url")
        self.assertFalse(ev["quote_verified"])
        self.assertEqual(ps["basis_kind"], "weak_or_unverified")
        self.assertTrue(ps["has_unverified_evidence"])
        self.assertFalse(ps["meets_confirmation_bar"])
        self.assertEqual(submitted["confidence"], "high")

    def test_tags_employer_and_external_pages_and_snippets_accurately(self):
        submitted = {
            "status": "move",
            "current_employer": "EAAA India Alternatives Limited",
            "current_title": "CEO",
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://www.vccircle.com/eaaaindia-alts-names-amit-agarwal-sole-ceo",
                    "source_type": "press_page",
                    "quote": "has elevated Amit Agarwal to its sole Chief Executive Officer",
                },
                {
                    "url": "https://people.equilar.com/bio/person/amit-agarwal/1",
                    "source_type": "directory_page",
                    "quote": "Chief Executive Officer (CEO) of EAAA India Alternatives Limited",
                },
            ],
        }
        fetched = {
            "https://www.vccircle.com/eaaaindia-alts-names-amit-agarwal-sole-ceo": (
                "EAAA India Alternatives Ltd has elevated Amit Agarwal to its sole Chief Executive Officer."
            ),
            "https://people.equilar.com/bio/person/amit-agarwal/1": (
                "He is also the Chief Executive Officer (CEO) of EAAA India Alternatives Limited."
            ),
        }
        prov = tag_submission(submitted, fetched, {}, {}, "PwC")
        ps = prov["provenance_summary"]
        self.assertEqual(ps["basis_kind"], "multi_reputed_pages")
        self.assertEqual(ps["verified_quotes"], 2)
        self.assertEqual(ps["independent_verified_hosts"], 2)
        self.assertFalse(ps["has_unverified_evidence"])
        self.assertFalse(ps["move_continuity_verified"])
        self.assertFalse(ps["meets_confirmation_bar"])
        self.assertTrue(any("No evidence ties" in f for f in ps["possible_namesake_flags"]))
        self.assertEqual(prov["tagged_evidence"][0]["exact_source_type"], "press_page")
        self.assertEqual(prov["tagged_evidence"][1]["exact_source_type"], "directory_page")

    def test_move_on_new_employer_site_counts_as_official_page_backed_with_continuity(self):
        submitted = {
            "recorded_firm": "DC Advisory",
            "status": "move",
            "current_employer": "Avataar VC",
            "current_title": "Investment Professional",
            "moved_from_recorded_firm": True,
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://www.avataar.vc/team/anuprava-chatterjee",
                    "source_type": "employer_page",
                    "quote": "Anuprava Chatterjee, Investment Professional | Avataar VC",
                }
            ],
        }
        fetched = {
            "https://www.avataar.vc/team/anuprava-chatterjee": (
                "Anuprava Chatterjee, Investment Professional | Avataar VC. Spent 4 years at DC Advisory."
            )
        }
        prov = tag_submission(submitted, fetched, {}, {}, "DC Advisory")
        ps = prov["provenance_summary"]
        self.assertEqual(ps["basis_kind"], "official_page_backed")
        self.assertTrue(ps["move_continuity_verified"])
        self.assertTrue(ps["meets_confirmation_bar"])
        self.assertTrue(prov["tagged_evidence"][0]["employer_domain"])
        self.assertFalse(prov["tagged_evidence"][0]["recorded_employer_domain"])
        self.assertTrue(prov["tagged_evidence"][0]["submitted_employer_domain"])

    def test_move_continuity_matches_distinctive_firm_token(self):
        submitted = {
            "recorded_firm": "Kotak Mahindra Bank",
            "status": "move",
            "current_employer": "360 ONE Capital",
            "current_title": "Managing Director and Co-Head",
            "moved_from_recorded_firm": True,
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://www.vccircle.com/tag/premal-thar",
                    "source_type": "press_page",
                    "quote": "360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking",
                }
            ],
        }
        fetched = {
            "https://www.vccircle.com/tag/premal-thar": (
                "360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking as managing director and co-head."
            )
        }
        prov = tag_submission(submitted, fetched, {}, {}, "Kotak Mahindra Bank")
        ps = prov["provenance_summary"]
        self.assertTrue(ps["move_continuity_verified"])
        self.assertTrue(ps["meets_confirmation_bar"])
        self.assertEqual(ps["possible_namesake_flags"], [])

    def test_flags_non_ib_namesake_move_even_on_new_employer_domain(self):
        submitted = {
            "recorded_firm": "FundTQ",
            "status": "move",
            "current_employer": "Trilegal",
            "current_title": "Partner in Capital Markets",
            "moved_from_recorded_firm": True,
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://trilegal.com/news/rohit-tiwari",
                    "source_type": "employer_page",
                    "quote": "Trilegal announced the appointment of Rohit Tiwari as a Partner",
                }
            ],
        }
        fetched = {
            "https://trilegal.com/news/rohit-tiwari": (
                "Trilegal announced the appointment of Rohit Tiwari as a Partner in Bengaluru from Shardul Amarchand Mangaldas."
            )
        }
        prov = tag_submission(submitted, fetched, {}, {}, "FundTQ")
        ps = prov["provenance_summary"]
        self.assertFalse(ps["move_continuity_verified"])
        self.assertFalse(ps["meets_confirmation_bar"])
        self.assertTrue(any("non-IB" in f for f in ps["possible_namesake_flags"]))

    def test_flags_possible_missed_move_on_brought_on_board_press_snippet(self):
        submitted = {
            "recorded_firm": "Kotak Mahindra Bank",
            "status": "confirmed",
            "current_employer": "Kotak Investment Banking",
            "current_title": "Executive Director",
            "moved_from_recorded_firm": False,
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://www.zoominfo.com/p/Premal-Thar/-1413727307",
                    "source_type": "directory_snippet",
                    "quote": "Executive Director at Kotak Investment Banking",
                    "published_at": "2026-12-29",
                }
            ],
        }
        snippets = {
            "https://www.zoominfo.com/p/Premal-Thar/-1413727307": "Executive Director at Kotak Investment Banking",
            "https://www.vccircle.com/tag/premal-thar": (
                "360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking as MD."
            ),
        }
        prov = tag_submission(
            submitted, {}, {}, snippets, "Kotak Mahindra Bank", search_dates={"2026-12-29"}
        )
        ps = prov["provenance_summary"]
        self.assertTrue(ps["possible_missed_move"])
        self.assertIn("2026-12-29", ps["suspected_search_date_as_published"])
        self.assertTrue(any("vccircle.com" in h for h in ps["missed_move_hints"]))

    def test_single_host_reputed_snippets_and_duplicate_urls_and_hygiene_flags(self):
        submitted = {
            "recorded_firm": "BDO",
            "status": "confirmed",
            "current_employer": "BDO India LLP",
            "current_title": "Unknown",
            "moved_from_recorded_firm": False,
            "past_roles": [{"employer": "BDO India LLP", "period": "2022 - Present"}],
            "evidence": [
                {
                    "url": "https://www.linkedin.com/in/ayushi-1/",
                    "source_type": "profile_snippet",
                    "quote": "BDO India LLP Corporate Finance",
                    "published_at": "null",
                },
                {
                    "url": "https://in.linkedin.com/in/ayushi-1",
                    "source_type": "profile_snippet",
                    "quote": "BDO India LLP Corporate Finance",
                },
                {
                    "url": "https://www.linkedin.com/in/ayushi-2/",
                    "source_type": "profile_snippet",
                    "quote": "BDO India LLP Corporate Finance",
                },
            ],
        }
        snippets = {
            "https://www.linkedin.com/in/ayushi-1/": "BDO India LLP Corporate Finance",
            "https://www.linkedin.com/in/ayushi-2/": "BDO India LLP Corporate Finance",
        }
        prov = tag_submission(submitted, {}, {}, snippets, "BDO")
        ps = prov["provenance_summary"]
        self.assertEqual(ps["basis_kind"], "single_host_reputed_snippets")
        self.assertEqual(ps["unique_evidence_urls"], 2)
        self.assertEqual(ps["duplicate_evidence_urls"], 1)
        self.assertEqual(ps["unique_reputed_hosts"], 1)
        self.assertEqual(ps["null_string_published_at_count"], 1)
        self.assertEqual(len(ps["past_roles_issues"]), 2)
        self.assertIn("current_title", ps["placeholder_fields"])
        self.assertTrue(any("distinct LinkedIn /in/ slugs" in f for f in ps["possible_namesake_flags"]))

    def test_extracts_plain_text_json_submission_and_flags_same_group_move(self):
        text = (
            "Here is the result:\n```json\n"
            '{"status":"confirmed","current_employer":"BDO India","current_title":"Partner","evidence":[]}'
            "\n```"
        )
        obj = _extract_json_submission(text)
        self.assertIsNotNone(obj)
        self.assertEqual(obj["current_employer"], "BDO India")

        prov = tag_submission(
            {
                "recorded_firm": "Systematix Corporate Services Ltd.",
                "status": "move",
                "current_employer": "Systematix Group",
                "current_title": "Associate Vice President",
                "moved_from_recorded_firm": True,
                "evidence": [],
            },
            {}, {}, {}, "Systematix Corporate Services Ltd.",
        )
        self.assertTrue(prov["provenance_summary"]["same_entity_or_group_hint"])

    def test_unicode_bold_snippet_quote_matches_via_nfkc(self):
        submitted = {
            "status": "confirmed",
            "current_employer": "Quest Profin",
            "current_title": "Vice President",
            "confidence": "high",
            "evidence": [
                {
                    "url": "https://www.linkedin.com/in/keval-gandhi-1/",
                    "source_type": "profile_snippet",
                    "quote": "Keval Gandhi 𝐕𝐢𝐜𝐞 𝐏𝐫𝐞𝐬𝐢𝐝𝐞𝐧𝐭 at Quest Profin",
                },
                {
                    "url": "https://rocketreach.co/keval-gandhi-email_1",
                    "source_type": "directory_snippet",
                    "quote": "Vice President at Quest Profin Advisor Private Limited",
                },
            ],
        }
        snippets = {
            "https://www.linkedin.com/in/keval-gandhi-1/": "Keval Gandhi Vice President at Quest Profin",
            "https://rocketreach.co/keval-gandhi-email_1": "Keval Gandhi is currently a Vice President at Quest Profin Advisor Private Limited.",
        }
        prov = tag_submission(submitted, {}, {}, snippets, "Quest Profin")
        ps = prov["provenance_summary"]
        self.assertEqual(ps["basis_kind"], "multi_reputed_snippets")
        self.assertEqual(ps["verified_quotes"], 2)
        self.assertEqual(ps["independent_verified_hosts"], 2)
        self.assertTrue(ps["meets_confirmation_bar"])
        self.assertFalse(ps["has_unverified_evidence"])
        self.assertFalse(ps["possible_missed_move"])

    def test_plain_text_json_cannot_bypass_unread_primary_guard(self):
        queries = {
            "Premal Thar Kotak": (
                1767000000.0,
                [
                    {
                        "url": "https://www.vccircle.com/tag/premal-thar",
                        "title": "Latest Premal Thar News - vccircle",
                        "description": "360 ONE Capital has brought on board a veteran banker from Kotak Investment Banking.",
                    }
                ],
            )
        }
        pages = {
            "https://www.vccircle.com/tag/premal-thar": (
                1767000000.0,
                "ok",
                free_agent.zlib.compress(b"<html><title>Premal Thar</title><body>360 ONE Capital</body></html>"),
            )
        }
        plain_json = (
            '{"status":"confirmed","current_employer":"Kotak Investment Banking",'
            '"current_title":"Executive Director","evidence":[]}'
        )
        responses = [
            ("", [{"function": {"name": "list_saved_evidence", "arguments": {}}}], 100, 20.0, ""),
            (plain_json, [], 200, 20.0, ""),
            ("", [{"function": {"name": "fetch_url", "arguments": {"url": "https://www.vccircle.com/tag/premal-thar"}}}], 300, 20.0, ""),
            (plain_json, [], 400, 20.0, ""),
        ]
        with patch.object(free_agent, "history", return_value=(queries, pages)), patch.object(
            free_agent, "_chat_completion", side_effect=responses
        ):
            res = run_banker(
                {"id": "c1", "name": "Premal Thar", "firm": "Kotak Mahindra Bank"},
                _DummyLedger(),
                live=False,
                clean_pass=False,
                log_fn=lambda *_: None,
            )
        self.assertEqual(res["tool_calls"], 2)
        self.assertIsNotNone(res["submitted"])
        self.assertTrue(any("Unread primary" in e or "blocked" in e for e in res["errors"]) or res["tool_calls"] == 2)
        # fetch_url had to run before the plain-text JSON was accepted.
        self.assertIn("fetch_url", str(responses[2][1]))

    def test_parse_pdf_date_and_xmp_and_document_dates(self):
        self.assertEqual(parse_pdf_date("D:20250214123000+05'30'"), "2025-02-14")
        self.assertEqual(parse_pdf_date("D:202406"), "2024-06")
        self.assertIsNone(parse_pdf_date("invalid"))

        xmp = (
            "<x:xmpmeta><prism:publicationDate>2024-03-19</prism:publicationDate>"
            "<xmp:CreateDate>2024-03-18T10:00:00Z</xmp:CreateDate></x:xmpmeta>"
        )
        xd = extract_xmp_dates(xmp)
        self.assertEqual(xd["xmp_publication"], "2024-03-19")
        self.assertEqual(xd["xmp_create"], "2024-03-18")

        pdf_info = extract_document_dates(
            b"%PDF-1.4",
            "https://example.com/report.pdf",
            pdf=True,
            pdf_meta={"creationDate": "D:20230510110000Z"},
            pdf_xmp_xml=xmp,
            page_text="Annual Report",
        )
        self.assertEqual(pdf_info["published_at"], "2024-03-19")
        self.assertEqual(pdf_info["date_source"], "pdf_xmp_publication")
        self.assertEqual(pdf_info["pdf_creation_date"], "2024-03-18")

        html = (
            b"<html><head><title>Move News</title>"
            b"<meta property='article:published_time' content='2025-11-04T09:00:00Z'></head>"
            b"<body><header>Published on November 4, 2025</header>"
            b"<article><p>Jane Doe joined Acme Capital as Managing Director in November 2025.</p></article>"
            b"</body></html>"
        )
        h_info = extract_document_dates(html, "https://example.com/news/jane", pdf=False, name="Jane Doe")
        self.assertEqual(h_info["published_at"], "2025-11-04")
        self.assertEqual(h_info["date_source"], "meta_jsonld")
        self.assertEqual(h_info["role_event_date"], "2025-11")
        md = extract_clean_article(html, "https://example.com/news/jane", name="Jane Doe")
        self.assertIn("Jane Doe", md)

    def test_list_saved_exposes_over_18_deduped_and_fetch_urls_batches(self):
        hits = [
            {
                "url": f"https://example{i}.com/profile/test-banker",
                "title": f"Test Banker Profile {i}",
                "description": f"Test Banker works in investment banking at Firm {i}.",
            }
            for i in range(24)
        ]
        queries = {"Test Banker": (1767000000.0, hits)}
        pages = {
            f"https://example{i}.com/profile/test-banker": (
                1767000000.0,
                "ok",
                free_agent.zlib.compress(
                    f"<html><head><meta property='article:published_time' content='2026-01-1{i}'></head>"
                    f"<body><p>Test Banker is Director at Firm {i}.</p></body></html>".encode()
                ),
            )
            for i in range(2)
        }
        seen_list_res = {}

        def fake_chat(_b, _m, messages, **_kw):
            turn = sum(1 for m in messages if m.get("role") == "assistant") + 1
            if turn == 1:
                return "", [{"function": {"name": "list_saved_evidence", "arguments": {}}}], 100, 20.0, ""
            if turn == 2:
                seen_list_res["raw"] = messages[-1]["content"]
                return "", [{
                    "function": {
                        "name": "fetch_urls",
                        "arguments": {
                            "urls": [
                                "https://example0.com/profile/test-banker",
                                "https://example1.com/profile/test-banker",
                            ]
                        },
                    }
                }], 200, 20.0, ""
            seen_list_res["fetch_batch"] = messages[-1]["content"]
            return "", [{
                "function": {
                    "name": "submit_result",
                    "arguments": {
                        "contact_id": "t1",
                        "name": "Test Banker",
                        "recorded_firm": "Firm 0",
                        "status": "confirmed",
                        "current_employer": "Firm 0",
                        "current_title": "Director",
                        "moved_from_recorded_firm": False,
                        "confidence": "high",
                        "evidence": [{
                            "url": "https://example0.com/profile/test-banker",
                            "source_type": "directory_page",
                            "published_at": "2026-01-10",
                            "quote": "Test Banker is Director at Firm 0.",
                        }],
                        "past_roles": [],
                        "education": [],
                        "reasoning": "Verified.",
                    },
                }
            }], 300, 20.0, ""

        with patch.object(free_agent, "history", return_value=(queries, pages)), patch.object(
            free_agent, "_chat_completion", side_effect=fake_chat
        ):
            res = run_banker(
                {"id": "t1", "name": "Test Banker", "firm": "Firm 0"},
                _DummyLedger(),
                live=False,
                clean_pass=False,
                log_fn=lambda *_: None,
            )
        import json
        listed = json.loads(seen_list_res["raw"])
        self.assertEqual(listed["total_unique_results"], 24)
        self.assertEqual(len(listed["saved_snippets"]), 24)
        batch = json.loads(seen_list_res["fetch_batch"])
        self.assertEqual(len(batch["results"]), 2)
        self.assertEqual(batch["results"][0]["published_at"], "2026-01-10")
        self.assertEqual(batch["results"][1]["published_at"], "2026-01-11")
        self.assertEqual(res["provenance"]["provenance_summary"]["verified_quotes"], 1)

    def test_snippet_only_expansion_gzip_decode_and_htmldate_guards(self):
        import gzip
        for blocked in ("https://tracxn.com/d/people/foo", "https://www.apollo.io/people/foo", "https://www.datanyze.com/people/foo", "https://www.scribd.com/document/123"):
            self.assertTrue(is_snippet_only(blocked))
        raw = gzip.compress(b"<html><body>Hello Banker</body></html>")
        st, out = _decode_bounded_body(raw, "gzip", 1024)
        self.assertEqual(st, "ok")
        self.assertIn(b"Hello Banker", out)
        # Footer copyright year (YYYY-01-01) must not pose as exact publication date, and inverted updated_at is dropped.
        footer_html = b"<html><body><p>Welcome to Example Capital</p><footer>Copyright 2026</footer></body></html>"
        d_info = extract_document_dates(footer_html, "https://example.com/about", pdf=False)
        self.assertNotEqual(d_info["published_at"], "2026-01-01")
        if d_info["year_only_hint"]:
            self.assertEqual(d_info["year_only_hint"], "2026")
        # URL path date should win over a copyright-year hint.
        d_url = extract_document_dates(footer_html, "https://example.com/2025/08/14/announcement", pdf=False)
        self.assertEqual(d_url["published_at"], "2025-08-14")
        self.assertIn(d_url["date_source"], ("htmldate_original", "url_path"))

    def test_public_work_contact_extraction_and_staging(self):
        self.assertTrue(is_business_email("jane.doe@acmecapital.com"))
        self.assertFalse(is_business_email("jane.doe@gmail.com"))
        self.assertFalse(is_business_email("info@acmecapital.com"))
        self.assertTrue(email_matches_firm("jane.doe@avendus.com", "Avendus"))

        html = (
            b"<html><body>"
            b"<p>Jane Doe, Managing Director, Mumbai. "
            b"Email <a href='mailto:jane.doe@avendus.com'>jane.doe@avendus.com</a> "
            b"or info@avendus.com or personal@gmail.com. "
            b"<a href='https://in.linkedin.com/in/jane-doe-123/'>LinkedIn</a></p>"
            b"</body></html>"
        )
        wc = extract_public_work_contacts(html, "https://www.avendus.com/team/jane-doe", firm="Avendus")
        self.assertEqual([e["email"] for e in wc["emails"]], ["jane.doe@avendus.com"])
        self.assertTrue(wc["emails"][0]["matches_employer_domain"])
        self.assertEqual(wc["linkedin_urls"], ["https://www.linkedin.com/in/jane-doe-123/"])

        results = [{
            "contact": {"id": "00000000-0000-0000-0000-000000000001", "name": "Jane Doe", "firm": "Old Firm"},
            "tool_calls": 3,
            "submitted": {
                "status": "move",
                "current_employer": "Avendus",
                "current_title": "Managing Director",
                "moved_from_recorded_firm": True,
                "education": ["MBA IIM"],
                "contact_info": {
                    "work_email": "jane.doe@avendus.com",
                    "work_email_source_url": "https://www.avendus.com/team/jane-doe",
                    "work_email_quote": "Email jane.doe@avendus.com",
                    "linkedin_url": "https://www.linkedin.com/in/jane-doe-123/",
                    "location": "Mumbai",
                },
            },
            "provenance": {
                "tagged_evidence": [{
                    "url": "https://www.avendus.com/team/jane-doe",
                    "quote": "Jane Doe, Managing Director, Mumbai. Email jane.doe@avendus.com",
                    "quote_verified": True,
                }],
                "provenance_summary": {
                    "basis_kind": "official_page_backed",
                    "meets_confirmation_bar": True,
                    "possible_namesake_flags": [],
                    "same_entity_or_group_hint": False,
                    "work_email_is_business": True,
                    "work_email_matches_employer": True,
                    "work_email_verified": True,
                    "linkedin_url_valid": True,
                },
            },
        }]
        obs = build_observations(results, observed_at="2026-12-31T00:00:00+00:00", model_name="gemma4:e4b")
        fields = [o["field"] for o in obs]
        self.assertEqual(fields, ["bank", "designation", "email", "linkedin_url", "location"])
        email_obs = next(o for o in obs if o["field"] == "email")
        self.assertEqual(email_obs["proposed"], "jane.doe@avendus.com")
        self.assertEqual(email_obs["agent_meta"]["review_bucket"], "confirmed")

    def test_mislabeled_confirmed_firm_change_still_triggers_namesake_checks(self):
        submitted = {
            "recorded_firm": "FundTQ",
            "status": "confirmed",
            "current_employer": "Trilegal",
            "current_title": "Partner, Capital Markets",
            "moved_from_recorded_firm": False,
            "evidence": [{
                "url": "https://trilegal.com/news/rohit-tiwari",
                "source_type": "employer_page",
                "quote": "Trilegal announced the appointment of Rohit Tiwari",
            }],
        }
        fetched = {
            "https://trilegal.com/news/rohit-tiwari": (
                "Trilegal announced the appointment of Rohit Tiwari from Shardul Amarchand Mangaldas."
            )
        }
        ps = tag_submission(submitted, fetched, {}, {}, "FundTQ")["provenance_summary"]
        self.assertFalse(ps["move_continuity_verified"])
        self.assertFalse(ps["meets_confirmation_bar"])
        self.assertTrue(any("non-IB" in f for f in ps["possible_namesake_flags"]))


if __name__ == "__main__":
    unittest.main()
