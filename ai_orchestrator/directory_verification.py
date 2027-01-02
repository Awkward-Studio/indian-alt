"""Review-only evidence, rebuilt from public page and search receipts."""
import json
import re
import sqlite3
import zlib
from contextlib import closing
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from contacts.services.education_evidence import education_hold

from .directory_discovery import mentions
from .directory_economy import verified_profile
from .directory_employers import canonical, known_domain, search_firm
from .directory_extraction import scrub
from .directory_identity import publisher, title_level
from .directory_web import candidate, public_url
from .directory_navigation import linked_move, owner, scoped_hits
from .directory_team import ambiguous, firm_match, firm_pattern, team_facts

ROLE = (r"(?:(?:senior|executive|associate|assistant|managing|vice|chief)\s+){0,3}"
        r"(?:president|partner|director|associate|analyst|manager|principal|CEO|SVP|VP|AVP|founder)\b")
HISTORY = r"(?:previously|prior to joining|before joining|formerly|earlier|worked at)"
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"


def biography_sections(soup, contact):
    """Read past the opening excerpt only on a single-subject biography."""
    name = contact["name"]
    headings = soup.select("h1")
    if len(headings) != 1 or not mentions(headings[0].get_text(" ", strip=True), name):
        return []
    subject = re.escape(name.split()[0])
    sections = []
    for node in soup.select("p,li"):
        if node.find(["p", "li"]) or node.find_parent(["nav", "footer", "aside"]):
            continue
        text = scrub(node.get_text(" ", strip=True))
        if len(text) > 1200:
            continue
        if (re.match(rf"^(?:Mr\.? |Ms\.? )?{subject}\b", text, re.I)
                and (mentions(text, name) or firm_match(text, contact["firm"]))):
            sections.append(text)
    return sorted(dict.fromkeys(sections), key=lambda t: not firm_match(t, contact["firm"]))[:6]


def move_leads(contact, hits):
    name, firm = contact["name"], contact["firm"]
    if ambiguous(name):
        return []
    hits = list(scoped_hits(contact, hits))
    leads = {m["employer"].casefold(): m for m in linked_move(contact, hits)}
    for hit in hits:
        title, desc = hit["title"], hit.get("description", "")
        if not re.match(rf"^{re.escape(name)}\s+[-–—]", title, re.I):
            continue
        if not re.search(rf"\b{HISTORY}\b[^.!?]{{0,135}}{firm_pattern(firm)}", desc, re.I):
            continue
        match = re.search(r"\bat ([\w&.' -]{3,65})(?:\s*\||$)", title)
        if match and not firm_match(match[1], firm) and public_url(hit["url"]):
            company = match[1].strip()
            leads.setdefault(company.casefold(), dict(
                employer=company, url=hit["url"], evidence=scrub(title + " " + desc)[:480]))
    return list(leads.values())


def follow_up(contact, hits, prior):
    """Only search for an employer change when the old employer is in the same result."""
    used = {p["query"].casefold() for p in prior}
    name = contact["name"]
    moves = move_leads(contact, hits)
    if len(moves) == 1:
        lead = moves[0]
        query = f'"{name}" "{search_firm(contact["firm"])}" "{lead["employer"]}" current role team'
        if query.casefold() not in used:
            return dict(action="appointment", query=query, basis={"source": lead["url"], "unique_move": True})
    firm = contact["firm"]
    expanded = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", firm)
    if expanded != firm and not any(mentions(h["title"], name) for h in hits):
        query = f'"{name}" "{expanded}"'
        if query.casefold() not in used:
            return dict(action="firm spelling", query=query, basis={"firm": firm})
    # Third-party search results often contain an unrendered team-page excerpt.
    # Ask for a scoped employer source before a generic industry search.
    for hit in hits:
        url = candidate(hit["url"], firm, known_domain(firm))
        if url and mentions(hit.get("description", ""), name):
            host = urlsplit(url).hostname
            query = f'site:{host} "{name}" "{search_firm(firm)}"'
            if query.casefold() not in used:
                return dict(action="employer", query=query, basis={"source": url})
    return None


