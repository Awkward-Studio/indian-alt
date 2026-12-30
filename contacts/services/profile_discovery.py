"""Transient public profile candidates. No LinkedIn login or CRM writes."""
import html
import re
import time
from urllib.parse import urlsplit

import requests
from .directory_store import ACTIVE, Store


def profile_url(raw):
    try:
        u = urlsplit(raw or "")
        host = (u.hostname or "").lower()
        if (u.scheme != "https" or not re.fullmatch(r"(?:www\.|[a-z]{2}\.)?linkedin\.com", host)
                or u.username is not None or u.port is not None):
            return None
        match = re.fullmatch(r"/in/([A-Za-z0-9_-]+)/?", u.path)
        if match:
            return "https://www.linkedin.com/in/" + match[1].lower() + "/"
    except ValueError:
        pass
    return None


def words(value):
    return re.findall(r"[^\W_]+", html.unescape(value).casefold())


def candidates(rows, name, firm):
    result = {}
    parts = words(name)
    if len(parts) < 2:
        return []
    for row in rows:
        link = profile_url(row.get("url"))
        title = row.get("title") or ""
        # Only accept the displayed name, never a mention in someone else's snippet.
        if link and words(re.split(r"\s+[-–—|]|[,|]", title)[0]) == parts:
            result[link] = dict(profile=link, firm_in_title=bool(firm) and
                                " ".join(words(firm)) in " ".join(words(title)))
    return list(result.values())


def search(query):
    return (ACTIVE.get() or Store("auto")).search(query)


# Public employer domains explicitly reviewed for the pilot.
EMPLOYERS = {"DC Advisory": "dcadvisory.com", "Avendus": "avendus.com",
             "Grant Thornton": "grantthornton.in", "FundTQ": "fundtq.com",
             "o3 Capital Global Advisory Pvt Ltd": "o3capital.com"}


def discover(contact):
    firm = contact.bank.name if contact.bank else ""
    domain = EMPLOYERS.get(firm)
    name = contact.name.strip()
    if not domain or not re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)+", name):
        return {"status": "manual_review"}
    rows = search(f'site:linkedin.com/in/ "{name}" "{firm.split(" Global")[0]}"')
    links = candidates(rows, name, firm)
    time.sleep(1.1)
    evidence = []
    for row in search(f'site:{domain} "{name}"'):
        u = urlsplit(row.get("url", ""))
        if u.scheme != "https" or u.netloc not in (domain, "www."+domain):
            continue
        text = " ".join(words((row.get("title") or "")+" "+(row.get("description") or "")))
        if " ".join(words(name)) in text:
            evidence.append(u._replace(query="", fragment="").geturl())
    existing = profile_url(contact.linkedin_url)
    status = "no_match" if not links else "review"
    if len(links) > 1 or (contact.linkedin_url and existing not in {x["profile"] for x in links}):
        status = "conflict"
    return {"status": status, "candidates": links, "employer_pages": list(dict.fromkeys(evidence))[:3]}


def employer_preview(contact, report):
    """Only one supported page layout. Never fetch arbitrary search result URLs."""
    if (report.get("status") != "review" or len(report["candidates"]) != 1
            or contact.bank.name != "Avendus"):
        return None
    from bs4 import BeautifulSoup
    slug = "-".join(words(contact.name))
    url = "https://www.avendus.com/about/leadership/" + slug
    legacy = "https://www.avendus.com/india/leadership/" + slug
    if not {url, legacy}.intersection(report["employer_pages"]):
        return None
    response = requests.get(url, timeout=10, allow_redirects=False)
    if response.status_code != 200:
        return None
    soup = BeautifulSoup(response.content, "html.parser")
    if not soup.title or words(soup.title.get_text()) != words(contact.name):
        return None
    profiles = {profile_url(a["href"]) for a in soup.select("a[href]")} - {None}
    if profiles != {report["candidates"][0]["profile"]}:
        return None
    titles = soup.select('[class*="LeaderInfo_position"]')
    if len(titles) != 1 or not titles[0].get_text(strip=True):
        return None
    return dict(source=url, profile=profiles.pop(), employer_title=titles[0].get_text(strip=True),
                current_title=contact.designation, status="review_only")
