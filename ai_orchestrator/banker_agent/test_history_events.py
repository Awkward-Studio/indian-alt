import unittest

from .evidence import Source
from .history_events import history_events

CONTACT = {"name": "Ria Das", "firm": "Elm Capital"}
PROFILE = "https://www.linkedin.com/in/ria-das/"
GRAPHIC = "Ria Das - Director | LinkedIn Experience: Elm Capital Graphic Analyst Elm Capital Mar 2018 - Dec 2020"


def source(text, url="https://example.org/team"):
    return Source("snippet", url, text, 1)


class TestHistory(unittest.TestCase):
    def test_destination_and_legal_suffix(self):
        text = "Before joining Elm Capital, Ria Das worked with Old Bank Pvt. Ltd. She joined in 2020."
        rows = history_events(CONTACT, [source(text)] * 2)
        self.assertEqual(
            rows,
            [
                {
                    "source": 1,
                    "employer": "Old Bank Pvt. Ltd",
                    "kind": "prior",
                    "quote": text.split(". She")[0],
                    "start": "",
                    "end": "",
                }
            ],
        )

    def test_source_and_dates(self):
        text = "Ria Das - Elm Capital. She previously worked at Oak Partners from June 2018 to July 2020."
        rows = history_events(CONTACT, [source("wrong"), source(text)])
        self.assertEqual(
            rows,
            [
                {
                    "source": 2,
                    "employer": "Oak Partners",
                    "kind": "dated",
                    "quote": text[:-1],
                    "start": "June 2018",
                    "end": "July 2020",
                }
            ],
        )

    def test_prior_list_and_no_borrowed_dates(self):
        text = "Ria Das previously worked with Elm Capital and Oak Partners. MBA 2017 to 2019."
        rows = history_events(CONTACT, [source(text)])
        self.assertEqual([r["employer"] for r in rows], ["Elm Capital", "Oak Partners"])
        self.assertTrue(all(not r["end"] and "MBA" not in r["quote"] for r in rows))

    def test_ex_and_dated_profile(self):
        profile = source(GRAPHIC, PROFILE)
        rows = history_events(
            CONTACT, [source("[Ex-Elm Capital] Ria Das"), profile, profile]
        )
        self.assertEqual(
            rows,
            [
                {
                    "source": 2,
                    "employer": "Elm Capital",
                    "kind": "dated",
                    "quote": GRAPHIC,
                    "start": "Mar 2018",
                    "end": "Dec 2020",
                }
            ],
        )

    def test_unrelated_and_incomplete(self):
        for text in (
            "Ria Das joined Elm Capital in 2019.",
            "Ria Das worked at Elm Capital from 2020 to Present.",
            "Ria Das worked at Elm Capital from 2023 to 2020.",
            "Ria Das worked at Elm Capital. 2018 to 2020.",
            "Ria Das previously worked at Other Bank.",
            "Ria Das Kumar previously worked at Elm Capital.",
            "Ria Das, Elm Capital. Mira Roy previously worked at Elm Capital.",
            "Ria Das. Mira Roy joined Elm Capital. She previously worked at Oak Partners.",
            "[Ex-Oak] [Ex-Elm Capital] Ria Das",
            "Ria Das. People also viewed Ria Das previously worked at Elm Capital.",
        ):
            with self.subTest(text=text):
                self.assertEqual(history_events(CONTACT, [source(text)]), [])

    def test_competing_profiles(self):
        profile = source(GRAPHIC, PROFILE)
        for other in (
            source(GRAPHIC, PROFILE.rstrip("/") + "2"),
            source("Mira Roy - Elm Capital", PROFILE),
        ):
            self.assertEqual(history_events(CONTACT, [profile, other]), [])
        self.assertEqual(
            history_events(dict(CONTACT, profile=PROFILE.rstrip("/") + "2"), [profile]),
            [],
        )

    def test_duration_from_same_archived_biography(self):
        import zlib
        from unittest.mock import patch

        from .identity import complete_biographies

        contact = {
            "id": "example",
            "name": "Anuprava Chatterjee",
            "firm": "DC Advisory",
        }
        url = "https://avataar.vc/team/anuprava-chatterjee"
        lead = "Anuprava Chatterjee Investment Professional"
        text = "Before Avataar, he spent 4 years at DC Advisory"
        html = f"<h1>Anuprava Chatterjee</h1><p>Investment Professional</p><p>{text}, advising on buyouts.</p>"
        snapshots = {url: (10, "ok", zlib.compress(html.encode()))}
        sources = [Source("page", url, lead, 10)]
        self.assertEqual(history_events(contact, sources), [])
        with patch(
            "ai_orchestrator.banker_agent.research.history",
            return_value=({}, snapshots),
        ):
            complete_biographies(contact, sources, None)
        self.assertEqual(
            history_events(contact, sources),
            [
                {
                    "source": 1,
                    "employer": "DC Advisory",
                    "kind": "prior",
                    "start": "",
                    "end": "",
                    "quote": f"{lead} {text}",
                }
            ],
        )

    def test_duration_only_attributes_the_previous_employer(self):
        row = source(
            "Before Elm Capital, Ria Das spent 2.5 years at Oak Partners, advising clients in 2018 to 2020."
        )
        events = history_events(CONTACT, [row])
        self.assertEqual(
            [(e["employer"], e["start"], e["end"]) for e in events],
            [("Oak Partners", "", "")],
        )

    def test_duration_needs_an_explicit_subject_and_prior_role(self):
        for text in (
            "Ria Das. Before Oak, Mira Roy spent 4 years at Elm Capital.",
            "Ria Das. Before Oak, she spent 4 years advising Elm Capital.",
            "Ria Das. Before Oak, she spent 4 years at Elm Capital Partners.",
            "Ria Das. Before Elm Capital, she spent 4 years at Elm Capital Ltd.",
            "Ria Das. Before Elm Capital, she spent 4 years at Oak as a student.",
            "Ria Das. Before Elm Capital, she spent 4 years at Oak University.",
            "Ria Das. Before Oak, she spent 4 years. At Elm Capital she is a director.",
            "Ria Das. Mira Roy joined Oak. Before Oak, she spent 4 years at Elm Capital.",
        ):
            with self.subTest(text=text):
                self.assertEqual(history_events(CONTACT, [source(text)]), [])

    def test_multiple_employers_can_be_anchored_by_the_last_entry(self):
        row = source(
            "Ria Das previously worked with Oak Partners, Pine Bank and Elm Capital Ltd."
        )
        self.assertEqual(
            [e["employer"] for e in history_events(CONTACT, [row])],
            ["Oak Partners", "Pine Bank", "Elm Capital Ltd"],
        )


