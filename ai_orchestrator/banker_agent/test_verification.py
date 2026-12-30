import unittest

from .attribution import title_agrees
from .evidence import Source
from .history_events import history_events
from .identity import primary_cards
from .verification import document_leads, verify

C = {"name": "Ria Das", "firm": "KPMG"}
URL = "https://kpmg.com/team/ria-das"
PAGE = Source("page", URL, "Ria Das Partner", 1700000000)
ROW = dict(status="page_hold", history=[], transcription_match=True)
READ = dict(
    source=1,
    person="Ria Das",
    organization="KPMG",
    designation="Partner",
    time_basis="undated",
)


class TestFields(unittest.TestCase):
    def test_disputed_title_keeps_firm(self):
        fields = verify(C, [PAGE], dict(ROW, status="conflict"), READ)
        self.assertEqual(fields["firm"]["value"], "KPMG")
        self.assertEqual(fields["designation"]["state"], "conflict")
        self.assertEqual(fields["recency"]["state"], "undated")

    def test_reject_wrong_identity_or_source(self):
        for read in (dict(READ, person="Ria Doe"), dict(READ, source=4)):
            self.assertFalse(verify(C, [PAGE], ROW, read)["firm"]["value"])
        self.assertFalse(
            verify(
                C,
                [PAGE],
                dict(ROW, status="identity_hold", basis="Shared profile"),
                READ,
            )["designation"]["value"]
        )

    def test_no_guessed_rank_or_timing(self):
        fields = verify(
            C,
            [PAGE],
            ROW,
            dict(
                READ,
                designation="Senior Partner",
                time_basis="explicit_current",
                time_quote="today",
            ),
        )
        self.assertEqual(fields["firm"]["state"], "listed")
        self.assertFalse(fields["designation"]["value"])
        self.assertFalse(fields["recency"]["value"])

    def test_keep_historical_date_only_when_attached(self):
        for text, expected in [
            ("Ria Das Partner as of 2021", "2021"),
            ("Ria Das Partner. Sam Roy Director as of 2021", ""),
        ]:
            fields = verify(C, [Source("page", URL, text, 1)], ROW, READ)
            self.assertEqual(fields["recency"]["value"], expected)

    def test_rank_staff_above_author_and_newer_first(self):
        author = Source("page", "https://kpmg.com/authors/ria", PAGE.text, 1900000000)
        old = Source("page", URL, PAGE.text, 1)
        self.assertEqual(primary_cards(C, [author, old, PAGE])[0][0], 3)

    def test_pdf_lead_only(self):
        source = Source("pdf", "https://kpmg.com/team.pdf", PAGE.text, 1, 5)
        self.assertEqual(list(document_leads(C, [source]))[0]["page"], 5)
        self.assertFalse(primary_cards(C, [source]))

    def test_full_title_required(self):
        page = Source("page", URL, "Ria Das Partner and Global Head", 1)
        self.assertFalse(verify(C, [page], ROW, READ)["designation"]["value"])
        self.assertTrue(title_agrees("SVP", "Senior Vice President", "KPMG"))
        self.assertFalse(title_agrees("VP", "Senior Vice President", "KPMG"))

    def test_rehire_timeline_and_reversed_months(self):
        def job(dates):
            return Source(
                "page",
                URL,
                "Ria Das previously worked at Oak Partners from " + dates + ".",
                1,
            )

        records = history_events(
            C,
            [
                job("May 2021 to July 2022"),
                job("June 2014 to June 2015"),
                job("June 2014 to June 2015"),
                job("December 2019 to January 2019"),
            ],
        )
        self.assertEqual([r["start"] for r in records], ["June 2014", "May 2021"])

    def test_reject_embedded_names_and_related_profiles_for_firm(self):
        row = dict(ROW, discovery="snippet_lead", linked=[1, 2, 3])
        sources = [
            Source("snippet", "https://example.com/people", text, 0)
            for text in (
                "KPMG | Director Name: Satya Ria Das",
                "Ria Das - Others named Ria Das KPMG",
                "Ria Das - Partner at KPMG",
            )
        ]
        self.assertEqual(verify(C, sources, row, None)["firm"]["source"], 3)
        self.assertFalse(
            verify(C, sources, dict(row, linked=[1, 2]), None)["firm"]["value"]
        )

    def test_independent_date_disagreement_withholds_date(self):
        page = Source("page", URL, "Ria Das Partner as of 2026", 1798567097)
        for name, role, stamp, state in (
            ("Ria Das", "Partner", "2026", "dated_listing"),
            ("Ria Das", "Ria Das Partner", "2026", "dated_listing"),
            ("Ria Das", "Senior Partner", "2026", "unconfirmed"),
            ("Ria Das", "Partner", "2020", "unconfirmed"),
            ("Ria Deo", "Partner", "2026", "unconfirmed"),
        ):
            reading = dict(
                READ, dated_read=dict(person=name, designation=role, as_of=stamp)
            )
            fields = verify(C, [page], ROW, reading)
            self.assertEqual(fields["recency"]["state"], state)
