"""Pure, versioned assessment of one immutable banker evidence snapshot."""
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import UTC, datetime
from hashlib import sha256
import json
import re
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from contacts.services.profile_discovery import profile_url
from .attribution import (adjacent, employer_key, prior_clause, subject_text, title_key,
                          _possible_ranks, _RANK)
from .discovery import profile_match
from .appointment import appointments, scoped_card
from .evidence import (
    PUBLISHERS,
    contains,
    directed,
    extract_event_year,
    extract_role_event_date,
    extract_text_date,
    extract_url_date,
    firm,
    norm,
    owns,
    parse_article_date,
    usable,
)
from .history_events import date_key
from .role_dates import observations, staff_stamp
from .title_review import claims, publisher

VERSION = "2.2"
META = ("schema_version","assessment_version","identity_assessment","field_assessments",
        "disagreement_type","recency_assessment","unresolved_questions","next_recommended_action",
        "review_bucket","corroboration_label")


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def canonical(url):
    parts = urlsplit(url)
    pairs = [(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("fbclid","gclid")]
    return urlunsplit((parts.scheme,parts.netloc.lower(),parts.path or "/",urlencode(pairs),""))


def _published_date(text):
    m = re.search(
        r"\b(?:published|posted)(?:\s+on)?\s*:?\s*"
        r"(\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4})",
        text,
        re.I,
    )
    return m.group(1) if m else None


def _display_title(raw):
    text = raw.strip()
    return text.title() if text.islower() else text


_DIRECTORY_BOILERPLATE = re.compile(
    r"(?i)\b(?:email\s*(?:&|and)\s*phone(?:\s*number)?|view\s+\w+'?s?\s+phone|free\s+contacts?|per\s+month|"
    r"no\s+credit\s+card(?:\s+required)?|signup\s+free|start\s+free\s+trial|one[- ]click\s+signup|"
    r"subscribe\s+to\s+see\s+more|professional\s+profiles|company\s+profiles|log\s+in\s+now|"
    r"already\s+have\s+an\s+account|join\s+us\s+for\s+free|loading\.{0,3})\b"
)
_DIVISION_PAT = re.compile(
    r"(?i)\b(investment banking|corporate finance|deals lifecycle|equity capital markets|"
    r"debt capital markets|structured finance|private equity|m\s*&\s*a|strategy|healthcare)\b"
)


def _clean_tokens(text):
    stripped = _DIRECTORY_BOILERPLATE.sub(" ", text or "")
    return {tok for tok in re.findall(r"[a-z0-9]{3,}", stripped.lower())}


def _division_from_title(title):
    match = _DIVISION_PAT.search(title or "")
    if not match:
        return ""
    raw = match.group(1)
    return "M&A" if raw.lower().replace(" ", "") == "m&a" else raw.title()


def _date_precision(date_str):
    value = str(date_str or "").strip()
    if not value:
        return "unknown"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "day"
    if re.fullmatch(r"\d{4}-\d{2}", value) or re.fullmatch(r"[A-Za-z]{3,9}\.?\s+\d{4}", value):
        return "month"
    if re.fullmatch(r"\d{4}", value):
        return "year"
    return "unknown"


_TEAM_PAGE_PAT = re.compile(
    r"/(?:team|our-team|people|our-people|leadership|leadership-team|meet-our-people|management-team|partners?)(?:/|$|\?)",
    re.I,
)
_ARCHIVE_DEAL_PAT = re.compile(
    r"/(?:transactions?|transaction-view|deal-announcements?|deals?|news|press|podcasts?|insights?|blogs?|media|articles?)(?:[-_/]|$|\?)",
    re.I,
)


def _is_live_team_url(url):
    path = urlsplit(url or "").path
    return bool(_TEAM_PAGE_PAT.search(path)) and not _ARCHIVE_DEAL_PAT.search(path)


def _is_archive_deal_url(url):
    return bool(_ARCHIVE_DEAL_PAT.search(urlsplit(url or "").path))


def _sort_date_tuple(date_str):
    parsed = parse_article_date(date_str, allow_year=True)
    if not parsed:
        return None
    parts = [int(p) for p in parsed.split("-")]
    if len(parts) == 3:
        return (parts[0], parts[1], parts[2])
    if len(parts) == 2:
        return (parts[0], parts[1], 0)
    if len(parts) == 1:
        return (parts[0], 0, 0)
    return None


def _source_best_date(sid, rows, role_date=""):
    """Return (sort_tuple, date_str, date_source) using role text, role events, article dates, URL dates, or event years. Never fetch date."""
    if role_date:
        tup = _sort_date_tuple(role_date)
        if tup:
            return tup, parse_article_date(role_date, allow_year=True) or role_date, "role_text"
    row = rows[sid - 1]
    for wanted_kind, src_label in (("as_of", "role_text"), ("role_event", "role_event")):
        for rd in row.get("role_dates") or []:
            if rd.get("kind") == wanted_kind and rd.get("date"):
                tup = _sort_date_tuple(rd["date"])
                if tup:
                    return tup, parse_article_date(rd["date"], allow_year=True) or rd["date"], src_label
    pub = row.get("published_at")
    if pub:
        tup = _sort_date_tuple(pub)
        if tup:
            return tup, pub, row.get("published_at_source") or "article_published"
    for rd in row.get("role_dates") or []:
        if rd.get("kind") == "event_year" and rd.get("date"):
            tup = _sort_date_tuple(rd["date"])
            if tup:
                return tup, rd["date"], "event_year"
    return None, "", "none"


def register(c,sources,published_dates=None,*,max_year=2026):
    """IDs are append-only aliases. Group copies and near-duplicate directory pages before counting evidence."""
    rows=[]
    token_sets=[]
    pub_map=published_dates or {}
    for i,s in enumerate(sources,1):
        url=canonical(s.url)
        doc=digest(url)
        content=digest(s.text)
        match=re.search(r"(?i)\b(?:we are (?:pleased|delighted) to welcome|we welcome)\b[^.!?]+",s.text)
        signature=norm(match[0] if match and contains(match[0],c["name"]) else s.text)
        source_type="employer" if owns(url,c["firm"]) else "professional_profile" if profile_url(url) else s.kind
        group_id=digest(signature)
        tokens=_clean_tokens(s.text)
        # Merge syndicated near-identical non-employer passages (>=0.80 Jaccard on >=12 tokens).
        if source_type!="employer" and len(tokens)>=12:
            for prev_row, prev_tokens in zip(rows, token_sets):
                if prev_row["source_type"]=="employer" or len(prev_tokens)<12:
                    continue
                union=len(tokens | prev_tokens)
                if union and len(tokens & prev_tokens)/union>=0.80:
                    group_id=prev_row["evidence_group_id"]
                    break
        token_sets.append(tokens)
        pub_text = extract_text_date(s.text, max_year=max_year)
        pub_meta = parse_article_date(pub_map.get(s.url) or pub_map.get(url))
        pub_url = extract_url_date(s.url, max_year=max_year)
        if pub_meta:
            pub, pub_source = pub_meta, "article_published"
        elif pub_text:
            pub, pub_source = pub_text, "article_text"
        elif pub_url:
            pub, pub_source = pub_url, "url_date"
        else:
            pub, pub_source = None, ""
        role_dates = []
        if directed(s, c["name"]):
            role_ev = extract_role_event_date(s.text, c["name"], max_year=max_year)
            if role_ev:
                role_dates.append(role_ev)
            ev_year = extract_event_year(s.text, c["name"], max_year=max_year)
            if ev_year:
                role_dates.append(ev_year)
        rows.append(dict(source_id=i,document_id=doc,passage_id=digest([doc,s.page,content]),
                         canonical_url=url,publisher=publisher(url) if urlsplit(url).hostname else "",
                         content_hash=content,evidence_group_id=group_id,
                         subject=c["name"] if directed(s,c["name"]) else "",
                         subject_identity="unknown",
                         source_type=source_type,
                         captured_at=s.timestamp,published_at=pub,published_at_source=pub_source,role_dates=role_dates,excerpt=s.text,extraction_method=s.kind))
    return rows


_GENERIC_IB_SUFFIX = re.compile(
    r"(?:\s+(?:investment banking|corporate finance|advisory|deals|india|in india|group|ib))+$"
)


def _norm_title_core(title):
    base = title_key(title or "")
    if not base:
        return ""
    stripped = _GENERIC_IB_SUFFIX.sub("", base).strip()
    return stripped or base


def _titles_equiv(a, b):
    ka, kb = title_key(a or ""), title_key(b or "")
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return _norm_title_core(a) == _norm_title_core(b)


def different(a,b):
    if _titles_equiv(a, b):
        return False
    def rank(t):
        return _RANK.match(re.sub(r"^(?:co[- ]?)?founder (?:&|and) ","",t,flags=re.I))
    x,y=rank(a),rank(b)
    if x and y:
        if not _possible_ranks(x[0]) & _possible_ranks(y[0]):
            return True
        # An omitted business line is not an opposing seniority.
        def scope(m):
            text = norm(m.string[m.end():].replace("&amp;", " and ").replace("&", " and "))
            return re.sub(r"\bsea\b", "southeast asia", text)
        left,right=scope(x),scope(y)
        for partial, full in ((left,right), (right,left)):
            if partial in {"and head","and head southeast asia","and co head"} and full.startswith(partial+" "):
                return False
        return bool(left and right and left!=right)
    return not any(title_key(t) in {"founder","co founder"} for t in (a,b))


def _official(c,sources,rows):
    own, moves, bios=[],[],[]
    name=c["name"]
    for i,s in enumerate(sources,1):
        if not usable(s.url) or not directed(s,name):
            continue
        same=owns(s.url,c["firm"])
        cards=adjacent(name,s)
        scope = scoped_card(c, s)
        if same and _is_live_team_url(s.url) and s.kind in ("page","snippet"):
            header = re.match(rf"{re.escape(name)} \| Meet our people \| [^·|]{{1,140}}· (?P<title>Partner and (?:[A-Z][a-z]+ ){{1,5}}Leader)$",subject_text(s.text))
            if header:
                if s.kind == "page":
                    cards = [(header["title"],header[0])]
                else:
                    bios.append(dict(profile_header=True,source_id=i,title=header["title"],quote=header[0],employer=c["firm"],url=s.url,date=""))
        if scope and s.kind == "page" and _is_live_team_url(s.url):
            cards = [scope] + [card for card in cards if not scope[1].startswith(card[1])]
        if same:
            # Scope first-name references to the subject's own card.
            body=subject_text(s.text)
            name_hit=re.search(r"\b"+re.escape(name)+r"\b",body,re.I)
            if name_hit:
                window=body[name_hit.start():name_hit.end()+220]
                pattern=(rf"\b(?:{re.escape(name)}|{re.escape(name.split()[0])}) is (?:an? )?"
                         rf"({_RANK.pattern}) (?:at|with) {re.escape(firm(c['firm']))}\b")
                for match in re.finditer(pattern,window,re.I):
                    bios.append(dict(source_id=i,title=match[1],quote=match[0],employer=c["firm"],url=s.url,date=""))
        if not cards:
            if same and s.kind in ("page", "snippet"):
                body = subject_text(s.text)
                firm_core = firm(c["firm"]).split()[0] if firm(c["firm"]) else ""
                firm_pat = rf"(?:{re.escape(firm(c['firm']))}|{re.escape(firm_core)})" if len(firm_core) >= 4 else re.escape(firm(c["firm"]))
                qpat = (
                    rf"\b{re.escape(name)},\s+"
                    r"(?P<role>(?:Co[- ]?Founder(?:\s+and\s+|\s*&\s*))?(?:Chief Executive Officer|CEO|Managing Partner|Growth |Operating |Senior |Managing |Executive |Investment )?"
                    r"(?:Chief Executive Officer|CEO|Partner|Director|Principal|Senior Vice President|Associate Vice President|Vice President)"
                    r"(?:(?:, | and |[-–])(?:[A-Z][a-z]+ ){0,3}[A-Z][a-z]+)?)"
                    rf"(?:\s+(?:at|of)\s+|,\s*){firm_pat}\b"
                )
                for qmatch in re.finditer(qpat, body, re.I):
                    if re.search(r"(?i)\b(former|formerly|previously|retired|ex)\W*$", body[max(0, qmatch.start()-24):qmatch.start()]):
                        continue
                    role = _display_title(qmatch["role"])
                    quote = qmatch[0]
                    stamp = staff_stamp(s, quote)
                    if stamp:
                        rows[i-1]["role_dates"].append(dict(kind="as_of", date=stamp[1], quote=stamp[0]))
                    own.append(dict(source_id=i, title=role, quote=quote, employer=c["firm"], url=s.url,
                                    date=stamp[1] if stamp else "", date_precision="month" if stamp else "unknown", division=""))
                # Employer-domain press/PDF bio headers (e.g. "Hires Prashant Jain as Director" or "Prashant Jain Director SECTORS").
                if not any(x["source_id"] == i for x in own):
                    for epat in (
                        rf"\b(?:hires|appoints|promotes|named|joined\s+as|welcomes)\s+{re.escape(name)}\s+as\s+(?P<role>(?:Managing|Executive|Senior|Associate)?\s*(?:Partner|Director|Principal|Vice President|CEO))\b",
                        rf"\b{re.escape(name)}\s+(?P<role>(?:Managing Director|Executive Director|Senior Vice President|Associate Vice President|Vice President|Managing Partner|Partner|Director|Principal|Chief Executive Officer|CEO))\b",
                    ):
                        for ematch in re.finditer(epat, body, re.I):
                            if re.search(r"(?i)\b(former|formerly|previously|retired|ex)\W*$", body[max(0, ematch.start()-24):ematch.start()]):
                                continue
                            if re.match(r"(?: and |, | & | [-–] )", body[ematch.end():],re.I):
                                continue
                            role = _display_title(ematch["role"])
                            quote = ematch[0]
                            stamp = staff_stamp(s, quote)
                            if stamp:
                                rows[i-1]["role_dates"].append(dict(kind="as_of", date=stamp[1], quote=stamp[0]))
                            own.append(dict(source_id=i, title=role, quote=quote, employer=c["firm"], url=s.url,
                                            date=stamp[1] if stamp else "", date_precision="month" if stamp else "unknown", division=""))
                            break
                        if any(x["source_id"] == i for x in own):
                            break
                # Title-before-name header on official employer pages (e.g. Grant Thornton bio cards).
                if s.kind == "page" and not any(x["source_id"] == i for x in own):
                    tpat = (
                        r"(?P<role>(?:Growth |Operating |Senior |Managing |Executive |Investment )?"
                        r"(?:Partner|Managing Director|Executive Director|Senior Vice President|Associate Vice President|Vice President|Director|Principal)"
                        r"(?:(?:\s+and\s+|\s*[,&–-]\s*)(?:[A-Z][a-z]+ ){0,5}(?:Leader|Head|Partner|Director|Advisor|Advisory|Officer|Chair|Practice))?)"
                        rf"\s+{re.escape(name)}\b"
                    )
                    for tmatch in re.finditer(tpat, body):
                        before_ctx = body[max(0, tmatch.start()-24):tmatch.start()]
                        if re.search(r"(?i)\b(?:former|formerly|previously|retired|ex|with|to|from)\W*$", before_ctx):
                            continue
                        role = _display_title(tmatch["role"])
                        quote = tmatch[0]
                        stamp = staff_stamp(s, quote)
                        if stamp:
                            rows[i-1]["role_dates"].append(dict(kind="as_of", date=stamp[1], quote=stamp[0]))
                        own.append(dict(source_id=i, title=role, quote=quote, employer=c["firm"], url=s.url,
                                        date=stamp[1] if stamp else "", date_precision="month" if stamp else "unknown", division=""))
            continue
        host=(urlsplit(s.url).hostname or "").removeprefix("www.")
        employer=c["firm"] if same else next((label for label,d in PUBLISHERS.items() if host==d or host.endswith("."+d)),None)
        if not employer:
            continue
        for title,quote in cards:
            if norm(title)=="professional":
                continue
            stamp=staff_stamp(s,quote)
            entry=dict(source_id=i,title=title,quote=quote,employer=employer,url=s.url,date=stamp[1] if stamp else "")
            if stamp:
                rows[i-1]["role_dates"].append(dict(kind="as_of",date=stamp[1],quote=stamp[0]))
            if same:
                own.append(entry)
                continue
            body=subject_text(s.text).split(quote,1)[-1]
            body=re.split(r"\b(?:Mr|Ms|Mrs|Dr)\. [A-Z]\w+ [A-Z]\w+ (?:Director|Vice President|Partner|Managing Director)\b",body)[0]
            bridge=prior_clause(name,c["firm"],quote+body)
            if not bridge:
                former=re.search(r"\bFormer experience\s+[^.;]{1,160}",body,re.I)
                if former and contains(former[0],firm(c["firm"])):
                    bridge=former[0]
            if bridge:
                rows[i-1]["source_type"]="employer"
                moves.append(dict(entry,bridge=bridge))
    for entry in own:
        row=rows[entry["source_id"]-1]
        row["evidence_group_id"]=digest([employer_key(c["firm"]),norm(entry["quote"]),entry["date"]])
    return own,moves,bios


def _secondary(c,sources,rows):
    safe=[replace(s,text=subject_text(s.text)) for s in sources]
    groups=claims(c,safe)
    # A company leadership list can disclose a competing title. Never promote
    # a free-standing rank on a different employee's card.
    for i,s in enumerate(safe,1):
        if not usable(s.url) or not contains(s.text,firm(c["firm"])) or not directed(s,c["name"]):
            continue
        m=re.search(rf"\bleadership includes\b[^.;]{{0,160}}?[, ]({_RANK.pattern}) {re.escape(c['name'])}\b",s.text,re.I)
        if m:
            g=next((g for g in groups if title_key(g["title"])==title_key(m[1])),None)
            if not g:
                g=dict(title=m[1],employer=c["firm"],proof={})
                groups.append(g)
            g["proof"].setdefault(publisher(s.url),dict(id=i,quote=m[0]))
    # Authored articles and event biographies can expose a conflicting role,
    # but cannot alone establish a current staff listing.
    target_firm = firm(c["firm"])
    target_tokens = target_firm.split()
    target_short = " ".join(target_tokens[:2]) if len(target_tokens) >= 2 else target_firm
    for i,s in enumerate(safe,1):
        if not usable(s.url) or not directed(s,c["name"]) or s.kind not in ("page", "snippet"):
            continue
        pattern=(rf"\b{re.escape(c['name'])}(?:,|\s+is\s+(?:the|a|an))?\s+(?P<role>(?:(?:Co[- ]?)?Founder(?:\s+and\s+|\s*&\s*))?(?:Chief Executive Officer|CEO|Managing Partner|Growth |Operating |Senior |Managing |Executive )?"
                 r"(?:Chief Executive Officer|CEO|Partner|Director|Principal|Senior Vice President|Associate Vice President|Vice President)(?:(?:, | and |[-–])(?:[A-Z][a-z]+ ){0,4}[A-Z][a-z]+)?)"
                 r"(?:(?:, | at | of )(?P<company>[^.;|]{1,75})|$)")
        match=re.search(pattern,s.text,re.I)
        if not match:
            continue
        comp = match["company"] or ""
        comp_matches = (
            owns(s.url, c["firm"])
            or (comp and contains(comp, target_firm))
            or (comp and len(target_short) >= 8 and contains(comp, target_short))
            or (comp and len(target_tokens) == 1 and len(target_firm) >= 5 and contains(comp, target_firm))
            or (len(target_tokens) == 1 and len(target_firm) >= 5 and target_firm in (s.url or "").lower())
        )
        if not comp_matches:
            continue
        if re.search(r"(?i)\b(former|formerly|previously|retired)\W*$",s.text[:match.start()]):
            continue
        clean_role = re.sub(r",?\s+(?:[A-Z][A-Za-z0-9&.-]+\s+){1,4}(?:said|says|added|noted|told)$", "", match["role"].strip(), flags=re.I)
        clean_role = re.sub(r"\s+(?:said|says|added|noted|told)$", "", clean_role, flags=re.I).strip(" ,;-–")
        if not clean_role:
            continue
        if any(title_key(g["title"])==title_key(clean_role) for g in groups):
            continue
        groups.append(dict(title=_display_title(clean_role),employer=c["firm"],context_only=True,proof={publisher(s.url):dict(id=i,quote=match[0])}))
    for i, s in enumerate(safe, 1):
        scope = scoped_card(c, s)
        if not scope:
            continue
        groups = [g for g in groups if not (g.get("context_only") and any(p["id"] == i for p in g["proof"].values()))]
        groups.insert(0, dict(title=scope[0], employer=c["firm"], context_only=True,
                         proof={publisher(s.url):dict(id=i, quote=scope[1])}))
    candidates=[]
    for group in groups:
        ids=[]
        seen=set()
        for p in group["proof"].values():
            i=p["id"]
            row=rows[i-1]
            if row["evidence_group_id"] not in seen:
                ids.append(i)
                seen.add(row["evidence_group_id"])
        candidates.append(dict(title=group["title"],employer=c["firm"],source_ids=ids,
                              publishers=list(group["proof"]),publisher_count=len(group["proof"])))
    candidates.sort(key=lambda x:(-len(x["source_ids"]), -int(any(
        _is_live_team_url(sources[i-1].url) and owns(sources[i-1].url, c["firm"])
        for i in x["source_ids"])), -len(x["title"])))
    return candidates,groups


_FINANCE_ROLE_HINT = re.compile(
    r"(?i)\b(?:investment\s+bank|banking|capital|advis(?:or|ory)|securities|equity|finance|"
    r"financial|invest(?:ing|ment|ments|or)?|private\s+equity|structured\s+finance|"
    r"corporate\s+finance|m\s*&\s*a|fund|amc|rothschild|ambit|kpmg|deloitte|grant\s+thornton|"
    r"j\.?p\.?\s*morgan|kotak|centrum|bdo|rbsa|systematix|avendus|axis|icici|hdfc)\b"
)


def _is_linkedin_sidebar_noise(source, name, firm_name):
    """Return True when a LinkedIn /in/ snippet belongs to a colleague or 'Others named' sidebar."""
    if not profile_url(source.url):
        return False
    text = source.text or ""
    if re.search(rf"\bothers\s+named\s+{re.escape(name)}\b", text, re.I):
        return True
    parts = re.split(r"\|\s*linkedin", text, maxsplit=1, flags=re.I)
    if len(parts) < 2:
        return False
    head, body = parts[0], parts[1]
    if not contains(head, name):
        # Colleague's LinkedIn URL (e.g. Debayan Ghosh Dastidar | LinkedIn).
        return True
    if contains(head, firm_name):
        return False
    if re.search(rf"\b\d+\s+others\s+named\b", body, re.I) and not _FINANCE_ROLE_HINT.search(head):
        return True
    firm_core = firm(firm_name).split()[0] if firm(firm_name) else ""
    firm_pat = rf"(?:{re.escape(firm(firm_name))}|{re.escape(firm_core)})" if len(firm_core) >= 4 else re.escape(firm(firm_name))
    has_firm_in_head = bool(re.search(rf"\b{firm_pat}\b", head, re.I))
    has_ib_in_head = bool(re.search(r"(?i)\binvestment\s+bank", head))
    if re.search(rf"\bex\s*[-–]\s*{firm_pat}\b", body, re.I) and not has_firm_in_head and not has_ib_in_head:
        return True
    if contains(body, name) and re.search(r"(?i)\b(?:ex\s*[-–]|former)\b", body) and not _FINANCE_ROLE_HINT.search(head):
        return True
    return False


def _linkedin_bridge_move(c, sources, sidebar_ids):
    """Detect a matched LinkedIn profile or bridge directory explicitly naming prior recorded firm."""
    name = c["name"]
    old_firm = c["firm"]
    old_core = firm(old_firm).split()[0] if firm(old_firm) else ""
    old_pat = rf"(?:{re.escape(firm(old_firm))}|{re.escape(old_core)})" if len(old_core) >= 4 else re.escape(firm(old_firm))
    found = []
    for i, s in enumerate(sources, 1):
        if i in sidebar_ids or not usable(s.url) or not directed(s, name):
            continue
        is_linkedin = bool(profile_url(s.url))
        host = (urlsplit(s.url).hostname or "").lower()
        is_bridge_dir = any(d in host for d in ("rocketreach.co", "zoominfo.com", "contactout.com", "signalhire.com", "apollo.io"))
        if not (is_linkedin or is_bridge_dir):
            continue
        text = s.text or ""
        bridge_match = re.search(
            rf"(?i)\b(?:previous\s+roles?\s+at|prior\s+to\s+joining[^.]{{0,60}}|previously\s+(?:at|with)|formerly\s+(?:at|with)|(?:i['’]?ve\s+)?worked\s+(?:with|at)|ex\s*[-–]\s*)\s*{old_pat}[^.;|]{{0,45}}",
            text,
        )
        if not bridge_match:
            continue
        new_emp = ""
        new_title = ""
        if is_bridge_dir:
            role_pat = r"(?:(?:Investment\s+Banking|Growth|Operating|Founding)\s+)?(?:Managing\s+Director|Executive\s+Director|Senior\s+Vice\s+President|Associate\s+Vice\s+President|Vice\s+President|Managing\s+Partner|Investment\s+Professional|Director|Principal|Partner|Senior\s+Associate|Associate)"
            m = re.search(
                rf"\|\s*(?P<emp>[A-Z][A-Za-z0-9 &.,'-]{{2,45}}?)\s+(?P<role>{role_pat})\b(?=\s+(?:Contact|Based|Email|Phone|\|)|$)",
                text,
            ) or re.search(
                rf"\|\s*(?P<emp>[A-Z][A-Za-z0-9 &.,'-]{{2,45}}?)\s+(?P<role>{role_pat})\b",
                text,
            )
            if m:
                new_emp, new_title = m["emp"].strip(), m["role"].strip()
        elif is_linkedin:
            m = re.search(
                r"(?P<role>(?:Investment\s+Banking\s+)?(?:Managing\s+Director|Executive\s+Director|Senior\s+Vice\s+President|Associate\s+Vice\s+President|Vice\s+President|Director|Principal|Partner|Senior\s+Associate|Associate))\s+at\s+(?P<emp>[A-Z][A-Za-z0-9 &.,'-]{2,45}?)(?:\s*\||\s*[-–]|$)",
                text,
            )
            if m:
                new_title, new_emp = m["role"].strip(), m["emp"].strip()
            else:
                hm = re.search(rf"{re.escape(name)}\s*[-–]\s*(?P<emp>[A-Z][A-Za-z0-9 &.,'-]{{2,45}}?)\s*\|\s*linkedin", text, re.I)
                if hm:
                    new_emp = hm["emp"].strip()
        if new_emp and employer_key(new_emp) != employer_key(old_firm):
            found.append(dict(
                source_id=i,
                employer=new_emp,
                title=new_title,
                quote=text[:300],
                bridge=bridge_match.group(0).strip(),
                url=s.url,
                date="",
                date_precision="unknown",
                division=_division_from_title(new_title),
                weight="linkedin_primary" if is_linkedin else "directory_bridge",
            ))
    return found


def _smart_title(raw):
    text = str(raw or "").strip(" .,:;")
    if not text.islower():
        return text
    small = {"and", "of", "the", "for", "in", "at", "to"}
    words = text.split()
    return " ".join(
        w if i > 0 and w in small else "-".join(p.capitalize() for p in w.split("-"))
        for i, w in enumerate(words)
    )


def _news_bridge_move(c, sources, rows):
    """Detect press/news hire announcements explicitly bridging from the DB's recorded firm."""
    name = c["name"]
    old_firm = c["firm"]
    slug = "-".join(norm(name).split())
    old_core = firm(old_firm).split()[0] if firm(old_firm) else ""
    old_pat = rf"(?:{re.escape(firm(old_firm))}|{re.escape(old_core)})" if len(old_core) >= 4 else re.escape(firm(old_firm))
    pat = re.compile(
        rf"(?P<emp>[A-Z0-9][A-Za-z0-9 &.,'-]{{2,45}}?)\s+"
        rf"(?i:(?:has\s+)?(?:brought\s+on\s+board|hired|roped\s+in|appointed|named)\s+"
        rf"[^.;]{{0,70}}?\bfrom\s+{old_pat}[^.;]{{0,35}}?\s+as\s+"
        rf"(?P<role>(?:managing\s+director|executive\s+director|senior\s+vice\s+president|"
        rf"associate\s+vice\s+president|vice\s+president|director|principal|partner|"
        rf"senior\s+associate|associate)(?:\s+(?:and|&)\s+(?:co[- ]?head|head|partner|director|founder))?))",
    )
    found = []
    for i, s in enumerate(sources, 1):
        if not usable(s.url) or owns(s.url, old_firm):
            continue
        text = s.text or ""
        if not directed(s, name) and not (slug and slug in s.url.lower()):
            continue
        match = pat.search(text)
        if not match:
            continue
        new_emp = match["emp"].strip(" ,-|")
        # Strip leading news title / publisher prefix if captured before the firm name.
        new_emp = re.sub(r"^.*?[-–|]\s*(?:vccircle|reuters|livemint|moneycontrol|bloomberg|entrackr|inc42)\s+", "", new_emp, flags=re.I).strip()
        new_emp = re.sub(r"^(?:vccircle|reuters|livemint|moneycontrol|bloomberg|entrackr|inc42)\s+", "", new_emp, flags=re.I).strip()
        new_emp = re.sub(r"^.*?\bas\s+(?:md|co[- ]?head|head|managing\s+director|director|partner)(?:[\s,]+(?:co[- ]?head|head|md|director|partner))*\s+", "", new_emp, flags=re.I).strip()
        new_emp = re.sub(r"^.*?\b(?:exclusive|breaking|update|report)\s*[:\-–]\s*", "", new_emp, flags=re.I).strip()
        if not new_emp or employer_key(new_emp) == employer_key(old_firm):
            continue
        new_title = _smart_title(match["role"])
        _, ev_date, ev_src = _source_best_date(i, rows)
        found.append(dict(
            source_id=i,
            employer=new_emp,
            title=new_title,
            quote=match.group(0).strip()[:300],
            bridge=match.group(0).strip()[:300],
            url=s.url,
            date=ev_date,
            date_precision=_date_precision(ev_date),
            division=_division_from_title(new_title),
            weight=ev_src if ev_src != "none" else "news_move",
        ))
    return found


def _matched_linkedin_role(c, sources, sidebar_ids, profile_idx):
    """Extract employer/title directly from a matched LinkedIn /in/ profile (top weight when matched)."""
    if not profile_idx or profile_idx in sidebar_ids:
        return None
    s = sources[profile_idx - 1]
    if not profile_url(s.url) or not directed(s, c["name"]):
        return None
    text = s.text or ""
    m = re.search(
        r"(?P<role>(?:Investment\s+Banking\s+)?(?:Managing\s+Director|Executive\s+Director|Senior\s+Vice\s+President|Associate\s+Vice\s+President|Vice\s+President|Director|Principal|Partner|Senior\s+Associate|Associate))\s*(?:at|-|–|@)\s*(?P<emp>[A-Z][A-Za-z0-9 &.,'-]{2,45}?)(?:\s*\||\s*[-–]|$)",
        text,
        re.I,
    )
    if not m:
        return None
    emp = m["emp"].strip()
    if employer_key(emp) != employer_key(c["firm"]):
        return None
    return dict(
        source_id=profile_idx,
        title=m["role"].strip(),
        employer=c["firm"],
        quote=m.group(0).strip(),
        url=s.url,
        date="",
        date_precision="unknown",
        division=_division_from_title(m["role"].strip()),
        weight="linkedin_primary",
    )


def assess(c,sources,edu,past,year,published_dates=None):
    rows=register(c,sources,published_dates=published_dates,max_year=year)
    own,moves,bios=_official(c,sources,rows)
    secondary,raw=_secondary(c,sources,rows)
    profile,ambiguous=profile_match(SimpleNamespace(c=c,sources=sources))
    sidebar_ids={
        i for i,s in enumerate(sources,1)
        if profile_url(s.url) and _is_linkedin_sidebar_noise(s, c["name"], c["firm"])
    }
    links={
        profile_url(s.url):i for i,s in enumerate(sources,1)
        if profile_url(s.url) and i not in sidebar_ids and directed(s,c["name"])
    }
    if ambiguous and (len(links) <= 1 or own):
        ambiguous = False
    if not moves and not ambiguous:
        li_moves = _linkedin_bridge_move(c, sources, sidebar_ids)
        news_moves = _news_bridge_move(c, sources, rows) if not li_moves else []
        combined_moves = li_moves or news_moves
        if combined_moves:
            moves = combined_moves
            for mv in combined_moves:
                past.append({
                    "employer": c["firm"],
                    "start": "",
                    "end": "", "observed_on": mv.get("date", ""),
                    "quote": mv["bridge"],
                    "source": mv["source_id"],
                    "date_source": mv["weight"],
                })
    historical=[p for p in past if employer_key(p["employer"])==employer_key(c["firm"])]
    if len(links)>1 and not profile and not moves and not own and (not secondary or historical):
        ambiguous=True
    named=[i for i,s in enumerate(sources,1) if directed(s,c["name"]) and usable(s.url)]
    timeline=list(observations(c,sources,[dict(title=x["title"],employer=x["employer"],source=x["source_ids"][0],
        other_sources=[i for i in named if i!=x["source_ids"][0] and contains(sources[i-1].text,firm(c["firm"]))]) for x in secondary]))
    for t in timeline:
        rows[t["source"]-1]["role_dates"].append(t)
    stale=any(t["kind"]=="duration_mismatch" for t in timeline)
    li_role = _matched_linkedin_role(c, sources, sidebar_ids, profile) if not ambiguous and not moves and not stale else None
    if li_role and not own:
        own = [li_role]
    status="lead" if named else "unresolved"
    title=employer=dispute=""
    ids=[]
    corroborating=[]
    warnings=[]
    past=list(past)
    superseded_notes=[]
    how_decided="No complete, attributable current role found in opened sources."
    basis="No complete, attributable current role found."
    identity="confirmed" if own or moves or profile else "probable" if secondary else "unknown"
    reason="Employer staff listing or linked professional profile." if identity=="confirmed" else "Name and firm in a professional listing." if secondary else "Missing professional identity link."
    if ambiguous:
        identity="ambiguous"
        reason="Competing or inconsistent professional profiles require identity review."
        status,dispute,basis="conflict","identity",reason
        how_decided="Multiple competing LinkedIn profiles found without one confirmed anchor, so identity is held as conflict (identity)."
        ids=[x["source_id"] for x in own+moves]+list(links.values())
    elif moves:
        ids=[x["source_id"] for x in moves+own]+[x["source"] for x in historical]
        if len({employer_key(x["employer"]) for x in moves})==1:
            def _mv_key(e):
                tup, _, _ = _source_best_date(e["source_id"], rows, e.get("date", ""))
                return tup or (0, 0, 0)
            best_mv=max(moves,key=_mv_key)
            employer=best_mv["employer"]
            title=best_mv.get("title","")
            status,dispute="review","employer_move"
            basis=f"Possible move from recorded firm {c['firm']} to {employer}" + (f" as {title}." if title else ".")
            how_decided=f"Source #{best_mv['source_id']} explicitly treats recorded DB employer {c['firm']} as previous work and lists {employer}" + (f" ({title})." if title else ".") + " Marked review (employer_move), not conflict."
            if not any(employer_key(p["employer"])==employer_key(c["firm"]) for p in past):
                past.append({
                    "employer": c["firm"],
                    "start": "",
                    "end": "", "later_observation": best_mv.get("date", ""),
                    "quote": best_mv.get("bridge") or best_mv.get("quote", ""),
                    "source": best_mv["source_id"],
                    "date_source": best_mv.get("weight", "employer_bridge"),
                })
        else:
            status,dispute="conflict","timeline"
            basis="Multiple possible destinations. Resolve employer chronology."
            how_decided="Multiple employer pages describe moves from the recorded firm; held as conflict (timeline)."
    elif historical:
        status,dispute="conflict","timeline"
        ids=[p["source"] for p in historical]+[x["source_id"] for x in own]+[i for x in secondary for i in x["source_ids"]]
        basis="Evidence describes the recorded employer as historical. Check for a move or return."
        how_decided=f"Opened evidence describes {c['firm']} as former employment; held as conflict (timeline) until a current employer page is confirmed."
    elif own:
        employer=c["firm"]
        def _own_key(e):
            tup, _, _ = _source_best_date(e["source_id"], rows, e.get("date", ""))
            live_team = 1 if _is_live_team_url(e.get("url", "")) else 0
            return (live_team, tup or (0, 0, 0))
        best=max(own,key=_own_key)
        best_is_team=_is_live_team_url(best.get("url", ""))
        best_tup, best_date, best_src = _source_best_date(best["source_id"], rows, best.get("date", ""))
        title=best["title"]
        ids=[best["source_id"]]
        status="review"
        basis=f"The employer lists {c['name']} as {title}."
        how_decided=f"Official employer source #{best['source_id']} lists {title}."
        for entry in own+bios:
            if different(title,entry["title"]):
                if entry["source_id"] == best["source_id"] and norm(entry["title"]) and norm(entry["title"]) in norm(title):
                    continue
                ent_tup, ent_date, ent_src = _source_best_date(entry["source_id"], rows, entry.get("date", ""))
                ent_is_archive = _is_archive_deal_url(entry.get("url", ""))
                superseded=bool((best_tup and ent_tup and ent_tup < best_tup) or (best_is_team and ent_is_archive and not (ent_tup and best_tup and ent_tup > best_tup)))
                if not superseded:
                    status,dispute="conflict","internal"
                    ids.append(entry["source_id"])
                else:
                    label_date = ent_date or "archive deal page"
                    superseded_notes.append(f"{entry['title']} ({label_date}) superseded by {title} ({best_date or 'current team page'})")
                    past.append({
                        "employer": f"{employer} ({entry['title']})",
                        "start": "", "observed_on": ent_date,
                        "end": "", "later_observation": best_date,
                        "quote": str(entry.get("quote") or "")[:700],
                        "source": entry["source_id"],
                        "date_source": ent_src if ent_date else "archive_deal_page",
                    })
                warnings.append(dict(title=entry["title"],employer=employer,publishers=[publisher(entry["url"])],source_ids=[entry["source_id"]],**({"date":ent_date,"superseded":True} if superseded else {})))
        if dispute:
            warnings.insert(0,dict(title=title,employer=employer,publishers=[publisher(best["url"])],source_ids=[best["source_id"]]))
            title=""
            basis="The employer lists incompatible titles without clear chronology."
            how_decided="Official employer pages list conflicting titles without differing real role/article dates (fetched_at is never used), so status is conflict (internal)."
        else:
            internal_other = []
            for other in secondary:
                if different(title,other["title"]):
                    if best["source_id"] in other["source_ids"] and norm(other["title"]) and norm(other["title"]) in norm(title):
                        continue
                    other_is_own = any(owns(sources[i-1].url, employer) for i in other["source_ids"])
                    other_all_archive = all(_is_archive_deal_url(sources[i-1].url) for i in other["source_ids"])
                    other_dates = [_source_best_date(i, rows) for i in other["source_ids"]]
                    dated_other = [d for d in other_dates if d[0]]
                    other_tup, other_date, other_src = max(dated_other, key=lambda x: x[0]) if dated_other else (None, "", "none")
                    if other_is_own:
                        if (best_tup and other_tup and other_tup < best_tup) or (best_is_team and other_all_archive and not (other_tup and best_tup and other_tup > best_tup)):
                            label_date = other_date or "archive deal page"
                            superseded_notes.append(f"{other['title']} ({label_date}) superseded by {title} ({best_date or 'current team page'})")
                            past.append({
                                "employer": f"{employer} ({other['title']})",
                                "start": "", "observed_on": other_date,
                                "end": "", "later_observation": best_date,
                                "quote": str(sources[other["source_ids"][0]-1].text or "")[:700],
                                "source": other["source_ids"][0],
                                "date_source": other_src if other_date else "archive_deal_page",
                            })
                            warnings.append(dict(other, date=other_date, superseded=True))
                        else:
                            internal_other.append(other)
                            warnings.append(other)
                    else:
                        if best_tup and other_tup and other_tup < best_tup:
                            superseded_notes.append(f"{other['title']} ({other_date}) superseded by {title} ({best_date})")
                            past.append({
                                "employer": f"{employer} ({other['title']})",
                                "start": "", "observed_on": other_date,
                                "end": "", "later_observation": best_date,
                                "quote": str(sources[other["source_ids"][0]-1].text or "")[:700],
                                "source": other["source_ids"][0],
                                "date_source": other_src,
                            })
                            warnings.append(dict(other, date=other_date, superseded=True))
                        else:
                            warnings.append(other)
                elif _titles_equiv(title, other["title"]):
                    corroborating.extend(i for i in other["source_ids"] if not owns(sources[i-1].url,employer))
            if internal_other:
                status,dispute="conflict","internal"
                ids.extend(i for other in internal_other for i in other["source_ids"])
                warnings.insert(0,dict(title=title,employer=employer,publishers=[publisher(best["url"])],source_ids=[best["source_id"]]))
                title=""
                basis="The employer lists incompatible titles without clear chronology."
                how_decided="Same-employer domain pages list incompatible titles without differing article/role dates (fetched_at is ignored), so status is conflict (internal)."
            elif superseded_notes:
                dispute="superseded"
                basis+=" Older dated title(s) recorded as previous work: " + "; ".join(superseded_notes) + "."
                how_decided="Newer role/article date superseded older conflicting title(s); older role moved to past_work."
            elif warnings:
                dispute="external"
                basis+=" Other listings disagree. Check the competing titles before accepting."
                how_decided="Official employer listing beats external directory; competing external title kept as warning."
    elif any(b.get("profile_header") for b in bios):
        entry=next(b for b in bios if b.get("profile_header"))
        ids=[entry["source_id"]]
        status="title_lead"
        employer=c["firm"]
        title=entry["title"]
        identity="probable"
        reason="Named employer profile snippet."
        basis="Verify the full title on the employer profile."
        how_decided=basis
        warnings=[candidate for candidate in secondary if different(title,candidate["title"])]
        if warnings:
            dispute="external"
    elif secondary:
        employer=c["firm"]
        def _sec_date(group):
            dated=[_source_best_date(i, rows) for i in group["source_ids"]]
            valid=[d for d in dated if d[0]]
            return max(valid, key=lambda x: x[0]) if valid else (None, "", "none")
        best=secondary[0]
        competing=[x for x in secondary[1:] if different(best["title"],x["title"])]
        if competing:
            all_groups=[best]+competing
            group_dates=[(g, _sec_date(g)) for g in all_groups]
            if all(d[0] for _, d in group_dates):
                group_dates.sort(key=lambda item: item[1][0], reverse=True)
                top_g, (top_tup, top_date, top_src) = group_dates[0]
                next_tup = group_dates[1][1][0]
                if top_tup > next_tup:
                    best=top_g
                    ids=best["source_ids"].copy()
                    title=best["title"]
                    dispute="superseded"
                    for old_g, (_, old_date, old_src) in group_dates[1:]:
                        superseded_notes.append(f"{old_g['title']} ({old_date}) superseded by {title} ({top_date})")
                        past.append({
                            "employer": f"{employer} ({old_g['title']})",
                            "start": "", "observed_on": old_date,
                            "end": "", "later_observation": top_date,
                            "quote": str(sources[old_g["source_ids"][0]-1].text or "")[:700],
                            "source": old_g["source_ids"][0],
                            "date_source": old_src,
                        })
                        warnings.append(dict(old_g, date=old_date, superseded=True))
                    status="corroborated" if len(ids)>1 else "title_lead"
                    basis=f"Newer dated {top_src.replace('_',' ')} ({top_date}) lists {title}. Older dated title(s) recorded as previous work: " + "; ".join(superseded_notes) + "."
                    how_decided=f"All competing titles have real dates (not fetch dates); newest ({top_date}) selected and older moved to past_work."
                else:
                    ids=[i for g, _ in group_dates for i in g["source_ids"]]
                    warnings=[g for g, _ in group_dates]
                    status,dispute,title="conflict","external",""
                    basis="Professional listings disagree on the title with tied dates. Resolve manually."
                    how_decided="Competing external titles share the same publication/role date, so status is conflict (external)."
            else:
                ids=[i for g, _ in group_dates for i in g["source_ids"]]
                warnings=[g for g, _ in group_dates]
                status,dispute,title="conflict","external",""
                basis="Professional listings disagree on the title without clear article/role dates. Resolve manually."
                how_decided="At least one competing title lacks a real published_at or role_text date (fetched_at is never used), so status is conflict (external)."
        else:
            ids=best["source_ids"].copy()
            title=best["title"]
            if len(ids)>1:
                status="corroborated"
                basis="Multiple distinct listings support this title. Independence and current employment require review."
                how_decided="Multiple distinct publisher groups support the same title with no conflicting title."
            else:
                status="title_lead"
                basis="A single underlying listing supports the role."
                how_decided="Only one underlying source supports this title; open an employer page before assuming corroborated or move."
    elif announcement := next(appointments(c, sources), None):
        employer=c["firm"]
        status="title_lead"
        identity="probable"
        reason="Exact person named by the recorded employer."
        title=announcement["title"]
        ids=[announcement["source_id"]]
        basis="Employer announcement. Confirm the present role and full title."
        how_decided=basis
        bios.append(announcement)
    elif profile:
        employer=c["firm"]
        ids=[profile]
        basis="The professional profile matches the recorded employer. Designation unconfirmed."
        how_decided="Matched profile confirms employer link only; no attributable designation yet."
    if status=="title_lead" and any(g.get("context_only") for g in raw):
        basis="A publication lists this role. Confirm it against a current employer listing."
    # A named departure is a reason to verify employment, not a date or proof of a new firm.
    if title and employer == c["firm"] and dispute not in ("identity", "internal"):
        name, org = re.escape(c["name"]), re.escape(firm(employer))
        departure = re.compile(
            rf"\b(?:{name} (?:has )?(?:left|exited|departed from) {org}(?=[.,;|]|$)"
            rf"|(?:have|has) exited {org}: {name}(?=[.,;|]|$))", re.I)
        for i, source in enumerate(sources, 1):
            hit=departure.search(subject_text(source.text))
            if hit and usable(source.url) and directed(source,c["name"]):
                status,dispute="title_lead","timeline"
                ids=[ids[0],i,*ids[1:]]
                basis=f"A source reports a possible departure from {employer}. Verify employment before applying the listed title."
                how_decided=basis
                bios.append(dict(source_id=i,title="",quote=hit[0],employer=employer,relationship="reported_exit"))
                break
    if stale:
        basis+=" Reported tenure is inconsistent with the capture date."
    ids=list(dict.fromkeys(ids))
    if identity not in ("confirmed","probable"):
        edu,past=[],[]
    # Publication dates describe observations, never inferred tenure boundaries.
    past=list({(norm(x["employer"]),x.get("start"),x.get("end"),x.get("observed_on")):x for x in past}.values())
    superseded_notes=list(dict.fromkeys(superseded_notes))
    dates=[t["date"] for i in ids for t in rows[i-1]["role_dates"] if t.get("kind")=="as_of" and t.get("date") and title and title_key(t.get("title",title))==title_key(title)]
    recent=any(year-1<=date_key(d)[0]<=year for d in dates)
    recency=("Reported tenure may be stale." if stale else "Role explicitly dated as of "+max(dates,key=date_key)+"." if dates else
             "Observed employer listing. Effective date unknown." if own or moves else "Current employment unconfirmed.")
    if moves:
        recency="Possible move. Confirm the current employer and effective date."
    unresolved=[]
    if identity in ("ambiguous","unknown"): unresolved.append("Resolve professional identity")
    if not employer or dispute in ("timeline","employer_move"): unresolved.append("Confirm current employer")
    if not title or warnings: unresolved.append("Verify designation and chronology")
    def field(value,state,refs,why):
        return dict(value=value,status=state,source_ids=list(dict.fromkeys(refs))[:12],reason=why[:400])
    def leads(values,key):
        return field(", ".join(dict.fromkeys(x[key] for x in values))[:400],"lead" if values else "unknown",[x["source"] for x in values],"Review attributed professional history.")
    employer_ids=(
        [x["source_id"] for x in own+moves]
        + [x["source"] for x in historical]
        + ([profile] if profile else [])
        + ([i for i in ids if not owns(sources[i-1].url,c["firm"])] if not (own or moves or profile) else [])
    )
    if ambiguous:
        employer_ids=list(links.values())+[x["source_id"] for x in own+moves]
    if dispute=="timeline":
        employer_ids.extend(ids)
    designation_refs=[]
    if title or (employer and moves) or warnings:
        designation_refs=([x["source_id"] for x in own+moves] if own or moves else [])
        designation_refs.extend(i for d in warnings for i in (d.get("source_ids") or []))
        if not designation_refs:
            designation_refs=list(ids)
    designation="supported_with_disagreement" if status=="review" and warnings else "supported" if status=="review" else status
    employer_status="potential_move" if moves and employer else "supported" if employer and own else "lead" if employer else "unknown"
    if dispute=="timeline":
        employer_status="disputed"
    fields=dict(employer=field(employer,employer_status,employer_ids or ids,basis),
                designation=field(title or (moves[0]["title"] if employer and moves else ""),designation,designation_refs,basis),
                education=leads(edu,"institution"),previous_employment=leads(past,"employer"))
    # Track explicit wrong-person profile rejections without dropping audit records.
    rejected_sources=[]
    confirmed_profile=profile_url(sources[profile-1].url) if profile else ""
    move_ids={x["source_id"] for x in moves}
    for row in rows:
        link_id=profile_url(row["canonical_url"])
        if row["source_id"] in sidebar_ids:
            row["subject_identity"]="rejected"
            rejected_sources.append(row["source_id"])
        elif confirmed_profile and link_id and link_id!=confirmed_profile and row["source_id"] not in move_ids:
            row["subject_identity"]="rejected"
            rejected_sources.append(row["source_id"])
        elif not row["subject"]:
            row["subject_identity"]="unrelated"
        else:
            row["subject_identity"]=identity
    for entry in own+moves+bios:
        entry.update(person=c["name"],identity=identity)
        entry.setdefault("relationship","listed")
    for x in raw:
        for p in x["proof"].values():
            bios.append(dict(person=c["name"],source_id=p["id"],quote=p["quote"],title=x["title"],
                             employer=x["employer"],relationship="published" if x.get("context_only") else "reported",identity=identity))
    for x in past:
        bios.append(dict(person=c["name"],source_id=x["source"],quote=x["quote"],title="",employer=x["employer"],
                         relationship="former",start=x["start"],end=x["end"],identity=identity))
    normalized_claims=[]
    for claim in own+moves+bios:
        date_val=str(claim.get("date") or claim.get("start") or "")
        item=dict(claim)
        item.setdefault("division",_division_from_title(item.get("title","")))
        item.setdefault("start","")
        item.setdefault("end","")
        item.setdefault("date",date_val)
        item.setdefault("date_precision",_date_precision(date_val or item.get("end","")))
        if not item["division"]:
            item["division"]=_division_from_title(item.get("title",""))
        normalized_claims.append(item)
    groups=defaultdict(list)
    for row in rows: groups[row["evidence_group_id"]].append(row["source_id"])
    source_roles={}
    for row in rows:
        sid=row["source_id"]
        role_label=""
        if sid in rejected_sources:
            role_label="rejected_profile"
        elif any(x["source_id"]==sid for x in moves):
            role_label="move_bridge"
        elif any(x["source_id"]==sid for x in own):
            role_label="employer_page"
        elif any(d.get("superseded") and sid in (d.get("source_ids") or []) for d in warnings):
            role_label="superseded_previous_work"
        elif any(sid in (d.get("source_ids") or []) for d in warnings):
            role_label="conflicting_title"
        elif sid in corroborating:
            role_label="corroborating"
        elif sid in ids:
            role_label="supporting"
        if role_label:
            source_roles[str(sid)]={"role":role_label,"published_at":row["published_at"],"source_type":row["source_type"]}
    if status == "conflict":
        review_bucket = "conflict"
    elif status=="review" and not dispute:
        review_bucket = "confirmed"
    else:
        review_bucket = "needs_check"
    corr_unique = list(dict.fromkeys(corroborating))
    if dispute == "employer_move" and employer:
        corroboration_label = f"Possible move to {employer}"
    elif status == "review" and corr_unique:
        corroboration_label = f"Employer + {len(corr_unique)} external"
    elif status == "review":
        corroboration_label = "Employer page"
    elif status == "corroborated":
        corroboration_label = f"{len(ids)} distinct listings"
    elif status == "title_lead":
        corroboration_label = "Single source"
    elif status == "lead":
        corroboration_label = "No title yet"
    elif status == "conflict":
        corroboration_label = f"Conflict ({dispute or 'review'})"
    else:
        corroboration_label = "Unresolved"
    return dict(schema_version=2,assessment_version=VERSION,snapshot=digest([VERSION,c,[asdict(s) for s in sources],published_dates or {},year]),
                status=status,review_bucket=review_bucket,corroboration_label=corroboration_label,
                employer=employer,title=title,source_ids=ids[:8],basis=basis,how_decided=how_decided,source_roles=source_roles,
                superseded_roles=superseded_notes,
                identity_assessment=dict(status=identity,reason=reason),field_assessments=fields,disagreement_type=dispute,
                recency_assessment=recency,unresolved_questions=unresolved,next_recommended_action=unresolved[0] if unresolved else "Review supporting evidence",
                evidence_register=rows,evidence_groups=dict(groups),rejected_sources=rejected_sources,role_candidates=raw,employment_claims=normalized_claims,
                timing_events=timeline,corroborating_sources=corroborating,title_discrepancies=warnings,education_leads=edu,past_work=past[:10],
                employer_page_entries=(own+moves)[:5],other_title_candidates=secondary[:4],has_recent_year_evidence=recent,
                newest_year_mentioned=max((date_key(d)[0] for d in dates),default=None),oldest_year_mentioned=min((date_key(d)[0] for d in dates),default=None))