def labelled_degrees(soup, name):
    """Only supplementary leads from an individually named, firm-linked biography."""
    headings = soup.select("h1")
    if len(headings) != 1 or not re.match(rf"^{re.escape(name)}(?:\s|$)", headings[0].get_text(" ", strip=True), re.I):
        return []
    degrees = []
    for label in soup.select("h2,h3,h4,dt"):
        if label.get_text(" ", strip=True).casefold() not in ("degree", "degrees", "qualification", "qualifications"):
            continue
        value = label.find_next_sibling()
        if value is None or value.name not in {"p", "dd"} or label.find_parent(["nav","aside","footer"]):
            continue
        text = scrub(value.get_text(" ", strip=True))
        if len(text) <= 140 and not education_hold(text):
            degrees.append(text)
    return degrees


def verify(report, hits, pages):
    c = report["contact"]
    name, firm = c["name"], c["firm"]
    scoped = list(scoped_hits(c, hits, verified_profile(report.get("selected", {}))))
    rejected = [h["url"] for h in hits if h not in scoped]
    hits = scoped
    result = dict(findings=[], moves=move_leads(c, hits), javascript=[], excluded=rejected,
                  status="unresolved", automatic_update=False)
    if ambiguous(name):
        result["status"] = "full name required"
        return result
    person = re.escape(name)
    first = re.escape(name.split()[0])
    findings = result["findings"]
    seen = set()

    def add(kind, url, text, **fields):
        key = (kind, publisher(url), fields.get("role", text).casefold(), fields.get("date"))
        if key not in seen:
            seen.add(key)
            findings.append(dict(kind=kind, url=url, evidence=scrub(text)[:1200], **fields))

    result["biographies"] = team_facts(c, hits, pages, result["moves"])
    for fact in result["biographies"]:
        if fact["transition"]:
            add("employer transition", fact["url"], fact["evidence"], employer=fact["employer"],
                role=fact["role"], previous=firm, credentials=fact["education"])
    for row in report.get("saved_titles", []):
        add("saved employer page", row["url"], row["text"], employer=firm, role=row["text"])
    for card in report.get("pdf_cards", []):
        prefix = " ".join(canonical(firm).split()[:2])
        if prefix and re.search(rf"\bex[- ]{firm_pattern(prefix)}", card["text"], re.I):
            add("historical PDF", card["url"] + "#page=" + str(card["page"]), card["text"])
    for url, body in pages.items():
        soup = BeautifulSoup(body, "html.parser")
        if candidate(url, firm, known_domain(firm)) and re.search(
                r"enable javascript|javascript (?:is )?required", soup.get_text(" "), re.I):
            result["javascript"].append(url)
        for section in biography_sections(soup, c):
            appointment = re.search(
                rf"^{first}(?: {re.escape(name.partition(' ')[2])})? joined {firm_pattern(firm)}"
                rf"[^.!?]{{0,65}}?\b({MONTH} \d{{4}}) as ({ROLE}[^.;]{{0,55}})", section, re.I)
            if appointment:
                add("dated appointment", url, section, date=appointment[1],
                    employer=firm, role=appointment[2].split(", Investment")[0].strip(),
                    credentials=labelled_degrees(soup, name))

    for doc in report["documents"]:
        if any(f["transition"] and f["url"] == doc["url"] for f in result["biographies"]):
            continue
        text, url = doc["text"], doc["url"]
        # A role and the former employer must occur in one scoped biography.
        for piece in re.split(r"\b(?:Know More|Read More)\b", text, flags=re.I):
            role = re.search(rf"\b{person} is (?:an? )?({ROLE}[^.!?]{{0,65}})", piece, re.I)
            if not role:
                continue
            history = re.search(
                rf"Prior to joining ([\w& -]{{2,55}}),\s*(?:{first}|{person}|he|she) "
                rf"(?:has )?worked [^!?]{{0,210}}?{firm_pattern(firm)}", piece, re.I)
            if history and candidate(url, history[1]) and role.start() < history.start():
                passage = piece[role.start():history.end()]
                if len(passage) <= 1200 and not re.search(r"\b[A-Z]\w+ [A-Z]\w+ is ", passage[len(name):]):
                    add("employer transition", url, passage, employer=history[1],
                        previous=firm, role=role[1].split(",")[0],
                        credentials=re.findall(r"Chartered Accountant|Company Secretary|\bCFA\b", passage))

    for hit in hits:
        url = hit["url"]
        if not public_url(url):
            continue
        title, desc = hit["title"], hit.get("description", "")
        for lead in result["moves"]:
            company = lead["employer"]
            if (candidate(url, company, known_domain(company))
                    or (publisher(url) == "linkedin.com" and "/posts/" in url
                        and firm_match(title, company))):
                joining = re.search(
                    rf"(?<!\w){person} (?:has )?joined (?:us|{firm_pattern(company)}) as (?:an? )?({ROLE})",
                    desc, re.I)
                if joining:
                    add("appointment excerpt", url, desc, role=joining[1], employer=company)
        if candidate(url, firm, known_domain(firm)):
            match = re.search(rf"(?<!\w){person}\s*[·|,:–—-]+\s*({ROLE}[^·.!?]{{0,90}})", desc, re.I)
            if match:
                add("employer search excerpt", url, match[0], role=match[1].split(", who ")[0].strip(), employer=firm)
        match = re.search(rf"(?<!\w){person}\s+({ROLE}) at {firm_pattern(firm)}", desc, re.I)
        if match and owner(hit, name):
            add("directory lead", url, match[0], role=match[1], employer=firm)
        if (re.match(rf"^{person}\s+[-–—]", title, re.I)
                and not firm_match(title+" "+desc, firm)
                and not any(firm_match(title, lead["employer"]) for lead in result["moves"])):
            result["excluded"].append(url)
    result["excluded"] = sorted(set(result["excluded"]))
    kinds = {x["kind"] for x in findings}
    for kind in ("employer transition", "dated appointment", "appointment excerpt", "saved employer page",
                 "historical PDF", "employer search excerpt", "directory lead"):
        if kind in kinds:
            result["status"] = kind
            break
    if result["moves"] and not findings:
        result["status"] = "possible move"
    levels = {title_level(f.get("role", "")) for f in findings}
    levels.update(title_level(f["role"]) for f in result["biographies"] if not f["transition"])
    levels.update(report.get("resolution", {}).get("levels", []))
    result["levels"] = sorted(levels - {None})
    if len(result["levels"]) > 1 and "employer transition" not in kinds:
        result["status"] = "conflicting titles"
    return result


