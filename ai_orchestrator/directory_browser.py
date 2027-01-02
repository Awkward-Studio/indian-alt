"""Render sparse public pages offline, from a bounded set of same-origin files."""
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .directory_web import _resource_hop, public_url


def shell(url, body):
    if not url or public_url(url) != url or urlsplit(url).hostname.split(".")[-2:] == ["linkedin", "com"]:
        return False
    soup = BeautifulSoup(body, "html.parser")
    text = " ".join(soup.stripped_strings)
    if len(text) > 450 or re.search(r"access denied|captcha|verify you are human|sign in to|just a moment|unusual traffic", text, re.I):
        return False
    return bool(soup.find("script") and (re.search(r"enable javascript|javascript (?:is )?required", text, re.I)
                 or (len(text) < 150 and soup.select_one("#root, #app, #__next, app-root"))))


# Explicit public page dependencies only. Never forward arbitrary browser requests.
CONTENT = {"samvedanam.com": "https://web-api.samvedanam.com/api/content"}


def render(url, body, load=None):
    if not shell(url, body):
        return "not_shell", body
    load = load or (lambda link: _resource_hop(link, pdf=False, asset=True))
    soup = BeautifulSoup(body, "html.parser")
    assets = {}
    attempts = 0
    total = 0
    for tag in soup.select('script[src],link[rel~="stylesheet"][href]'):
        try:
            link = urljoin(url, tag.get("src") or tag["href"])
            if (public_url(link) != link or urlsplit(link).netloc != urlsplit(url).netloc
                    or link in assets or not link.lower().endswith((".js", ".mjs", ".css"))):
                continue
        except (ValueError, KeyError):
            continue
        if attempts >= 5:
            break
        attempts += 1
        state, raw = load(link)
        if state in ("403", "429"):
            return "asset_blocked", body
        if state != "ok":
            continue
        total += len(raw)
        if total > 6000000:
            break
        assets[link] = base64.b64encode(raw).decode()
    api = CONTENT.get(urlsplit(url).hostname)
    if api and attempts < 5:
        state, raw = _resource_hop(api, pdf=False, public_json=True)
        if state == "ok" and len(raw) + total <= 6000000:
            assets[api] = base64.b64encode(raw).decode()
    payload = dict(url=url, api=api, body=base64.b64encode(body).decode(), assets=assets)
    env = {"PATH":os.environ["PATH"], "PLAYWRIGHT_BROWSERS_PATH":os.getenv(
        "PLAYWRIGHT_BROWSERS_PATH", str(Path(sys.prefix)/"pw-browsers"))}
    try:
        proc = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("directory_render_worker.py"))],
                              input=json.dumps(payload).encode(), capture_output=True, env=env, timeout=18, check=True)
    except (OSError, subprocess.SubprocessError):
        return "browser_unavailable", body
    result = proc.stdout
    if not result or len(result) > 3000000:
        return "no_content", body
    visible = " ".join(BeautifulSoup(result, "html.parser").stripped_strings)
    if len(visible) < 40 or re.search(r"captcha|verify you are human|access denied|sign in to|enable javascript", visible, re.I):
        return "no_content", body
    return "rendered", result
