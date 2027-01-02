"""Employment evidence for manual resolution. Capture dates never order jobs."""
import json
import re
from datetime import date, datetime, timezone

from .directory_employers import canonical
from .directory_extraction import scrub
from .directory_identity import publisher, title_level
from .directory_web import public_url
from .directory_sources import profile_body
from .directory_navigation import scoped_hits

DATE = (r"(?:\d{4}-\d{2}-\d{2}|(?:\d{1,2} )?[A-Za-z]{3,9} \d{4}|"
        r"[A-Za-z]{3,9} \d{1,2}, \d{4})")
ROLE = r"(?:(?:senior|associate|assistant|vice|managing|executive) ){0,3}(?:president|partner|director|analyst|associate|SVP|AVP|VP|MD)"


def normalized(raw):
    for fmt in ("%Y-%m-%d", "%B %Y", "%b %Y", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            value = datetime.strptime(raw, fmt)
            return value.date().isoformat() if "%d" in fmt else value.strftime("%Y-%m")
        except ValueError:
            continue
    return ""


def build(report, hits, verification):
    contact = report["contact"]
    name, firm = contact["name"], contact["firm"]
    person = re.escape(name)
    company = re.escape(canonical(firm))
    # A short employer label is only a lead if an independent historical
    # document explicitly uses that exact alias for this person.
    aliases = {company}
    for finding in verification["findings"]:
        if finding["kind"] == "historical PDF":
            former = re.search(r"\bex[- ]([\w &]{3,60})", finding["evidence"], re.I)
            if former:
                alias = canonical(former[1])
                if len(alias.split()) >= 2 and canonical(firm).startswith(alias+" "):
                    aliases.add(re.escape(alias))
    experience_company = "(?:"+"|".join(sorted(aliases))+")"
    legal = r"(?: (?:Private|Pvt|Ltd|Limited|LLP)\.?){0,3}"
    events = []
    seen = set()

    def add(kind, url, text, role="", employer="", start="", end="", captured=""):
        if not public_url(url) or not text:
            return
        key = (url, kind, role, start, end, text)
        if key in seen:
            return
        seen.add(key)
        if start and start > date.today().isoformat():
            kind = "Future appointment"
        events.append(dict(kind=kind, source=url, excerpt=scrub(text)[:700],
                           role=role[:180], employer=employer[:200], start=start, end=end,
                           captured=captured))

    official = report.get("saved_titles", [])
    for row in official:
        add("Employer page", row["url"], row["text"], row["text"], firm, captured=row["captured"])
    for fact in verification.get("biographies", []):
        if not fact["transition"] and not any(row["url"] == fact["url"] and row["text"] == fact["role"] for row in official):
            add("Team biography", fact["url"], fact["evidence"], fact["role"], firm)
    for row in report.get("role_evidence", []):
        if any(x["url"] == row["url"] and x["text"] == row["text"] for x in official):
            continue
        text = row["text"]
        match = re.search(rf"\b({ROLE})\b", text, re.I)
        add("Role lead", row["url"], text, match[1] if match else "")
    for f in verification["findings"]:
        if f["kind"] == "saved employer page":
            continue
        add(f["kind"], f["url"], f["evidence"], f.get("role") or "", f.get("employer") or "",
            normalized(f.get("date") or "") if f["kind"] == "dated appointment" else "")
    for move in verification.get("moves", []):
        add("Possible move", move["url"], move["evidence"], employer=move["employer"])

    # Restrict event dates to the named person's role and a complete firm clause.
    promotion = re.compile(
        rf"(?<!\w){person} (?:was |has been )?(promoted to|appointed as|serves as) "
        rf"({ROLE}) (?:at|with) ({company}{legal}) (?:effective|since|starting) ({DATE})\b", re.I)
    sources = [(d["url"], d["text"]) for d in report.get("documents", [])]
    for h in scoped_hits(contact, hits):
        text = h.get("description") or ""
        if publisher(h["url"]) == "linkedin.com":
            text = profile_body(text)
        sources.append((h["url"], text))
        if not re.match(rf"^{person}\s+[-–—]", h["title"], re.I):
            continue
        if publisher(h["url"]) != "linkedin.com":
            continue
        periods = re.finditer(rf"\b({ROLE}(?: Investment Banking)?) ({experience_company}{legal}) ({DATE})\s*[-–—]\s*(Present|{DATE})\b", text, re.I)
        for period in periods:
            start, end = normalized(period[3]), normalized(period[4])
            if start and (period[4].lower() == "present" or (end and end >= start)):
                add("Past role lead" if end else "Open-ended profile lead", h["url"], period[0],
                    period[1], period[2], start, end)
    change = re.compile(
        rf"(?<!\w){person} (?:was |has been )?promoted from ({ROLE}) to ({ROLE}) "
        rf"at ({company}{legal})[ ,]+(?:effective|starting|from) ({DATE})\b", re.I)
    for url, text in sources:
        for m in change.finditer(text):
            when = normalized(m[4])
            if when and title_level(m[1]) and title_level(m[2]) and title_level(m[1]) != title_level(m[2]):
                add("Promotion", url, m[0], m[2], m[3], when)
        for m in promotion.finditer(text):
            when = normalized(m[4])
            if when:
                add("Promotion" if m[1].lower() == "promoted to" else "Dated role",
                    url, m[0], m[2], m[3], when)

    events.sort(key=lambda e: (bool(e["start"]), e["start"]), reverse=True)
    official_levels = {r["level"] for r in official}
    official_levels.update(title_level(f["role"]) for f in verification.get("biographies", [])
                           if not f["transition"] and title_level(f["role"]))
    dated = [e for e in events if e["kind"] in ("Promotion", "Dated role", "dated appointment")]
    observed_levels = {title_level(e["role"]) for e in dated} - {None}
    observed_levels.update(verification.get("levels", []))
    observed_levels.update(official_levels)
    # Older receipts used title_conflict for both moves and conflicting titles.
    selected = report["selected"]
    leads = selected.get("change_leads", [])
    move_hint = bool(leads or selected.get("profile_change_review"))
    profile = selected.get("linkedin", {}).get("employment_lead") or {}
    if profile.get("basis") == "exact" and not profile.get("alternative_profiles"):
        for mention in profile.get("role_mentions", []):
            add("Profile role mention", profile["url"], mention, employer=profile["employer"])
    conflict = (profile.get("title_conflict") and profile.get("basis") == "exact"
                and not profile.get("alternative_profiles") or len(observed_levels) > 1 or verification["status"] == "conflicting titles"
                or (selected.get("title_conflict") and (not move_hint or selected.get("title_review"))))
    reason = ""
    field = "designation"
    ended = [e for e in events if e["kind"] == "Past role lead" and e["end"] <= date.today().isoformat()]
    last_end = max((e["end"] for e in ended), default="")
    resumed = any(e["kind"] == "Open-ended profile lead" and e["start"][:7] > last_end[:7]
                  and all(x["source"] == e["source"] for x in ended) for e in events)
    if verification["status"] in ("historical PDF", "employer transition", "possible move", "appointment excerpt"):
        field = "bank"
        reason = "Confirm the current employer. Earlier employment does not establish a current role."
        if verification["status"] == "employer transition":
            reason = "Check the new employer biography against the recorded prior firm and identity."
            events.sort(key=lambda event: event["kind"] != "employer transition")
    elif ended and not resumed and not conflict:
        field = "bank"
        reason = "A dated profile lists an end to this role. Check for a later position at the firm."
    elif any(lead.get("match") == "full name" for lead in leads) and not conflict:
        field = "bank"
        reason = "Check the employer mentioned in the former-role evidence."
        for lead in leads:
            if lead.get("match") == "full name":
                add("Former employer lead", lead["url"], lead["excerpt"], employer=firm)
    elif len(official_levels) > 1:
        reason = "Employer pages disagree. Check the effective date with the employer."
    elif conflict and official_levels:
        reason = "The employer page and other sources disagree. Confirm whether a promotion took effect."
    elif conflict:
        reason = "Conflicting titles. Check the person and exact employer before comparing roles."
    elif any(e["kind"] == "Future appointment" for e in events):
        reason = "A future appointment is not yet effective. Check the current designation."
    elif selected.get("conflict"):
        reason = "Confirm the person's identity before changing their designation."

    # Suggest a sequence only when multiple publishers explicitly date the same role.
    recommendation = None
    if dated and not (selected.get("conflict") or selected.get("linkedin", {}).get("ambiguous")
                      or move_hint or (ended and not resumed) or any(e["kind"] == "Future appointment" for e in events)):
        newest = dated[0]["start"]
        leads = [e for e in dated if e["start"][:7] == newest[:7]]
        levels = {title_level(e["role"]) for e in leads}
        if (field == "designation" and conflict and len(levels) == 1 and None not in levels
                and len({publisher(e["source"]) for e in leads}) >= 2
                and len({e["start"] for e in leads}) == 1 and not official_levels - levels):
            recommendation = dict(role=leads[0]["role"], effective=newest,
                                  sources=sorted({e["source"] for e in leads}), review_only=True)
            reason = f"Check the dated {leads[0]['role']} evidence from {newest}. Other titles still need review."
    return dict(reason=reason, field=field, events=events[:30], dated_recommendation=recommendation,
                identity_check=bool(move_hint and not reason))


def observation(report, db):
    timeline = report["verification"]["timeline"]
    if not timeline["reason"] or not timeline["events"] or report.get("blocked"):
        return None
    c = report["contact"]
    times = [datetime.fromisoformat(e["captured"]).timestamp() for e in timeline["events"] if e["captured"]]
    sources = {public_url(e["source"]) for e in timeline["events"]}
    for kind, key, started, raw in db.execute(
            "SELECT kind,key,started,result FROM steps WHERE person=? AND kind IN ('read','search') AND result IS NOT NULL",
            (c["id"],)):
        data = json.loads(raw)
        if kind == "search" and any(public_url(h["url"]) in sources for h in data.get("hits", [])):
            times.append(data.get("original_time", started))
        elif kind == "read" and data.get("state") == "ok" and public_url(key) in sources:
            times.append(data.get("original_time", started))
    if not times:
        return None
    first = timeline["events"][0]
    return dict(contact_id=c["id"], name=c["name"], firm=c["firm"], field=timeline["field"],
                proposed="", source=first["source"], excerpt=first["excerpt"],
                observed_at=datetime.fromtimestamp(max(times), timezone.utc).isoformat(),
                resolution=dict(reason=timeline["reason"], events=timeline["events"]))


def current_position(report, verification):
    """Keep the recorded bank separate from a sourced current-role candidate."""
    events = verification["timeline"]["events"]
    selected = report["selected"]
    status = verification["status"]
    result = dict(firm="", designation="", source="", captured="", state="Unresolved")
    ambiguous_profile = selected.get("linkedin", {}).get("ambiguous")
    if status == "full name required" or selected.get("conflict"):
        return dict(result, state="Check identity")
    for kind in ("employer transition", "Possible move", "appointment excerpt"):
        rows = [e for e in events if e["kind"] == kind]
        if not rows:
            continue
        if len({canonical(e["employer"]) for e in rows}) > 1:
            return dict(result, state="Check firm")
        lead = rows[0]
        if len({e["role"].casefold() for e in rows if e["role"]}) > 1:
            return dict(result, state="Check firm and designation", firm=lead["employer"])
        role = lead["role"]
        if not role:
            # Only associate the title with the new firm when the same headline states both.
            role = next((e["role"] for e in events if e["kind"] == "Role lead"
                         and e["source"] == lead["source"] and lead["employer"] in e["excerpt"]
                         and e["role"] and f'at {lead["employer"]}' in e["excerpt"]), "")
        return dict(result, state="Check identity and firm" if ambiguous_profile else "Check new firm", firm=lead["employer"],
                    designation=role, source=lead["source"])
    if ambiguous_profile:
        return dict(result, state="Check identity")
    if verification["timeline"]["field"] == "bank" or verification["timeline"].get("identity_check"):
        return dict(result, state="Check firm")
    cards = [e for e in events if e["kind"] == "Employer page"]
    if cards:
        card = max(cards, key=lambda e: e["captured"])
        result.update(firm=card["employer"], captured=card["captured"], source=card["source"])
        if (verification["timeline"]["reason"] or len({e["role"].casefold() for e in cards}) != 1):
            # Keep a unique employer wording visible without resolving a disagreement.
            official = cards + [e for e in events if e["kind"] == "Team biography"]
            if len({title_level(e["role"]) for e in official}) == 1 and title_level(card["role"]):
                result["employer_wording"] = card["role"]
            return dict(result, state="Check designation")
        captured = datetime.fromisoformat(card["captured"]).date()
        if not 0 <= (date.today() - captured).days <= 30:
            return dict(result, state="Refresh employer page", firm="")
        return dict(result, state="Employer page", designation=card["role"])
    if verification["timeline"]["reason"]:
        return dict(result, state="Check firm and designation")
    for event in events:
        if event["kind"] in ("employer search excerpt", "directory lead"):
            return dict(result, state="Unverified lead", firm=event["employer"],
                        designation=event["role"], source=event["source"])
    return result