def receipts(db, report):
    person = report["contact"]["id"]
    hits, urls = [], set(report.get("visited", []))
    for key, kind, result in db.execute(
        "SELECT key,kind,result FROM steps WHERE person=? AND result IS NOT NULL ORDER BY started",
        (person,),
    ):
        if kind == "search":
            hits.extend(json.loads(result).get("hits", []))
        elif kind == "read":
            urls.add(key)
    urls.update(d["url"] for d in report["documents"])
    urls.update(h["url"] for h in hits)
    pages = {}
    if urls:
        params = ",".join("?" for _ in urls)
        for url, body in db.execute(
            f"SELECT lookup,payload FROM snapshots WHERE kind='page' AND source='ok' "
            f"AND lookup IN ({params}) ORDER BY stamp DESC", tuple(urls)
        ):
            if url not in pages:
                pages[url] = zlib.decompress(body)
    return hits, pages


def supplement(report, path, hits, pages):
    """Replay only the ranked team/page candidates from a saved follow-up batch."""
    from .directory_brave import ranked_pages
    from .directory_sources import attach_profiles

    contact = report["contact"]
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        scope = db.execute("SELECT result FROM steps WHERE person=? AND kind='scope' AND key='person'",
                           (contact["id"],)).fetchone()
        if not scope or json.loads(scope[0]) != contact:
            raise ValueError("Follow-up contact scope changed")
        more, saved = receipts(db, report)
        for query, raw in db.execute("SELECT key,result FROM steps WHERE person=? AND kind='search'",
                                     (contact["id"],)):
            report["queries"].append(dict(action="saved follow-up", query=query, reused=True,
                                          count=len(json.loads(raw)["hits"])))
        hits.extend(more)
        selected = set(ranked_pages(contact, more)[:4])
        for url, raw in db.execute("SELECT key,result FROM steps WHERE person=? AND kind='read'",
                                   (contact["id"],)):
            if url in selected:
                report["read_trace"].append(dict(url=url, **json.loads(raw)))
                if url in saved:
                    pages[url] = saved[url]
        attach_profiles(report["selected"], contact["name"], contact["firm"], contact.get("profile"), hits)


