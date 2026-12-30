"""Reuse recent public team pages by exact URL. Never transfer a contact decision."""
import re
import sqlite3
from urllib.parse import urlsplit
import time
import zlib
from contextlib import closing

from .directory_browser import shell
from .directory_web import public_url

DIRECTORY = re.compile(r"/(?:our[-_])?(?:teams?|management|leadership|professionals|people|the_group|management-team|leadership-team)(?:\.html?|\.php)?/?$", re.I)


def team_archive(root, now=None):
    now = time.time() if now is None else now
    latest, renders = {}, {}
    for path in sorted(root.glob("**/research.sqlite3")):
        # No benchmark output or ongoing campaign may seed the public archive.
        if path.relative_to(root).parts[0].startswith(("benchmark-", "banker-campaign-", "unseen-upgrade-")):
            continue
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            for url, stamp, kind, state, payload in db.execute(
                    "SELECT lookup,stamp,kind,source,payload FROM snapshots "
                    "WHERE kind IN ('page','rendered','raw_shell') AND stamp BETWEEN ? AND ? ORDER BY stamp,rowid",
                    (now-7*86400, now)):
                if public_url(url) != url or not DIRECTORY.search(urlsplit(url).path):
                    continue
                if kind == "raw_shell":
                    renders[path,url] = (stamp, payload)
                elif kind == "rendered" and state == "ok" and (path,url) in renders:
                    start, raw = renders[path,url]
                    if 0 <= stamp-start <= 180:
                        renders[url,raw] = max((stamp,payload), renders.get((url,raw), (0,b"")))
                elif kind == "page" and stamp >= latest.get(url, (0,None))[0]:
                    latest[url] = stamp, payload if state == "ok" else None
    result = {}
    for url, (stamp, payload) in latest.items():
        if not payload:
            continue
        if shell(url, zlib.decompress(payload)):
            # Same application bundle only. A new shell, an error or a changed
            # page is not evidence that the old rendered team is still valid.
            if (url,payload) not in renders:
                continue
            stamp, payload = renders[url,payload]
        result[url] = stamp, payload
    return result
