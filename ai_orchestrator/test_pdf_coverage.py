import unittest

import fitz

from .services.pdf_coverage import check_pdf, preserve_pdf_segment


class PdfCoverageTests(unittest.TestCase):
    def setUp(self):
        self.cover = "Example Capital\nAlex Smith (alex@example.com)\nJo Lee (jo@example.com)"
        self.overview = "Industry outlook shows growth across many international markets including industrial components and vehicles"
        self.last = "Financial snapshot"
        with fitz.open() as doc:
            for text in (self.cover, self.overview, self.last):
                doc.new_page().insert_text((10, 40), text, fontsize=8)
            self.pdf = doc.tobytes()

    def test_last_page_only_is_partial(self):
        data = check_pdf(self.pdf, {"normalized_text": self.last, "transcription_status": "complete"})
        self.assertEqual(data["render_metadata"]["pdf_low_coverage_pages"], [1, 2])
        self.assertEqual(data["transcription_status"], "partial")

    def test_repeat_preserves_both_contacts(self):
        source = "\n".join([self.cover, self.overview, self.last])
        data = {"raw_extracted_text": source, "normalized_text": self.last}
        for _ in range(2):
            check_pdf(self.pdf, data)
            self.assertEqual(data["normalized_text"], source)
            self.assertEqual(data["render_metadata"]["pdf_low_coverage_pages"], [])
            self.assertEqual(preserve_pdf_segment("x.pdf.json", source, self.last), source)

    def test_shared_signature_and_unattributed_text_stay_unassigned(self):
        for source in ("Alex or Jo (team@example.com)", "Financial snapshot"):
            self.assertEqual(preserve_pdf_segment("x.pdf", source, source), source)
