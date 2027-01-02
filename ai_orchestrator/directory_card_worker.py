"""Read short, column-aligned professional cards in an isolated PDF process."""

import base64
import json
import resource
import sys


def logo_above(page, mid, top, height, tolerance):
    """Only a single fully aligned image directly above a movement card."""
    import pymupdf
    matches = []
    for image in page.get_image_info():
        box = pymupdf.Rect(image["bbox"])
        if (0 <= top - box.y1 <= 3 * height and abs((box.x0 + box.x1)/2 - mid) < tolerance
                and height <= box.height <= 6 * height and box.width <= 2.7 * tolerance
                and box.width >= box.height and not box.is_empty):
            matches.append(box)
    if len(matches)!=1:
        return None
    box=matches[0]
    scale=min(4,512/box.width)
    return base64.b64encode(page.get_pixmap(clip=box, matrix=pymupdf.Matrix(scale,scale)).tobytes("png")).decode()


def main():
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    import pymupdf

    data = sys.stdin.buffer.read(10_000_001)
    if not data.startswith(b"%PDF-") or len(data) > 10_000_000:
        return
    name = sys.argv[1].casefold()
    cards = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for index in range(min(len(doc), 150)):
            page = doc[index]
            lines = []
            for block in page.get_text("dict", flags=0)["blocks"]:
                for line in block.get("lines", []):
                    text = " ".join(
                        "".join(span["text"] for span in line["spans"]).split()
                    )
                    x, y, x2, y2 = line["bbox"]
                    lines.append(((x + x2) / 2, y, y2, text))
            for mid, y, bottom, text in lines:
                if text.casefold() != name:
                    continue
                height = max(1, bottom - y)
                nearby = [
                    abs(x - mid)
                    for x, t, _, _ in lines
                    if abs(t - y) < height / 2 and abs(x - mid) > height
                ]
                tolerance = min(
                    page.rect.width * 0.06, min(nearby, default=page.rect.width) * 0.3
                )
                parts = [text]
                for x, t, end, value in sorted(lines, key=lambda s: s[1]):
                    if t < y + height * 0.6 or abs(x - mid) > tolerance:
                        continue
                    if (
                        t - bottom > height * 1.7
                        or t - y > height * 6
                        or "@" in value
                        or len(parts) >= 5
                    ):
                        break
                    parts.append(value)
                    bottom = end
                if len(parts) > 1:
                    card={"page": index + 1, "text": " ".join(parts)[:500]}
                    if "--logo" in sys.argv[2:] and len(cards)<3 and any("[ex-" in part.casefold() for part in parts):
                        logo=logo_above(page,mid,y,height,tolerance)
                        if logo:
                            card["logo_png"]=logo
                    cards.append(card)
    print(json.dumps(cards[:20]))


if __name__ == "__main__":
    main()
