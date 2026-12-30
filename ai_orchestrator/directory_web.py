"""Bounded public HTTPS discovery for directory research."""
import ipaddress
import html
import re
import socket
from urllib.parse import urljoin, urlsplit

import urllib3

from contacts.services.profile_discovery import words

SUFFIXES = {"com", "in", "co.in", "org", "net", "co", "io", "capital", "com.au", "co.uk", "global"}
TEAM = re.compile(r"team|people|leadership|professionals|investment.bank|management|about.us|partners", re.I)


def brands(firm):
    parts = words(firm)
    full = "".join(parts)
    while parts and parts[-1] in {"pvt","private","limited","ltd","llp","inc","llc","plc"}:
        parts.pop()
    legal_name = "".join(parts)
    while parts and parts[-1] in {"pvt","private","limited","ltd","llp","inc","india","advisors","advisers","holdings"}:
        parts.pop()
    if not parts or parts == ["unknown"]:
        return set()
    values = {full, legal_name, "".join(parts)}
    if len(parts) == 1 and len(parts[0]) >= 5:
        values.add(parts[0]+"global")
    if len(parts) >= 3 and parts[-1]=="consulting":
        values.add(parts[0]+"consulting")
    if parts[-1] == "financial":
        values.add("".join(parts[:-1]) + "capital")
    return {s for s in values if len(s) >= 3}


def public_url(url):
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if (u.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", u.netloc)
            or not re.fullmatch(r"/(?:[a-zA-Z0-9_./~-]|%20)*", u.path or "/")
            or len(url) > 350 or ".." in url):
        return None
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}", u.netloc):
        return None
    return u._replace(query="", fragment="").geturl()


def candidate(url, firm, known=None):
    # Never make an HTTP request. Validate a new HTTPS URL against the
    # employer rules, then use the existing public-address and TLS checks.
    if isinstance(url, str) and url.startswith("http://"):
        url = "https://" + url[7:]
    safe = public_url(url)
    if not safe:
        return None
    u = urlsplit(safe)
    host = u.netloc.removeprefix("www.")
    label, _, suffix = host.partition(".")
    if known:
        if host != known:
            return None
    elif suffix not in SUFFIXES or label.replace("-", "") not in brands(firm):
        return None
    return u._replace(query="", fragment="").geturl()


def read_public(url):
    return read_resource(url, pdf=False)


def read_resource(url, *, pdf):
    """Revalidate each HTTPS hop. Keep employer evidence on its original host."""
    seen = set()
    for _ in range(3):
        if url in seen:
            return "redirect_loop", b""
        seen.add(url)
        status, body = _resource_hop(url, pdf=pdf)
        if status != "redirect":
            return status, body
        try:
            target = urljoin(url, body)
            if not public_url(target) or public_url(target) != target or urlsplit(target).hostname != urlsplit(url).hostname:
                return "redirect_blocked", b""
        except ValueError:
            return "redirect_blocked", b""
        url = target
    return "redirect_limit", b""


def _resource_hop(url, *, pdf, asset=False, public_json=False):
    if not public_url(url) or public_url(url) != url:
        return "invalid_url", b""
    u = urlsplit(url)
    if u.hostname == "linkedin.com" or u.hostname.endswith(".linkedin.com"):
        return "profile_search_only", b""
    try:
        addresses = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            return "blocked_address", b""
        ip = min(ips, key=lambda i: i.version)
        with urllib3.HTTPSConnectionPool(str(ip), port=443, server_hostname=u.hostname,
                assert_hostname=u.hostname, cert_reqs="CERT_REQUIRED") as pool:
            with pool.urlopen("GET", u.path or "/", headers={"Host": u.hostname, "Accept-Encoding": "identity"},
                    redirect=False, retries=False, preload_content=False,
                    timeout=urllib3.Timeout(connect=4, read=8)) as r:
                if r.status in (301, 302, 303, 307, 308):
                    return "redirect", r.headers.get("Location", "")
                if r.status != 200:
                    return str(r.status), b""
                mime = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if public_json and mime != "application/json":
                    return "not_json", b""
                if asset and mime not in ("application/javascript", "text/javascript", "application/x-javascript", "text/css"):
                    return "not_asset", b""
                if pdf and mime not in ("application/pdf", "application/octet-stream"):
                    return "not_pdf", b""
                if not public_json and not asset and not pdf and mime not in ("text/html", "application/xhtml+xml", "text/plain"):
                    return "not_html", b""
                if r.headers.get("Content-Encoding", "identity") != "identity":
                    return "encoded", b""
                limit = 10_000_000 if pdf else 3_000_000
                data = r.read(limit+1, decode_content=False)
                if len(data) > limit:
                    return "too_large", b""
                if pdf and not data.startswith(b"%PDF-"):
                    return "not_pdf", b""
                if mime == "text/plain":
                    data = ("<p>" + html.escape(data.decode("utf-8", "replace")) + "</p>").encode()
                return "ok", data
    except (OSError, ValueError, urllib3.exceptions.HTTPError):
        return "request_failed", b""


def rank(url, name):
    path = urlsplit(url).path
    if re.search(r"/(?:thought-leadership|insights|press|news|events|careers|blog|articles)(?:/|$)", path, re.I):
        return 3
    if re.fullmatch(r"/(?:about|about-us|who-we-are|our-team|team|people|leadership)/?", path, re.I):
        return 1
    if re.search(r"(?<![a-z0-9])" + re.escape("-".join(words(name))) + r"(?![a-z0-9])", path.lower()):
        return 0
    if re.search(r"/(?:team(?:-members)?|people|partners|management-team|leadership)/[^/]+", path, re.I):
        return 3
    if re.search(r"/(?:careers|news|jobs|events)(?:/|-)", path, re.I):
        return 3
    if re.search(r"/(?:the[-_])?group(?:\.php|\.html?)?/?$", path, re.I):
        return 1
    if TEAM.search(path):
        return 1
    return 2 if path in ("", "/") else 3


def priority(url, name, indexed, hints):
    """Prefer an exact biography, then useful directories before generic landing pages."""
    path = urlsplit(url).path.lower()
    order = rank(url, name)
    if order == 1:
        order = 1 if re.search(r"team|people|professionals|leadership", path) else 2
    elif order >= 2:
        order += 1
    return min(order, hints.get(url, 5)), url not in indexed, len(url), url


def follow(soup, url, name, hints=None):
    for link in soup.select("a[href]"):
        try:
            dest = urljoin(url, link["href"])
        except ValueError:
            continue
        safe = candidate(dest, "", urlsplit(url).hostname.removeprefix("www."))
        if not safe or re.search(r"/(?:blog|news|thought-leadership|careers|events|press)(?:/|$)",
                                 urlsplit(safe).path, re.I):
            continue
        label = " ".join(words(link.get_text(" ") or link.get("aria-label", "")))
        if label == " ".join(words(name)):
            score = 0
        elif label in {"team", "our team", "meet the team", "our people", "leadership",
                       "meet our team", "management team", "professionals", "the group", "our group"}:
            score = 1
        elif label in {"investment banking", "about", "about us", "who we are"}:
            score = 2
        elif rank(safe, name) < 2:
            score = 4
        else:
            continue
        if hints is not None:
            hints[safe] = min(score, hints.get(safe, 5))
        yield safe
