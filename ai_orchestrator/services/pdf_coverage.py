"""Compare PDF text before and after extraction or cleanup without model calls."""
import re

import fitz

EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.\w+", re.UNICODE)


def loses_content(source, output):
    source, output = source.casefold(), output.casefold()
    if set(EMAIL.findall(source)) - set(EMAIL.findall(output)):
        return True
    words = set(re.findall(r"\w{4,}", source))
    return len(words) >= 12 and len(words.intersection(re.findall(r"\w{4,}", output))) < len(words) * 0.5


def check_pdf(content, result, offset=0):
    """Do not certify missing native pages, even if the OCR returned some text."""
    text = result.get("normalized_text") or result.get("raw_extracted_text") or ""
    raw = result.get("raw_extracted_text") or ""
    if raw and loses_content(raw, text):
        text = result["normalized_text"] = raw
        result["quality_flags"] = [*(result.get("quality_flags") or []), "pdf_raw_text_preserved"]
    metadata = result.get("render_metadata") or {}
    result["render_metadata"] = metadata
    with fitz.open(stream=content, filetype="pdf") as doc:
        missing = [offset + page.number + 1 for page in doc
                   if loses_content(page.get_text(), text)]
        metadata["pdf_pages_checked"] = len(doc)
    metadata["pdf_low_coverage_pages"] = missing
    if missing or metadata.get("pending_pages") or metadata.get("unreadable_pages"):
        result["quality_flags"] = sorted(set(result.get("quality_flags") or []) | {"pdf_incomplete"})
        if text and result.get("transcription_status") != "failed":
            result["transcription_status"] = "partial"
    return result


def preserve_pdf_segment(name, source, output):
    if name.lower().endswith((".pdf", ".pdf.json")) and loses_content(source, output):
        return source
    return output
