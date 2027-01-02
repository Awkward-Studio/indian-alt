"""Inspect named biographies on the pilot's reviewed employer domains only."""
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from contacts.services.profile_discovery import profile_url, words
from .banker_research import DOMAINS


def biography(url, name, firm):
    domain = DOMAINS[firm]
    u = urlsplit(url)
    slug = "-".join(words(name))
    directory = (domain, u.path) in {("fundtq.com", "/leadership/"), ("fundtq.com", "/our-leadership/"), ("o3capital.com", "/team")}
    if (u.scheme != "https" or u.netloc not in (domain, "www." + domain)
            or not re.fullmatch(r"/[A-Za-z0-9/_-]+", u.path)
            or (not directory and slug != u.path.strip("/").split("/")[-1].lower())):
        return None
    path = u.path
    if domain == "fundtq.com" and directory:
        path = "/our-leadership/"
    if domain == "avendus.com":
        path = path.replace("/india/leadership/", "/about/leadership/")
    source = f"https://{u.netloc}{path}"
    with requests.get(source, timeout=10, allow_redirects=False, stream=True) as response:
        result = dict(url=source, http=response.status_code)
        if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type", ""):
            return result
        body = bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body) > 3000000:
                result["error"] = "page_too_large"
                return result
        page = BeautifulSoup(bytes(body), "html.parser")
    for node in page.select("header, footer, nav, script, style, form, aside"):
        node.decompose()
    heading = next((h for h in page.select("h1,h2,h3,h4,h5") if words(h.get_text(" ", strip=True)) == words(name)), None)
    if heading is None and domain == "grantthornton.in" and page.title and words(page.title.text.split("|")[0]) == words(name):
        heading = next((h for h in page.select("span") if words(h.get_text(" ", strip=True)) == words(name)), None)
    if heading is None:
        return result
    result["named_heading"] = True
    result["profile_links"] = [] if directory else sorted({profile_url(a["href"]) for a in page.select("a[href]")} - {None})
    if domain == "grantthornton.in":
        return result
    if directory:
        # A team page contains multiple people. Stop at the edge of this card.
        card = heading.parent
        if len(card.select("h1,h2,h3,h4,h5")) == 1:
            text = card.get_text(" ", strip=True)
            if text.startswith(name) and 0 < len(text) <= 1200 and "@" not in text:
                result["preview"] = [text[len(name):].strip()[:650]]
        return result
    lines = []
    for value in heading.find_all_next(string=True):
        if directory and value.parent != heading and value.parent.name in ("h2", "h3", "h4", "h5"):
            break
        line = " ".join(value.strip().split())
        if not line or line == name or "@" in line or re.search(r"\d[\d ()+-]{6,}", line):
            continue
        lines.append(line[:230])
        if len(lines) == 5:
            break
    result["preview"] = lines
    return result


def inspect(records):
    for row in records:
        row["pages"] = []
        for evidence in row.get("evidence", []):
            try:
                page = biography(evidence["url"], row["name"], row["recorded_firm"])
            except requests.RequestException:
                page = dict(url=evidence["url"], error="request_failed")
            if page:
                row["pages"].append(page)
                time.sleep(1)
                break
    return records


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        rows = inspect(json.load(f))
    with open(os.open(sys.argv[2], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump(rows, f, indent=2)
