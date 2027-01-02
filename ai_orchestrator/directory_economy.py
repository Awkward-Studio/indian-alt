"""One-contact research with explicit gaps and a fixed paid allowance."""
import json
import sqlite3
import time
from contextlib import closing

from contacts.services.profile_discovery import profile_url
from .directory_employers import known_domain
from .directory_web import candidate


def cached_search(root, person, key):
    best = None
    now = time.time()
    for folder in ("banker-pilot-20-v1", "brave-five-pi-led-v1", "brave-five-pi-v1", "brave-ten-v12",
                   *(str(p.relative_to(root)) for p in root.glob("unseen-live-five/case-*")),
                   *(p.name for p in root.glob("priority-current-*")),
                   *(f"brave-economy-{i}-v1{suffix}" for suffix in ("-browser", "") for i in range(1, 6))):
        db = root / folder / "research.sqlite3"
        if not db.is_file():
            continue
        with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True)) as conn:
            row = conn.execute(
                "SELECT started,result FROM steps WHERE person=? AND kind='search' AND key=?",
                (person, key),
            ).fetchone()
        if row and row[1] and 0 <= now-row[0] < 7*86400:
            data = json.loads(row[1])
            stamp = data.get("original_time", row[0])
            ttl = 7*86400 if data.get("hits") else 86400
            if isinstance(data.get("hits"), list) and not data.get("error") and 0 <= now-stamp < ttl:
                if best is None or stamp > best["original_time"]:
                    best = dict(data, reused=True, original_time=stamp, origin=data.get("origin", folder))
    return best


def missing(bundle, firm=None):
    """A profile is an identity clue. Only the current employer and role are goals."""
    if (bundle.get("conflict") or bundle.get("linkedin", {}).get("ambiguous")
            or bundle.get("linkedin", {}).get("owner_conflict")):
        return ["identity"]
    gaps = []
    identity = bundle.get("identity", {})
    if (identity.get("status") not in ("profile linked", "employer supported", "affiliation corroborated")
            or bundle.get("employment_hold") or bundle.get("change_leads")
            or bundle.get("profile_change_review") or bundle.get("move_leads")):
        gaps.append("employer")
    title = bundle.get("grounded", {}).get("title", {})
    if (bundle.get("title_conflict") or not title.get("value")
            or (firm and not candidate(title.get("url") or "", firm, known_domain(firm)))):
        gaps.append("title")
    return gaps


def verified_profile(bundle):
    """Only reuse a unique profile bound to employer evidence, never a snippet candidate."""
    identity = bundle.get("identity", {})
    linkedin = bundle.get("linkedin", {})
    if (not identity.get("verified") or bundle.get("conflict")
            or linkedin.get("ambiguous") or linkedin.get("owner_conflict")):
        return None
    anchors = {profile_url(link) for link in bundle.get("links", [])}
    if len(anchors) != 1 or None in anchors:
        return None
    anchor = next(iter(anchors))
    if linkedin.get("candidate") and profile_url(linkedin["candidate"]) != anchor:
        return None
    return anchor


def restrict(base, bundle, prior, *, name=None, firm=None, domain=None):
    if not prior and not bundle:
        return {"biography": base}
    gaps = missing(bundle, firm)
    if not gaps or bundle.get("linkedin", {}).get("owner_conflict"):
        return {}
    profile = verified_profile(bundle)
    scope = profile.removeprefix("https://www.") if profile else "linkedin.com/in/"
    employer = f'site:{domain} {base}' if domain else base + " leadership team"
    if "identity" in gaps or (bundle.get("title_conflict") and not bundle.get("change_leads")):
        options = {"employer": employer, "independent": base + " current role team"}
    elif "employer" in gaps and profile:
        options = {"profile": f"site:{scope} {base} current role",
                   "independent": base + " appointment joined current employer"}
    elif "employer" in gaps:
        options = {"independent": base + " investment banking current role",
                   "profile": f"site:{scope} {base} investment banking"}
        if not bundle.get("move_leads") and not bundle.get("change_leads"):
            options = {"employer": employer, **options}
    else:
        options = {"employer": employer, "independent": base + " current designation investment banking"}
    if (gaps == ["title"] and domain and not bundle.get("title_conflict")):
        options = {"employer": employer + " designation leadership"}
    elif profile and "identity" not in gaps:
        options["profile"] = f"site:{scope} {base} current role"
    used = {" ".join(q["query"].casefold().split()) for q in prior}
    return {k: v for k, v in options.items() if k not in {step.get("action") for step in prior} and " ".join(v.casefold().split()) not in used}
