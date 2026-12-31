"""Read a bounded PDF in a short-lived process. No external references or OCR."""
import json
import sys


def main():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_AS, (768*1024**2, 768*1024**2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    buf = sys.stdin.buffer.read(10_000_001)
    if not buf.startswith(b"%PDF-") or len(buf)>10_000_000:
        raise ValueError("invalid PDF")
    with pymupdf.open(stream=buf, filetype="pdf") as doc:
        if doc.needs_pass:
            print(json.dumps(dict(status="encrypted", pages=[], metadata={}, xmp_xml="")))
            return
        meta = doc.metadata or {}
        try:
            xmp_xml = (doc.get_xml_metadata() or "")[:32768]
        except Exception:
            xmp_xml = ""
        pages = []
        left = 2_000_000
        for page in doc:
            if len(pages) >= 150 or left <= 0:
                break
            # Rejoin words split at a line break before matching names and firms.
            text = page.get_text("text", sort=True, flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_DEHYPHENATE)[:left]
            pages.append(text)
            left -= len(text)
        status = "ok" if any(s.strip() for s in pages) else "no_text"
        if len(pages) < len(doc) or left == 0:
            status = "partial"
        print(json.dumps(dict(
            status=status,
            pages=pages,
            total=len(doc),
            metadata={
                "creationDate": meta.get("creationDate") or "",
                "modDate": meta.get("modDate") or "",
                "title": meta.get("title") or "",
                "author": meta.get("author") or "",
                "subject": meta.get("subject") or "",
                "producer": meta.get("producer") or "",
            },
            xmp_xml=xmp_xml,
        )))


if __name__ == "__main__":
    main()
