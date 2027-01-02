"""Review-only enrichment of locally saved source material."""
import hashlib
import json
import re
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

from .directory_employers import branded, signature, known_domain
from .directory_evidence import scoped_card
from .directory_identity import title_level
from .directory_web import candidate

VISION="qwen3-vl:4b"


def logo_text(image, root, allow_inference):
    key=hashlib.sha256((VISION+"-v1-"+image).encode()).hexdigest()
    path=root/("logo-"+key+".json")
    if path.exists():
        return json.loads(path.read_text())
    if not allow_inference:
        return None
    try:
        response = requests.post(
            "http://127.0.0.1:11434/api/generate",
            json={
                "model": VISION, "stream": False, "think": False, "keep_alive": 0,
                "images": [image],
                "prompt": "Read this logo. Return only the visible brand name as plain text. If unreadable return UNKNOWN.",
                "options": {"temperature": 0, "num_predict": 128, "num_ctx": 4096},
            },
            timeout=180,
            allow_redirects=False,
        )
        response.raise_for_status()
        text = " ".join(response.json()["response"].split())
    except (requests.RequestException, ValueError, KeyError, AttributeError, TypeError):
        return None
    if not text or text.upper() == "UNKNOWN":
        return None
    value=text if re.fullmatch(r"[\w &.\-]{2,64}",text) else None
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)
    return value


def snapshots(paths, kind, urls=None):
    for path in paths:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            sql = "SELECT lookup,stamp,payload FROM snapshots WHERE kind=? AND source='ok'"
            if urls is None:
                yield from db.execute(sql + " ORDER BY stamp DESC", (kind,))
            else:
                for start in range(0, len(urls), 500):
                    batch = urls[start:start+500]
                    placeholders = ",".join("?" for _ in batch)
                    yield from db.execute(sql + f" AND lookup IN ({placeholders}) ORDER BY stamp DESC",
                                          (kind, *batch))


def history_paths(root):
    """Exclude offline experiments from directory evidence."""
    return sorted(path for path in root.glob("**/research.sqlite3")
                  if not any(part.startswith("benchmark-") for part in path.relative_to(root).parts))


def compare(reports, paths):
    from .directory_brave_enrichment import reconcile

    for report in reports:
        report["saved_titles"] = []
        report["saved_profiles"] = []
    seen = {}
    urls = None
    if all("visited" in r for r in reports):
        urls = sorted({u for r in reports for u in r["visited"]})
    for url, stamp, data in snapshots(paths, "page", urls):
        soup = None
        for report in reports:
            if "visited" in report and url not in report["visited"]:
                continue
            contact = report["contact"]
            firm = contact["firm"]
            if not candidate(url, firm, known_domain(firm)):
                continue
            if soup is None:
                soup = BeautifulSoup(zlib.decompress(data), "html.parser")
            if not branded(firm, url, signature(soup)):
                continue
            title, _, profiles = scoped_card(soup, contact["name"])
            captured = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
            for profile in profiles:
                profile_key = ("profile", contact["id"], url, profile)
                if profile_key in seen:
                    previous = seen[profile_key]
                    previous["captured"] = max(previous["captured"], captured)
                else:
                    record = dict(profile=profile, source=url, captured=captured)
                    seen[profile_key] = record
                    report["saved_profiles"].append(record)
            level = title_level(title) if title else None
            key = (contact["id"], url, title)
            if not level:
                continue
            if key in seen:
                seen[key]["captured"] = max(seen[key]["captured"], captured)
                continue
            row = dict(url=url, level=level, text=title, captured=captured)
            seen[key] = row
            report["saved_titles"].append(row)
    for report in reports:
        report["resolution"] = reconcile(
            [dict(row) for row in report["role_evidence"] + report["saved_titles"]],
            report["resolution"]["hold"],
        )
        if len(report["resolution"]["levels"]) > 1:
            report["selected"]["title_conflict"] = True
        if report["resolution"]["hold"]:
            report["selected"].get("grounded", {}).pop("title", None)


def replay(root, allow_inference=False, *, ten=False):
    from .directory_brave_enrichment import cards

    source = root / ("brave-ten-v11" if ten else "brave-five-v9")
    out = root / ("history-ten-v11" if ten else "history-v10")
    out.mkdir(mode=0o700, exist_ok=True)
    reports = json.loads((source / "review.json").read_text())
    compare(reports, history_paths(root))
    for url, _, data in snapshots([source / "research.sqlite3"], "pdf"):
        for report in reports:
            for item in report["pdf_cards"]:
                if item["url"] != url or "logo_review" in item:
                    continue
                for card in cards(zlib.decompress(data), report["contact"]["name"], logos=True):
                    if card.get("logo_png") and (card["page"],card["text"]) == (item["page"],item["text"]):
                        item["logo_review"] = logo_text(card["logo_png"], out, allow_inference)
                        break
    tmp = out / "review.tmp"
    tmp.write_text(json.dumps(reports, indent=2))
    tmp.replace(out / "review.json")
    for r in reports:
        print(r["contact"]["name"], r["resolution"], [x["text"] for x in r["saved_titles"]], [x.get("logo_review") for x in r["pdf_cards"]])


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument("--local-vision", action="store_true")
    parser.add_argument("--ten", action="store_true")
    args = parser.parse_args()
    replay(Path("private_directory_sync"), args.local_vision, ten=args.ten)
