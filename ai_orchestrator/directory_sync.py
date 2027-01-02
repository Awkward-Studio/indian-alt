"""Operator-only hosted directory research. No changes to the CRM."""
import argparse
import fcntl
import json
import os
import re
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

from contacts.services.directory_store import ACTIVE, Store, MissingSnapshot
from contacts.services.profile_discovery import profile_url, search
from .banker_pages import biography
from .banker_research import DOMAINS, api, build_agents, research, resident, review
from .directory_sources import source_queries, ranked_sources
from .directory_web import candidate
from .directory_economy import missing, restrict, verified_profile
from .directory_employers import canonical, known_domain, search_firm
from contacts.services.education_evidence import education_hold
from .directory_evidence import change_leads, collect, extract, reset_page_cache
from .directory_extraction import MODEL, gemma
from .directory_export import export

ROOT = Path(__file__).resolve().parents[1] / "private_directory_sync"
SQL = """BEGIN READ ONLY;
SELECT json_build_object('id',c.id,'name',c.name,'type',c.contact_type,
'firm',b.name,'profile',c.linkedin_url)
FROM contact c LEFT JOIN bank b ON c.bank_id=b.id ORDER BY c.id;
SELECT count(*) FROM contact;
ROLLBACK;"""


def directory(sample=None):
    import shlex
    sql = SQL.replace("BEGIN READ ONLY", "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    if sample is not None:
        if not 10 <= sample <= 20:
            raise ValueError("Pilot size must be 10 to 20")
        sql = f"""BEGIN READ ONLY;
        WITH ranked AS (
          SELECT c.id,c.name,c.contact_type AS type,b.name AS firm,c.linkedin_url AS profile,
          row_number() OVER (PARTITION BY b.name ORDER BY c.id DESC) AS pos
          FROM contact c JOIN bank b ON c.bank_id=b.id
          WHERE c.contact_type='BANKER' AND c.name ~ '^[A-Za-z]+( [A-Za-z]+)+$'
          AND c.name !~* '(project|contact|team|unknown|office|info|test|dummy|banker|admin|support|limited|pvt|llp)'
          AND b.name IN ('Avendus','DC Advisory','Grant Thornton','FundTQ','O3 Capital')
        ) SELECT row_to_json(ranked) FROM ranked ORDER BY pos,firm LIMIT {sample};
        SELECT {sample}; ROLLBACK;"""
    cmd = 'psql -X -qAt -P pager=off -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c ' + shlex.quote(sql)
    result = subprocess.run(["railway", "ssh", "-e", "production", "-s", "pgvector", cmd],
                            capture_output=True, text=True, timeout=90, check=True)
    lines = result.stdout.splitlines()
    rows = [json.loads(line) for line in lines if line.startswith("{")]
    if not rows or len(rows) != int(lines[-1]) or len({r["id"] for r in rows}) != len(rows):
        raise RuntimeError("Incomplete directory snapshot")
    for row in rows:
        for field in ("name", "firm"):
            row[field] = " ".join((row[field] or "").split())
        row["profile"] = profile_url(row["profile"])
    return rows


def eligible(row):
    name = row["name"]
    return (not re.search(r"(?i)\b(?:not identified|securities|promoter|partners|alternatives)\b", name)
            and name.casefold() != "morgan stanley" and len(name) <= 80 and bool(re.fullmatch(r"[^\W\d_]+(?:[.'’-][^\W\d_]+)*"
            r"(?: [^\W\d_]+(?:[.'’-][^\W\d_]+)*){1,4}", name))
            and not re.search(r"\b(project|contact|team|unknown|office|info|test|dummy|banker|admin|support|limited|pvt|llp)\b", name, re.I))


def public_firm(row):
    firm = row["firm"]
    if re.fullmatch(r"[\w &.,'()-]{2,90}", firm) and firm.lower() not in ("not identified", "unknown", "na"):
        return firm
    return ""


def directory_queries(name, firm, plan):
    target = f'"{name}"' + (f' "{firm}"' if firm else "")
    second = f'site:{DOMAINS[firm]} {target}' if firm in DOMAINS else target + " professional biography"
    return [target, second, f"site:linkedin.com/in/ {target}",
            f'{target} designation appointment partner director',
            f'{target} education university degree MBA qualifications']


def recovery(rows, name, firm, result):
    """Prioritize employer pages, keep near spellings outside extracted evidence."""
    domain = DOMAINS.get(firm)
    if not domain:
        return
    expected = name.lower().split()
    for row in rows:
        u = urlsplit(row.get("url", ""))
        if u.scheme != "https" or u.netloc not in (domain, "www." + domain):
            continue
        parts = u.path.strip("/").lower().split("/")
        if len(parts) < 2 or parts[-2] not in ("team", "leadership", "meet-our-people"):
            continue
        tokens = parts[-1].split("-")
        if tokens[:-1] != expected[:-1] or len(expected[-1]) < 5:
            continue
        a, b = sorted([tokens[-1], expected[-1]], key=len)
        if (len(b) == len(a) + 1 and any(b[:i] + b[i+1:] == a for i in range(len(b)))) or (
                len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1):
            result["possible_spelling"] = dict(name=" ".join(tokens).title(),
                                              url=u._replace(query="", fragment="").geturl())
    directory = {"FundTQ": "https://fundtq.com/our-leadership/",
                 "O3 Capital": "https://www.o3capital.com/team"}.get(firm)
    if directory and not result.get("directory_checked"):
        rows.insert(0, {"url": directory})
        result["directory_checked"] = True
    rows.sort(key=lambda r: urlsplit(r.get("url", "")).hostname not in (domain, "www." + domain))


class Budget:
    def __init__(self, maximum, store=None):
        self.store = store
        self.remaining = maximum
        self.used = 0
        self._results = {}

    def lookup(self, query):
        if query in self._results:
            return list(self._results[query])
        if self.store is not None:
            try:
                return self.store.search(query)
            finally:
                self.used = self.store.calls
                self.remaining = self.store.remaining
        if self.remaining <= 0:
            raise RuntimeError("Search budget exhausted")
        self.remaining -= 1
        self.used += 1
        rows = search(query)
        if len(self._results) >= 128:
            self._results.pop(next(iter(self._results)))
        self._results[query] = rows
        return rows


def assess(row, data):
    """Count employer-supported candidates, never infer identity from a name alone."""
    firm = public_firm(row)
    page = data.get("page", {})
    official = page.get("url") if page.get("named_heading") else None
    evidence = data.get("evidence", [])
    for source in evidence:
        employers = source["candidate_fields"].get("employer", [])
        matched = bool(firm) and any(re.search(r"(?<!\w)" + re.escape(firm) + r"(?!\w)", v, re.I)
                                     for v in employers)
        source["firm_support"] = ("employer_page" if source["url"] == official else
                                  "recorded_profile" if source["url"] == row.get("profile") else
                                  "employer_mention" if matched else "unconfirmed")
    supported = any(e["firm_support"] != "unconfirmed" and e["candidate_fields"] for e in evidence)
    data["supported_candidate"] = bool(supported or official) and data["status"] not in ("error", "profile_conflict")
    if not data["supported_candidate"] and data["status"] == "review":
        data["status"] = "identity_unconfirmed"
    return data


def team_query(company, kind):
    if kind != "BANKER":
        return f'"{company}" leadership team'
    brand = re.sub(r"(?i)\s+(?:financial holdings|advisors|private|limited|llp|india)\b.*$", "", company)
    return f'"{brand}" investment banking team leadership'


def choose_query(row, firm, bundle, sent):
    """Select one unused question from the fields still missing."""
    name = row["name"]
    title = bundle["fields"]["title"]
    education = {u: text for u, text in bundle["fields"]["education"].items()
                 if not education_hold(text)}
    if bundle["conflict"]:
        return None, "identity conflict"
    identity = bundle.get("identity", {})
    if row["type"] == "BANKER" and identity:
        if bundle.get("linkedin", {}).get("ambiguous"):
            return None, "identity conflict"
        domain = known_domain(firm)
        employer_titles = [url for url in title if candidate(url, firm, domain)]
        if (employer_titles and "employer" not in missing(bundle, firm)
                and not bundle.get("title_conflict")):
            return None, "current role supported"
        if employer_titles:
            domain = urlsplit(employer_titles[0]).hostname.removeprefix("www.")
        base = f'"{name}" "{search_firm(firm)}"'
        menu = restrict(base, bundle, [{"query": q} for q in sent], name=name, firm=firm,
                        domain=domain)
        return next(((query, action) for action, query in menu.items()), (None, "plan exhausted"))
    previous = f'"{name}" "previously" "{firm}" appointment'
    if row["type"] == "BANKER":
        previous += " investment banking"
    target = f'"{name}" "{firm}"'
    options = []
    source = source_queries(name, firm)
    profiles = bundle.get("linkedin", {})
    if "linkedin" in bundle and source["linkedin"] not in sent:
        options.append((source["linkedin"], "LinkedIn profile"))
    options.append((previous, "employment history"))
    if not education and bundle["fields"]["education"]:
        options.append((f'{target} "holds" OR "earned" OR "qualified" degree MBA',
                        "confirm qualification"))
    if title and education and previous in sent:
        return None, "both fields supported"
    if not title and not education:
        options.append((target + " leadership team", "employer directory"))
    if "linkedin" in bundle and not profiles.get("candidate"):
        options.append((source["profile variant"], "LinkedIn with employer"))
    if not education and "linkedin" in bundle:
        options.append((source["conference"], "speaker biography"))
    if not title and "linkedin" in bundle:
        options.append((source["transaction"], "transaction announcement"))
    if "linkedin" in bundle:
        options.append((source["document"], "PDF and filing"))
    if not title:
        domain = known_domain(firm)
        if education:
            domain = urlsplit(next(iter(education))).hostname
        q = f'site:{domain} {target}' if domain else f'{target} designation appointment director'
        options.append((q, "missing title"))
    if not education:
        options.append((f'{target} education university degree MBA qualifications', "missing education"))
    options.append((target, "identity cross-check"))
    return next(((q, reason) for q, reason in options if q not in sent), (None, "plan exhausted"))


def enrich(row, agents, budget, depth=3, *, select=False):
    firm = public_firm(row)
    discovered = set()
    hits = []
    leads = []
    store = ACTIVE.get()
    start = len(store.events) if store else 0

    def lookup(query):
        rows = budget.lookup(query)
        hits.extend(rows)
        rows = ranked_sources(row["name"], firm, rows)
        if select and '"previously"' in query:
            leads.extend(change_leads(row["name"], firm, rows))
        discovered.update(r.get("url", "").split("?")[0] for r in rows)
        return rows

    def build(name, company, plan):
        queries = directory_queries(name, company, plan)
        if select and depth >= 4 and company:
            if company not in DOMAINS:
                queries[1] = (f'"{name}" "{search_firm(company)}" investment banking team leadership'
                              if row["type"] == "BANKER" else team_query(company, row["type"]))
            # A search tied to the old employer alone cannot find a move.
            queries[3] = f'"{name}" "previously" "{company}" appointment investment banking'
            if row["type"] != "BANKER":
                queries[3] = f'"{name}" "previously" "{company}" appointment'
        if adaptive:
            return [""] * depth  # next_query supplies the actual queries one by one
        if store:
            queries = [queries[2], queries[0], queries[1], *queries[3:]]
        return queries[:depth]

    decisions = []
    adaptive = bool(store and select and firm and depth >= 2)

    anchor = row.get("profile")

    def next_query(sent, default):
        nonlocal anchor
        if not sent:
            query, reason = source_queries(row["name"],firm)["linkedin"], "LinkedIn profile"
        else:
            bundle = collect(row["name"], firm, discovered, anchor, primary_only=True, hits=hits)
            anchor = verified_profile(bundle) or anchor
            query, reason = choose_query(row, firm, bundle, sent)
        if query and store.mode != "offline" and not store.get("search", query, 604800):
            if store.remaining <= 0:
                query, reason = None, "budget exhausted"
            elif store.delay("blocked"):
                query, reason = None, "search cooldown"
        decisions.append(dict(query=query, reason=reason))
        return query

    item = research(row["name"], firm, *agents, query_builder=build, lookup=lookup,
                    fallback=recovery, next_query=next_query if adaptive else None,
                    direct=biography if firm in DOMAINS and not select and not store else None)
    data = review(item)
    data["query_decisions"] = decisions
    data["search_incomplete"] = any(d["reason"] in {"budget exhausted", "search cooldown"} for d in decisions)
    data["discovered_urls"] = sorted(discovered)
    data["raw_hit_count"] = len(hits)
    if store:
        data["search_trace"] = store.events[start:]
    if data.get("possible_spelling") and not data["evidence"]:
        data["status"] = "spelling_review"
    links = {e["url"] for e in data["evidence"] if profile_url(e["url"])}
    official = set(data.get("page", {}).get("profile_links", []))
    data["profile_corroborated"] = len(official) == 1 and bool(official & links)
    if row["profile"] and (official or links) and row["profile"] not in (official or links):
        data["status"] = "profile_conflict"
    elif not firm and data["status"] == "review":
        data["status"] = "missing_firm"
    assess(row, data)
    if select:
        bundle = collect(row["name"], firm, discovered, anchor, hits=hits)
        data["selected"] = bundle
        identity = bundle.get("identity", {})
        data["identity_verified"] = identity.get("verified", False) and data["status"] != "profile_conflict"
        data["profile_corroborated"] = data["identity_verified"]
        data["search_status"] = data["status"]
        if bundle["conflict"]:
            data["status"] = "profile_conflict"
        elif data["status"] != "profile_conflict":
            extract(data, bundle, gemma)
        if store:
            stamps = [store.page_stamps[f["url"]] for f in bundle.get("grounded", {}).values()
                      if f["url"] in store.page_stamps]
            if stamps:
                bundle["observed_at"] = datetime.fromtimestamp(min(stamps), timezone.utc).isoformat()
        if leads:
            bundle["change_leads"] = leads
            bundle.get("grounded", {}).pop("title", None)
            if data["status"] != "profile_conflict":
                data["status"] = "employer_change_review"
        data["supported_candidate"] = bool(bundle.get("grounded"))
        if data["supported_candidate"] and data["status"] in (
            "identity_unconfirmed", "no_matching_source", "no_supported_claims"
        ):
            data["status"] = "source_evidence_review"
    return data


def save(path, records):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as f:
        json.dump(list(records.values()), f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def run(rows, path, limit, budget, retry, *, deep=False):
    token = ACTIVE.set(budget.store)
    try:
        return _run(rows, path, limit, budget, retry, deep=deep)
    finally:
        ACTIVE.reset(token)


def _run(rows, path, limit, budget, retry, *, deep):
    reset_page_cache()
    pipeline = ("selected-v8" if deep else "basic-v2") + ("-"+budget.store.mode if budget.store else "")
    previous = {r["contact"]["id"]: r for r in json.loads(path.read_text())} if path.exists() else {}
    records = {}
    for row in rows:
        old = previous.get(row["id"], {})
        if old.get("pipeline") == pipeline and not old.get("search_incomplete") and eligible(row) and old.get("contact") == row and not (retry and old["status"] == "error"):
            records[row["id"]] = old
        else:
            records[row["id"]] = dict(contact=row, pipeline=pipeline, status="pending" if eligible(row) else "invalid_name")
    save(path, records)
    agents = None
    done = 0
    try:
        for record in records.values():
            if record["status"] != "pending":
                continue
            if done >= limit or (not budget.store and budget.remaining < 2) or (budget.store and budget.store.mode != "offline" and budget.store.remaining <= 0):
                break
            if agents is None:
                if resident():
                    raise RuntimeError("Ollama must be idle")
                agents = build_agents(MODEL)
            try:
                left = min(limit - done, sum(r["status"] == "pending" for r in records.values()))
                depth = min(5, budget.remaining) if deep else (3 if budget.remaining > 2 * left else 2)
                if budget.store:
                    depth = 9 if deep else 3
                data = enrich(record["contact"], agents, budget, depth, select=deep)
            except MissingSnapshot:
                data = dict(status="cache_miss")
            except (requests.RequestException, RuntimeError) as exc:
                if budget.store:
                    record["stop_reason"] = str(exc)[:120] if isinstance(exc, RuntimeError) else type(exc).__name__
                    save(path, records)
                # Leave this contact pending. Stop on provider errors or throttling.
                raise SystemExit(f"Provider stopped ({type(exc).__name__}). Resume later.") from None
            except Exception as exc:
                data = dict(status="error", error=type(exc).__name__)
            record.pop("stop_reason", None)
            record.update(data, checked_at=datetime.now(timezone.utc).isoformat(), model=MODEL)
            save(path, records)
            done += 1
            print(done, record["status"], "queries", budget.used, flush=True)
            if record["status"] == "error" or record.get("search_incomplete"):
                break
    finally:
        if agents and any(m["name"] == MODEL for m in resident()):
            api("generate", model=MODEL, keep_alive=0, stream=False)
            for _ in range(60):
                if not any(m["name"] == MODEL for m in resident()):
                    break
                time.sleep(.5)
            else:
                raise RuntimeError("Model unload timeout")
    if deep and not (budget.store and budget.store.mode == "offline"):
        export(records.values(), path.with_suffix(".review.json"))
    print(dict(Counter(r["status"] for r in records.values())), path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--sample", type=int, choices=range(10, 21))
    scope.add_argument("--directory", action="store_true")
    parser.add_argument("--run", help="Local report name. Omit for a read-only preview.")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--max-searches", type=int, default=30, help="Live requests only. Cache hits are free.")
    parser.add_argument("--deep", action="store_true", help="Include role and education queries (up to 9 searches per person)")
    parser.add_argument("--provider", choices=["offline","local","hosted","auto"], default="offline",
                        help="Offline uses saved pages and searches only. Auto prefers local SearXNG.")
    parser.add_argument("--retry-errors", action="store_true")
    args = parser.parse_args()
    if args.run and not re.fullmatch(r"[a-zA-Z0-9_-]+", args.run):
        parser.error("Invalid run name")
    rows = directory(args.sample)
    count = sum(map(eligible, rows))
    print(dict(Counter(r["type"] for r in rows)), "eligible", count, "max queries", (9 if args.deep else 3) * count,
          "without firm context", sum(not public_firm(r) for r in rows), flush=True)
    if args.run:
        os.umask(0o077)
        ROOT.mkdir(mode=0o700, exist_ok=True)
        with (ROOT / ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            scope_name = f"sample-{args.sample}" if args.sample else "directory"
            prefix = f"{scope_name}-{args.provider}-"
            run(rows, ROOT / (prefix + args.run + ".json"), args.limit, Budget(args.max_searches, Store(args.provider, limit=args.max_searches)), args.retry_errors, deep=args.deep)


if __name__ == "__main__":
    main()
