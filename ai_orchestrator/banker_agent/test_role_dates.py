import unittest

from .evidence import Source
from .role_dates import timing


class TestTiming(unittest.TestCase):
    def read(self, suffix):
        quote = "Ria Das - Director at Elm Capital"
        claim = dict(title="Director", employer="Elm Capital", quote=quote)
        source = Source(
            "snippet", "https://example.com/profile", quote + " | " + suffix, 1798567097
        )
        return list(timing("Ria Das", claim, source))

    def test_undated_does_not_gain_year_from_page(self):
        for suffix in [
            "Profile 2026",
            "Copyright 2025. Enquire now",
            "Ria Das joined in 2025",
            "News. As of January 2030, Ria Das is Director at Elm Capital.",
            "As of April 2025, Ria Das is Director at Elm Capital Partners.",
            "As of April 2025, Dev Das is Director at Elm Capital.",
            "As of April 2025, Ria Das is Senior Director at Elm Capital.",
            "People also viewed Ria Das Work: 2020 - now Director @ Elm Capital",
            "LinkedIn Dev Roy Experience: Director Elm Capital Nov 2018 - Present",
        ]:
            with self.subTest(suffix=suffix):
                self.assertFalse(self.read(suffix))

    def test_distinguish_start_and_as_of(self):
        self.assertEqual(
            self.read("As of November 2026, Ria Das is Director at Elm Capital.")[0][
                "kind"
            ],
            "as_of",
        )
        self.assertEqual(
            self.read("Ria Das serves as Director at Elm Capital since April 2025.")[0][
                "kind"
            ],
            "since",
        )
        self.assertEqual(
            self.read("Ria Das Work: 2024 - now Director @ Elm Capital")[0]["kind"],
            "open_range",
        )
        self.assertEqual(
            self.read("Ria Das is currently Director at Elm Capital.")[0]["kind"],
            "claims_current",
        )

    def test_stale_duration_does_not_become_current(self):
        prefix = "LinkedIn Experience: Director Elm Capital Nov 2020 - Present "
        self.assertEqual(
            self.read(prefix + "4 years 1 month")[0]["kind"], "duration_mismatch"
        )
        self.assertEqual(self.read(prefix + "6 years 1 month")[0]["kind"], "open_range")

    def test_date_does_not_establish_division(self):
        from .role_dates import timing_field

        events = [
            dict(
                source=1,
                kind="as_of",
                title="Partner",
                date="May 2026",
                quote="As of May 2026, Ria Das is Partner at Elm Capital",
            )
        ]
        fields = dict(
            recency=dict(state="missing"),
            designation=dict(value="Partner and Head of Asia"),
        )
        self.assertEqual(timing_field(fields, events)["state"], "different_title_scope")
        fields["designation"]["value"] = "Partner"
        self.assertEqual(timing_field(fields, events)["state"], "as_of")
        fields["recency"]["state"] = "ended"
        self.assertEqual(timing_field(fields, events)["state"], "ended")

    def test_staff_date_requires_unique_entry_and_valid_capture(self):
        from .role_dates import staff_stamp

        quote = "Ria Das Partner"

        def stamp(text):
            return staff_stamp(
                Source("page", "https://example.com/team", text, 1798567097), quote
            )

        for text in (
            quote + " as of January 2027",
            quote + " as of 2026-12-31",
            quote + " as of 2025 through 2026",
            quote + " Other " + quote + " as of 2025",
            "Related profiles " + quote + " as of 2025",
            quote + " Dev Roy Partner as of November 2026",
        ):
            self.assertIsNone(stamp(text), text)
        self.assertEqual(stamp(quote + " (as of November 2026)")[1], "November 2026")