def audit(root, reports, supplements=None, *, isolated=False):
    from .directory_history import compare, history_paths
    from .directory_timeline import build, observation, current_position

    compare(reports, [root / "research.sqlite3"] if isolated else history_paths(root.parent))
    with closing(sqlite3.connect((root / "research.sqlite3").resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for report in reports:
            hits, pages = receipts(db, report)
            report["read_trace"] = [
                dict(url=url, **json.loads(result)) for url, result in db.execute(
                    "SELECT key,result FROM steps WHERE person=? AND kind='read' AND result IS NOT NULL ORDER BY started",
                    (report["contact"]["id"],))
            ]
            extra = (supplements or {}).get(report["contact"]["id"])
            if extra:
                supplement(report, extra, hits, pages)
            v = report["verification"] = verify(report, hits, pages)
            scoped = list(scoped_hits(report["contact"], hits, verified_profile(report["selected"])))
            if not ambiguous(report["contact"]["name"]):
                v["suggested_query"] = follow_up(report["contact"], scoped, report["queries"])
            if report.get("blocked"):
                v["status"] = report["blocked"]
                report["resolution"]["hold"] = True
            v["employer_profiles"] = report["saved_profiles"]
            v["profile_lead"] = report["selected"].get("linkedin", {}).get("employment_lead")
            scoped = [h for h in scoped if owner(h, report["contact"]["name"])]
            v["timeline"] = build(report, scoped, v)
            v["current_position"] = current_position(report, v)
            report["manual_resolution"] = observation(report, db)
            if extra:
                with closing(sqlite3.connect(extra.resolve().as_uri()+"?mode=ro", uri=True)) as extra_db:
                    report["manual_resolution"] = observation(report, extra_db) or report["manual_resolution"]
            if (v["current_position"]["state"] in ("Employer page", "Check new firm", "Check identity and firm",
                                                   "Check designation", "Check firm and designation")
                    or report["selected"].get("conflict") or report.get("blocked")):
                v["suggested_query"] = None
            if (v["timeline"]["reason"] or v["timeline"]["identity_check"]
                    or report["selected"].get("linkedin", {}).get("ambiguous")):
                report["resolution"]["hold"] = True
                report["selected"].get("grounded", {}).pop("title", None)
            if v["status"] in {"conflicting titles", "full name required", "employer transition",
                              "possible move", "appointment excerpt", "historical PDF"}:
                report["resolution"]["hold"] = True
                report["selected"].get("grounded", {}).pop("title", None)
    return reports


def write_review(root, reports):
    """Keep original snapshots and baseline reports intact on offline replay."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    summary = book.active
    summary.title = "Current roles"
    summary.append(["Banker", "Firm in evidence", "Designation in evidence", "Assessment",
                    "Firm on file", "Page captured", "Next action", "Source", "Disputed employer wording"])
    detail = book.create_sheet("Review")
    detail.append(["Name", "Recorded firm", "Evidence status", "Next action", "JS pages", "Suggested search", "Stop reason", "Review queue"])
    bios = book.create_sheet("Employer biographies")
    bios.append(["Name", "Firm", "Designation", "Education or credentials", "Earlier employers",
                 "Review", "Scoped evidence", "Source", "Employer-linked profile"])
    evidence = book.create_sheet("Evidence")
    evidence.append(["Name", "Type", "Employer", "Role", "Date", "Credentials", "Passage", "Source"])
    profiles = book.create_sheet("LinkedIn candidates")
    profiles.append(["Name", "Review state", "Match basis", "Headline", "Experience",
                     "Education", "Location", "Public profile", "Employer source", "Captured"])
    leads = book.create_sheet("Profile leads")
    leads.append(["Name", "Recorded firm", "Profile wording", "Match", "Other profiles",
                  "Review flags", "Headline and role mentions", "Source", "Experience"])
    searches = book.create_sheet("Search trace")
    searches.append(["Name", "Planner", "Action", "Query", "Results", "Error", "Origin", "Remaining gaps"])
    timeline = book.create_sheet("Employment timeline")
    timeline.append(["Banker", "Event", "Employer", "Role", "Start", "End", "Source passage", "Source", "Page captured", "Review reason"])
    reads = book.create_sheet("Page reads")
    reads.append(["Name", "Read status", "Bytes", "URL", "Browser"])
    actions = {
        "Brave HTTP 402": "Incomplete. Check Brave billing and available credits.",
        "appointment excerpt": "Verify the full announcement and effective date",
        "saved employer page": "Check the capture date and any later employment changes",
        "historical PDF": "Verify employment since publication",
        "conflicting titles": "Check dates and confirm the role with the employer",
        "full name required": "Resolve full name from internal records before searching",
        "employer transition": "Review previous employer and new role together",
        "dated appointment": "Check whether the historical role continues",
        "employer search excerpt": "Check the rendered employer page before accepting",
        "directory lead": "Confirm seniority with employer evidence",
        "possible move": "Find a named appointment notice",
        "unresolved": "Check firm aliases and original correspondence",
    }
    output = []
    for r in reports:
        c, v = r["contact"], r["verification"]
        output.append({"contact": c, **v})
        for fact in v.get("biographies", []):
            bios.append([c["name"], fact["employer"], fact["role"], "; ".join(fact["education"]),
                         "; ".join(fact["history"]), "Check move" if fact["transition"] else "Employer card",
                         fact["evidence"], fact["url"], fact.get("profile")])
        case = r.get("manual_resolution")
        next_step = v.get("timeline", {}).get("reason") or actions[v["status"]]
        if v.get("timeline", {}).get("identity_check"):
            next_step = "Check identity before using the employer hint. Do not infer a title conflict."
        position = v.get("current_position", {})
        if position.get("state") == "Employer page":
            next_step = "Confirm the firm and title on the linked team page."
        elif position.get("state") == "Check identity and firm":
            next_step = "Check the new firm's team page against the contact. Multiple profile candidates remain."
        elif position.get("state") == "Refresh employer page":
            next_step = "Recheck the employer page before using an older capture."
        summary.append([c["name"], position.get("firm") or "Unconfirmed",
                        position.get("designation") or "Unconfirmed", position.get("state", v["status"]),
                        c["firm"], position.get("captured", "")[:10], next_step, position.get("source", ""), position.get("employer_wording", "")])
        detail.append([c["name"], c["firm"], v["status"], next_step, len(v["javascript"]),
                        (v.get("suggested_query") or {}).get("query"), r.get("selected", {}).get("stop_reason"),
                        case["field"] if case else "No case"])
        for event in v.get("timeline", {}).get("events", []):
            timeline.append([c["name"], event["kind"], event["employer"], event["role"], event["start"],
                             event["end"], event["excerpt"], event["source"], event["captured"], v["timeline"]["reason"]])
        for read in r.get("read_trace", []):
            reads.append([c["name"], read.get("state"), read.get("bytes"), read["url"], read.get("browser")])
        linkedin = r.get("selected", {}).get("linkedin", {})
        lead = v.get("profile_lead")
        if lead:
            flags = ["Review only"]
            if lead["historical"]:
                flags.append("Past employment possible")
            if lead["title_conflict"]:
                flags.append("Titles disagree")
            if lead["alternative_profiles"] or linkedin.get("ambiguous"):
                flags.append("Check identity")
            leads.append([c["name"], c["firm"], lead["employer"], lead["basis"],
                          lead["alternative_profiles"], " • ".join(flags),
                          "\n".join([lead["headline"], *lead["role_mentions"]]), lead["url"], lead["experience"]])
        cards = v.get("employer_profiles", [])
        card_urls = {card["profile"] for card in cards}
        if linkedin.get("candidate"):
            card_urls.add(linkedin["candidate"])
        for card in cards:
            state = "Check identity" if len(card_urls) > 1 or linkedin.get("ambiguous") else "Employer link"
            profiles.append([c["name"], state, "Named team card", "", "", "", "", card["profile"],
                             card["source"], card["captured"]])
        if not cards and not linkedin.get("profiles"):
            profiles.append([c["name"], r.get("blocked") or "No candidate"])
        for profile in linkedin.get("profiles", []):
            state = "Ambiguous" if linkedin.get("ambiguous") or len(card_urls) > 1 else (
                "Candidate for review" if linkedin.get("candidate") == profile["url"] else "Unconfirmed")
            fields = profile.get("fields", {})
            profiles.append([c["name"], state, profile["match"],
                             *["\n".join(fields.get(k, [])) for k in
                               ("headline", "experience", "education", "location")], profile["url"]])
        for step in r.get("queries", []):
            searches.append([c["name"], step.get("basis", {}).get("planner", "Existing workflow"),
                             step["action"], step["query"], step.get("count"), step.get("error"),
                             "Not archived" if step.get("unavailable") else
                             ("Saved search" if step.get("reused") else "Brave") if "reused" in step else "",
                             ", ".join(step.get("missing", []))])
        items = v["findings"] + v["moves"]
        if v["status"] == "conflicting titles":
            items += [dict(kind="conflicting lead", url=x["url"], evidence=x["text"])
                      for x in r["role_evidence"]]
        for item in items:
            evidence.append([
                c["name"], item.get("kind", "possible move"), item.get("employer"),
                item.get("role"), item.get("date"), ", ".join(item.get("credentials", [])),
                item["evidence"], item["url"],
            ])
        print(c["name"], v["status"])
    for sheet, widths in [(leads, (27,35,30,15,15,30,53,42,38)), (bios, (25, 27, 35, 46, 45, 19, 85, 48, 45)), (timeline, (25, 28, 25, 36, 16, 16, 65, 45, 25, 43)),
                          (profiles, (24, 24, 24, 42, 52, 38, 22, 48, 48, 26)),
                          (searches, (24, 24, 20, 65, 12, 12, 20, 32)), (reads, (24, 20, 16, 90, 22)),
                          (summary, (24, 28, 42, 29, 28, 18, 54, 48, 36)), (detail, (24, 28, 29, 50, 14, 48, 24, 20)), (evidence, (24, 28, 25, 35, 18, 28, 80, 48))]:
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        for i, row in enumerate(sheet.rows, 1):
            sheet.row_dimensions[i].height = 30 if i == 1 else (56 if sheet in (summary, detail, searches, reads) else 210)
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    if ((sheet in (summary, evidence, profiles, timeline, bios, leads) and cell.column == 8) or
                            (sheet in (profiles, bios) and cell.column == 9)) and public_url(cell.value):
                        cell.hyperlink = cell.value
                cell.font = Font(bold=i == 1, color="FFFFFF" if i == 1 else "143B48")
                cell.fill = PatternFill("solid", fgColor="124859" if i == 1 else "EDF6F8" if i%2 else "FFFFFF")
                cell.alignment = Alignment(wrap_text=True, vertical="center")
    tmp = root / "verification.tmp"
    cases = [r["manual_resolution"] for r in reports if r.get("manual_resolution")]
    tmp.write_text(json.dumps(cases, ensure_ascii=False, indent=2))
    tmp.replace(root / "bankers.review.json")
    tmp.write_text(json.dumps(output, ensure_ascii=False, indent=2))
    tmp.replace(root / "verification.json")
    book.save(tmp)
    tmp.replace(root / "verification.xlsx")