class TimelineTests(unittest.TestCase):
    def timeline(self, *lines):
        # All statements are evaluated as of the same mid-2025 capture.
        return history_events(
            CONTACT,
            [
                Source("page", "https://example.org/team", line, 1751328000)
                for line in lines
            ],
        )

    def test_months_belong_to_range_and_not_employer(self):
        for text, start, end in (
            (
                "Ria Das previously worked at Elm Capital June 2018 – October 2021",
                "June 2018",
                "October 2021",
            ),
            (
                "Ria Das - Senior Analyst at Elm Capital (Jun 2018–Oct 2021)",
                "Jun 2018",
                "Oct 2021",
            ),
            (
                "Ria Das worked at Elm Capital from Jan. 2018 through Sept. 2021",
                "Jan. 2018",
                "Sept. 2021",
            ),
            ("Ria Das was an Analyst at Elm Capital in 2018–2021", "2018", "2021"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    self.timeline(text + "."),
                    [
                        {
                            "source": 1,
                            "employer": "Elm Capital",
                            "quote": text,
                            "start": start,
                            "end": end,
                            "kind": "dated",
                        }
                    ],
                )

    def test_reject_open_or_invalid_periods(self):
        for dates in (
            "from December 2021 to February 2021",
            "from January 2018 to December 2025",
            "from January 2018 to December 2030",
            "from Januarius 2018 to Aug 2021",
            "from January 2018 to Octoberish 2021",
            "(Jan 2019 - Present)",
            "2019 – Current",
            "from 2019 to now",
            "from 2019 to 2020 - Present",
            "(2018 to 2019",
            "from 2019 to 2020-05",
        ):
            with self.subTest(dates=dates):
                self.assertEqual(
                    self.timeline("Ria Das previously worked at Elm Capital " + dates),
                    [],
                )

    def test_undated_jobs_do_not_replace_dated_spells(self):
        older = "Ria Das worked at Elm Capital from June 2014 to 2015."
        newer = "Ria Das worked at Elm Capital from 2019 to July 2020."
        undated = "Ria Das previously worked at Elm Capital."
        for first, last in ((undated, newer), (newer, undated)):
            events = self.timeline(first, older, older, last)
            self.assertEqual(
                [(e["start"], e["end"]) for e in events],
                [("June 2014", "2015"), ("2019", "July 2020")],
            )

    def test_exact_dates_only_on_named_job(self):
        for text in (
            "Ria Das - Partner at Elm Capital",
            "Ria Das - Partner at Elm Capital. Mira Roy worked here in 2019–2021.",
            "Ria Das worked at Elm Capital for a client from 2019 to 2021.",
            "Ria Das worked at Elm Capital, 2019 to 2021 fundraising data.",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.timeline(text), [])


class ProfileHistoryTests(unittest.TestCase):
    def test_strict_name_and_roles_not_in_related_profiles(self):
        for text in (
            GRAPHIC.replace("Ria Das", "Ria Das Kumar"),
            GRAPHIC.replace("Ria Das", "Mira Roy"),
            GRAPHIC.replace(
                "Experience:", "People you may know Mira Roy · Experience:"
            ),
            GRAPHIC.replace("Experience:", "Similar profiles Mira Roy · Experience:"),
            GRAPHIC.replace("Experience:", "Mira Roy · Experience:"),
            GRAPHIC.replace("Experience:", "A friend says Experience:"),
            GRAPHIC.replace("Experience:", "Education: MBA · Experience:"),
            GRAPHIC.replace("Elm Capital Mar", "Elm Capital Partners Mar"),
            GRAPHIC.replace("Mar 2018", "January 2021"),
            GRAPHIC + " – Present",
        ):
            with self.subTest(text=text):
                self.assertEqual(history_events(CONTACT, [source(text, PROFILE)]), [])

    def test_conflicting_profiles_do_not_erase_an_independent_public_event(self):
        other = PROFILE.rstrip("/") + "2"
        public = source("[Ex-Elm Capital] Ria Das")
        profiles = [source(GRAPHIC, PROFILE), source(GRAPHIC, other)]
        for rows in ([public, *profiles], [*profiles, public]):
            with self.subTest(public_first=rows[0] == public):
                self.assertEqual(
                    history_events(CONTACT, rows),
                    [
                        {
                            "employer": "Elm Capital",
                            "kind": "prior",
                            "quote": public.text,
                            "start": "",
                            "end": "",
                            "source": rows.index(public) + 1,
                        }
                    ],
                )

    def test_reassigned_profile_with_a_longer_name_is_not_a_duplicate(self):
        rows = [
            source(GRAPHIC, PROFILE),
            source("Ria Das Kumar - Director at Elm Capital", PROFILE),
        ]
        self.assertEqual(history_events(CONTACT, rows), [])

    def test_only_a_single_profile_can_attribute_another_employer(self):
        text = GRAPHIC.replace("Elm Capital", "Oak Bank")
        row = source(text, PROFILE)
        self.assertEqual(history_events(CONTACT, [row]), [])
        result = history_events(dict(CONTACT, profile=PROFILE), [row])
        self.assertEqual(
            [(e["employer"], e["source"]) for e in result], [("Oak Bank", 1)]
        )
