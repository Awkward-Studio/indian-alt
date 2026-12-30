import unittest
from types import SimpleNamespace

from .evidence import Source, grade, html_evidence

C = {"id": "a", "name": "Ria Das", "firm": "Elm Capital"}
U = "https://elmcapital.com/team/"


def proposal(title="Director", employer="Elm Capital", ids=(1,)):
    return SimpleNamespace(title=title, employer=employer, sources=ids)


class EvidenceTests(unittest.TestCase):
    def test_card(self):
        text, _ = html_evidence(
            b"<div><section><h3>Jay Lin</h3>Director</section><section>Partner<h3>Ria Das</h3></section></div>",
            U,
            C["name"],
        )
        self.assertEqual(text, "Partner Ria Das")
        page = Source("page", U, text, 1)
        self.assertEqual(grade(C, [page], proposal("Partner"))[0], "review")
        self.assertEqual(grade(C, [page], proposal())[0], "employer_only")

    def test_invalid_and_snippet(self):
        s = Source("snippet", U, "Ria Das Director at Elm Capital", 1)
        self.assertEqual(grade(C, [s], proposal(ids=[0]))[0], "unresolved")
        self.assertEqual(grade(C, [s], proposal())[0], "lead")

    def test_move(self):
        s = Source(
            "page",
            "https://oakcapital.com/team/",
            "Ria Das Director Previously worked with Elm Capital",
            1,
        )
        self.assertEqual(grade(C, [s], proposal(employer="Oak Capital"))[0], "review")
        self.assertEqual(grade(C, [s], proposal())[0], "lead")

    def test_same_host_not_independent(self):
        s = Source("snippet", U, "Ria Das Director at Elm Capital", 1)
        self.assertEqual(grade(C, [s, s], proposal(ids=[1, 2]))[0], "lead")

    def test_earlier_role(self):
        page = Source("page", U, "Previously Ria Das Director at Elm Capital", 1)
        self.assertEqual(grade(C, [page], proposal())[0], "lead")

    def test_no_podcast(self):
        page = Source("page", "https://elmcapital.com/podcasts/", "Ria Das Director", 1)
        self.assertNotEqual(grade(C, [page], proposal())[0], "review")

    def test_pdf_uses_page_number(self):
        import pymupdf

        from .evidence import pdf_evidence

        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page().insert_text((70, 70), "Ria Das Director")
            self.assertEqual(
                pdf_evidence(doc.tobytes(), "Ria Das"), [(2, "Ria Das Director")]
            )

    def test_issuer_contradiction(self):
        primary = Source("page", U, "Ria Das Vice President", 1)
        lead = Source(
            "snippet", U, "Ria Das Vice President. Ria is an AVP at Elm Capital", 1
        )
        self.assertEqual(
            grade(C, [primary, lead], proposal("Vice President"))[0], "conflict"
        )

    def test_other_profile_widget(self):
        s = Source(
            "snippet",
            "https://linkedin.com/in/jay",
            "Jay Lin Director Elm Capital, related Ria Das",
            1,
        )
        self.assertEqual(grade(C, [s], proposal())[0], "unresolved")

    def test_unrelated_namesake(self):
        s = Source(
            "snippet",
            "https://linkedin.com/in/ria",
            "Ria Das student at Brighton High School",
            1,
        )
        self.assertEqual(
            grade(C, [s], proposal("Student", "Brighton High School"))[0], "unresolved"
        )
