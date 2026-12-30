import unittest

from .attribution import external_dispute
from .evidence import Source

PERSON = {"name": "Ria Das", "firm": "Elm Capital Ltd"}
LINK = "https://www.linkedin.com/in/ria-das/"


def source(text, url="https://example.org/people/ria-das"):
    return Source("snippet", url, text, 1)


class ExternalDisputeTests(unittest.TestCase):
    def check(self, *rows, title="Vice President, Investment Banking", person=PERSON):
        return external_dispute(person, rows, person["firm"], title)

    def test_direct_external_contradiction(self):
        row = source(
            "Contact Ria Das, Email: & Phone Number | Senior Vice President at Elm Capital - ZoomInfo"
        )
        self.assertEqual(self.check(source("Ria Das - Elm Capital"), row), 2)
        self.assertEqual(
            self.check(source("Ria Das - SVP at Elm Capital Limited | LinkedIn", LINK)),
            1,
        )
        self.assertEqual(
            self.check(source("Ria Das is an Executive Director with Elm Capital.")), 1
        )

    def test_equivalent_or_compound_titles(self):
        for title, observed in [
            ("Vice President, Investment Banking", "VP"),
            ("SVP", "Senior Vice President"),
            ("MD", "Managing Director"),
            ("Director and Partner", "Partner"),
            ("Director & Partner", "Partner"),
            ("Director/Partner", "Partner"),
            ("Head of M&A", "Partner"),
        ]:
            with self.subTest(title=title):
                self.assertIsNone(
                    self.check(
                        source(f"Ria Das - {observed} at Elm Capital"), title=title
                    )
                )

    def test_adjacent_identity_and_dates(self):
        for text in [
            "Ria Das Kumar - SVP at Elm Capital",
            "Ria Das - Elm Capital | Other people Mira Roy - SVP at Elm Capital",
            "Ria Das - SVP at Elm Capital Partners",
            "Ria Das - SVP at Elm Capital…",
            "Ria Das - Previously SVP at Elm Capital",
            "Ria Das - SVP at Elm Capital | 2018 - 2020",
            "Ria Das - SVP at Another Bank | Experience: Elm Capital",
            "Ria Das - Director of Research at Elm Capital",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(self.check(source(text)))

    def test_other_profile_and_owned_site(self):
        row = source("Ria Das - SVP at Elm Capital", LINK)
        self.assertIsNone(
            self.check(row, source("Mira Roy - Director at Elm Capital", LINK))
        )
        self.assertIsNone(
            self.check(row, person=dict(PERSON, profile=LINK.rstrip("/") + "2"))
        )
        self.assertIsNone(
            self.check(
                source("Ria Das - SVP at BDO", "https://www.bdo.in/team/ria"),
                person=dict(PERSON, firm="BDO"),
            )
        )


class MoveAttributionTests(unittest.TestCase):
    def test_explicit_work_at_exact_firm_is_required(self):
        from .attribution import prior_clause

        for text in (
            "Ria Das - Partner. Prior to joining Elm Capital, she advised Oak Bank.",
            "Ria Das - Partner. Prior to joining Elm Capital, she invested in Oak Bank.",
            "Ria Das - Partner. She previously worked with clients including Oak Bank.",
            "Ria Das previously worked at Silver Oak Bank.",
            "Ria Das previously worked at Oak Bank Partners.",
            "Ria Das previously worked at Oak Bank…",
            "Ria Das previously worked at Oak Bank (2022 to present).",
            "Ria Das previously worked at Oak Bank from 2023 to 2018.",
            "Ria Das. Before joining Oak Bank, she worked with Elm Capital.",
            "Ria Das. Prior to joining Elm Capital, she studied at Oak Bank.",
            "Ria Das. Prior to joining Elm Capital, she was not a director at Oak Bank.",
        ):
            with self.subTest(text=text):
                self.assertEqual(prior_clause("Ria Das", "Oak Bank", text), "")

    def test_namesakes_and_neighbor_roles_cannot_link_a_move(self):
        from .attribution import prior_clause

        for text in (
            "Ria Das, Partner. Mira Das previously worked at Oak Bank.",
            "Ria Das, Partner. Mira Roy, Director at Elm. She previously worked at Oak Bank.",
            "Ria Das, Partner. Mira Roy - Director at Elm. She previously worked at Oak Bank.",
            "Ria Das, Partner. Mira Roy | Partner | Previously worked with Oak Bank.",
            "Ria Das, Partner. Mr. Sam Roy joined Elm. He previously worked at Oak Bank.",
            "Ria Das, Partner. Her colleague Ria Roy joined from Oak Bank.",
            "Ria Das, Partner. Mira Roy, Director, joined from Oak Bank.",
            "Ria Das, Partner. Related profiles. Mira Roy formerly at Oak Bank.",
            "Ria Das, Partner. Previously, Mira Roy worked at Oak Bank.",
            "Ria Das Kumar Director. She previously worked for Oak Bank.",
            "Ria Das-Gupta previously worked at Oak Bank.",
            "Ria Das joined Elm Capital…She previously worked at Oak Bank.",
        ):
            with self.subTest(text=text):
                self.assertEqual(prior_clause("Ria Das", "Oak Bank", text), "")

    def test_unambiguous_work_grammar_and_legal_suffixes(self):
        from .attribution import prior_clause

        for text in (
            "Ria Das - Partner. She previously worked at Oak Bank.",
            "Ria Das - Partner. Previously at Oak Bank, she moved to Elm.",
            "Ria Das joined Elm Capital from Oak Bank in 2019.",
            "Ria Das - Partner. Prior to joining Elm, she was a director at Oak Bank.",
            "Ria Das - Partner. Prior to joining Elm, Ria worked at Oak Bank.",
            "Ria Das - Partner. Ria previously worked at Oak Bank from 2018 to 2020.",
            "Ria Das formerly at Oak Bank Pvt. Ltd. She is now at Elm.",
            "Ria Das previously worked with Pine Capital and Oak Bank LLP.",
            "Ria Das - Partner. She was previously a director at Oak Bank.",
        ):
            with self.subTest(text=text):
                passage = prior_clause("Ria Das", "Oak Bank Ltd", text)
                self.assertIn("Oak Bank", passage)
                self.assertIn(passage, text)

    def test_pronoun_after_another_biography_is_unattributable(self):
        from itertools import product

        from .attribution import prior_clause

        people = [
            "Mira Roy",
            "Mira Das",
            "M. Shah",
            "Sam R. Shah",
            "John D'Costa",
            "Mira Roy-Gupta",
        ]
        lines = [
            " served as Partner. He previously worked at Oak Bank.",
            " - Director at Elm. She previously worked at Oak Bank.",
            ", Vice President at Elm. Previously at Oak Bank, she covered M&A.",
            " — Partner. She worked at Oak Bank from 2011 to 2013.",
        ]
        for person, line in product(people, lines):
            text = "Ria Das Partner. " + person + line
            with self.subTest(text=text):
                self.assertFalse(prior_clause("Ria Das", "Oak Bank", text))


class NamedRoleTests(unittest.TestCase):
    def roles(self, text):
        from .attribution import adjacent

        page = Source("page", "https://kpmg.com/people/ria-das", text, 1700000000)
        return adjacent(PERSON["name"], page)

    def test_quote_includes_the_complete_parenthesized_listing(self):
        for title in ("Senior Vice President", "Director (Investment Banking)"):
            listing = f"Ria Das ({title})"
            self.assertEqual(
                self.roles(listing + " With over 11 years of experience"),
                [(title, listing)],
            )
            self.assertEqual(self.roles(listing[:-1]), [])

    def test_keep_seniority_division_and_dual_roles(self):
        for title in (
            "Partner and Head, Transaction Services",
            "Director (Investment Banking)",
            "Senior Vice President – Investment Banking",
            "Associate Director, Corporate Finance",
            "Director, Mergers & Acquisitions",
            "Managing Director & CEO",
            "Co-Founder and Managing Partner",
            "Partner and Head of Investment Banking",
            "Managing Director and Head, Corporate Finance",
            "Group Head - Investment Banking",
            "Executive Vice President, Capital Markets",
            "VP – Transaction Advisory",
            "Senior Associate - Private Equity",
            "Chief Investment Officer",
            "Director of Research",
            "Senior Manager – Credit Risk",
            "Associate Counsel",
        ):
            with self.subTest(title=title):
                listing = f"Ria Das - {title}"
                self.assertEqual(self.roles(listing + " Read More"), [(title, listing)])

    def test_no_clipped_roles_or_non_employees(self):
        for text in (
            "Ria Das Partner Relations",
            "Ria Das Director & Investor Relations Lead",
            "Ria Das Director…",
            "Ria Das Director (Operations",
            "Ria Das Partner at Other Firm",
            "Ria Das Director at Oak Bank | Read more",
            "Ria Das VP at Oak Bank where she covers M&A",
            "Ria Das Partner with Oak Bank before joining KPMG",
            "Ria Das Senior Manager at Oak Bank (India)",
            "Ria Das Senior Vice President, Example Capital",
            "Ria Das Manager for Oak Bank",
            "People also viewed Ria Das - Partner",
            "Meet other people named Ria Das Partner",
            "Former Ria Das Director",
            "Mira Ria Das Director",
            "Ria Das Kumar Director",
            "By Ria Das, Partner",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.roles(text), [])

    def test_dated_or_ended_roles_do_not_reappear_as_current(self):
        for tail in (
            " (2017–2021)",
            " from June 2018 to 2023",
            " 2018 to 2021",
            " (Former)",
            " | Previously",
            ", Retired",
            " (Retd.)",
            " until 2020",
            " through March 2021",
            " – Ex-employee",
            " Feb 2018–May 2022",
            " resigned in 2023",
            " who has left the firm",
            ", stepped down in February",
        ):
            with self.subTest(tail=tail):
                self.assertEqual(self.roles("Ria Das Director" + tail), [])

    def test_listing_boundaries_keep_real_roles(self):
        for text, quote in (
            ("Mr. Ria Das Director", "Ria Das Director"),
            ("Sam Roy Director Ria Das Director", "Ria Das Director"),
            (
                "Ria Das Director. Sam Roy previously held this position.",
                "Ria Das Director",
            ),
            ("Ria Das Director as of 2021", "Ria Das Director"),
            ("Ria Das Director at KPMG", "Ria Das Director"),
            ("Ria Das Director at KPMG India Read More", "Ria Das Director"),
            ("Ria Das Director at KPMG where she covers banking", "Ria Das Director"),
            ("Our People Ria Das Director, KPMG India", "Ria Das Director"),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.roles(text), [("Director", quote)])


class RankComparisonTests(unittest.TestCase):
    def test_equivalent_expansions_preserve_division_and_publisher_suffix(self):
        from .attribution import title_agrees

        for short, full in (
            ("Sr. VP – Capital Markets", "Senior Vice President, Capital Markets"),
            ("Senior VP", "Senior Vice President"),
            ("Asst. VP", "Assistant Vice President"),
            ("Co-Founder & Managing Director", "Co-Founder and Managing Director"),
            ("CFO", "Chief Financial Officer"),
            ("EVP", "Executive Vice President"),
            (
                "VP - Investment Banking KPMG in India",
                "Vice President, Investment Banking",
            ),
        ):
            with self.subTest(short=short):
                self.assertTrue(title_agrees(short, full, "KPMG"))

    def test_no_ambiguous_acronym_or_division_shortening(self):
        from .attribution import title_agrees

        for short, full in (
            ("AVP", "Assistant Vice President"),
            ("AVP", "Associate Vice President"),
            ("CIO", "Chief Investment Officer"),
            ("Director", "Managing Director"),
            ("Partner", "Partner and Head, Transaction Services"),
            ("VP - Investment Banking", "Vice President"),
            ("VP Elm Capital", "Vice President"),
            ("---", "..."),
        ):
            with self.subTest(short=short):
                self.assertFalse(title_agrees(short, full, "KPMG"))

    def test_external_rank_ambiguity_cannot_trigger_a_dispute(self):
        for expected, observed in (
            ("Assistant Vice President", "AVP"),
            ("AVP", "Assistant Vice President"),
            ("Associate Vice President", "AVP"),
            ("Senior VP - Investment Banking", "SVP"),
        ):
            row = source(f"Ria Das - {observed} at Elm Capital")
            with self.subTest(expected=expected):
                self.assertIsNone(
                    external_dispute(PERSON, [row], "Elm Capital", expected)
                )

    def test_competing_profile_ids_are_not_a_role_conflict(self):
        sources = [
            source("Ria Das - SVP at Elm Capital", LINK),
            source("Ria Das - VP at Elm Capital", LINK.rstrip("/") + "-2/"),
        ]
        self.assertIsNone(
            external_dispute(PERSON, sources, "Elm Capital", "Vice President")
        )
        self.assertEqual(
            external_dispute(
                dict(PERSON, profile=LINK), sources, "Elm Capital", "Vice President"
            ),
            1,
        )
