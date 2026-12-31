"""Convert free_agent.py results.json into per-field DirectoryProposal observations.

Defaults to dry-run output so no contact or review row is written unless --commit is passed.
Never modifies Contact directly: every field (bank, designation, education, email,
linkedin_url, location) becomes an independent DirectoryProposal row that a reviewer can
accept, edit (correct), or reject inside the Contacts review queue.
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def _safe_https(url):
    raw = str(url or "").strip()
    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.port:
        return ""
    return raw


def build_observations(results, *, observed_at=None, model_name="free_agent"):
    stamp = observed_at or datetime.now(timezone.utc).isoformat()
    observations = []
    for row in results:
        c = row.get("contact") or {}
        sub = row.get("submitted")
        if not isinstance(sub, dict):
            continue
        prov = row.get("provenance") or {}
        ps = prov.get("provenance_summary") or {}
        tagged = prov.get("tagged_evidence") or []
        best_ev = next(
            (e for e in tagged if e.get("quote_verified") and _safe_https(e.get("url"))),
            next((e for e in tagged if _safe_https(e.get("url"))), None),
        )
        if not best_ev:
            continue
        src_url = _safe_https(best_ev.get("url"))
        excerpt = str(best_ev.get("quote") or "")[:1500]
        base_meta = {
            "schema_version": 1,
            "model": model_name,
            "verification_status": str(sub.get("status") or ""),
            "review_bucket": (
                "confirmed"
                if sub.get("status") in ("confirmed", "move")
                and ps.get("meets_confirmation_bar")
                and not ps.get("possible_namesake_flags")
                else "needs_check"
            ),
            "proposed_employer": str(sub.get("current_employer") or "")[:200],
            "proposed_title": str(sub.get("current_title") or "")[:200],
            "basis": str(ps.get("basis_kind") or "")[:900],
            "tool_calls": int(row.get("tool_calls") or 0),
        }

        def add_obs(field, proposed, *, source=src_url, quote=excerpt, extra_meta=None):
            meta = {**base_meta, **(extra_meta or {})}
            observations.append({
                "contact_id": str(c["id"]),
                "name": str(c["name"])[:250],
                "firm": str(c["firm"])[:250],
                "field": field,
                "proposed": str(proposed or "")[:800],
                "source": source,
                "excerpt": (quote or str(proposed or ""))[:1500],
                "observed_at": stamp,
                "agent_meta": meta,
            })

        cur_emp = str(sub.get("current_employer") or "").strip()
        cur_title = str(sub.get("current_title") or "").strip()
        if sub.get("status") == "move" and sub.get("moved_from_recorded_firm") and cur_emp and not ps.get("same_entity_or_group_hint"):
            # Employer moves require manual selection/approval in DirectoryProposal.
            add_obs("bank", "", extra_meta={"disagreement_type": "employer_move"})

        if cur_title and cur_title.lower() not in ("unknown", "needs check", "needs_check"):
            if cur_title in excerpt:
                add_obs("designation", cur_title)
            else:
                # Keep quote grounded verbatim when the exact title appears on another verified source.
                ev_match = next(
                    (e for e in tagged if e.get("quote_verified") and cur_title in str(e.get("quote") or "") and _safe_https(e.get("url"))),
                    None,
                )
                if ev_match:
                    add_obs("designation", cur_title, source=_safe_https(ev_match["url"]), quote=str(ev_match["quote"]))

        edu = [str(x).strip() for x in (sub.get("education") or []) if isinstance(x, str) and x.strip() and not x.strip().startswith("[")]
        if edu:
            joined = "; ".join(edu)[:800]
            if edu[0] in excerpt:
                add_obs("education", edu[0])

        ci = sub.get("contact_info") if isinstance(sub.get("contact_info"), dict) else {}
        email = str(ci.get("work_email") or "").strip().lower()
        email_url = _safe_https(ci.get("work_email_source_url")) or src_url
        email_quote = str(ci.get("work_email_quote") or "").strip()
        if email and ps.get("work_email_is_business") and ps.get("work_email_verified"):
            add_obs(
                "email",
                email,
                source=email_url,
                quote=email_quote if email in email_quote.lower() else email,
                extra_meta={
                    "review_bucket": "confirmed" if ps.get("work_email_matches_employer") else "needs_check",
                },
            )

        li_url = _safe_https(ci.get("linkedin_url"))
        if li_url and ps.get("linkedin_url_valid"):
            add_obs("linkedin_url", li_url, source=li_url, quote=li_url)

        loc = str(ci.get("location") or "").strip()
        if loc and loc in excerpt:
            add_obs("location", loc)

    return observations


def _post_observations(obs, api_url, token, chunk_size=100):
    import requests
    base = api_url.rstrip("/")
    endpoint = f"{base}/api/contacts/directory-review/"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    totals = {"created": 0, "skipped": 0, "unmatched": 0}
    for i in range(0, len(obs), chunk_size):
        batch = obs[i:i + chunk_size]
        resp = requests.post(endpoint, headers=headers, json=batch, timeout=60)
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"POST {endpoint} returned HTTP {resp.status_code}: {resp.text[:500]}")
        body = resp.json()
        for k in totals:
            totals[k] += int(body.get(k) or 0)
    return totals


def main():
    import os
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_json", nargs="?", help="Path to free_agent results.json")
    parser.add_argument("--from-observations", help="Load pre-built observations.json directly instead of results.json")
    parser.add_argument("--model-name", default="gemma4:e4b")
    parser.add_argument("--out", help="Optional path to write staged observations JSON")
    parser.add_argument("--commit", action="store_true", help="Stage into local Django DirectoryProposal (review-only)")
    parser.add_argument("--user", help="Django username for imported_by when using --commit")
    parser.add_argument("--api-url", help="Hosted backend base URL (for example https://indian-alt-production.up.railway.app)")
    parser.add_argument("--token-env", default="IA_ADMIN_TOKEN", help="Env var holding an admin JWT/Bearer token for --api-url")
    args = parser.parse_args()

    if args.from_observations:
        obs = json.loads(Path(args.from_observations).read_text(encoding="utf-8"))
    elif args.results_json:
        results = json.loads(Path(args.results_json).read_text(encoding="utf-8"))
        obs = build_observations(results, model_name=args.model_name)
    else:
        parser.error("Provide results_json or --from-observations.")
    if args.out:
        Path(args.out).write_text(json.dumps(obs, indent=2, ensure_ascii=False), encoding="utf-8")
    by_field = {}
    for o in obs:
        by_field[o["field"]] = by_field.get(o["field"], 0) + 1
    print(f"Prepared {len(obs)} per-field proposals: {by_field}")
    if args.api_url:
        token = os.environ.get(args.token_env, "").strip()
        if not token:
            raise SystemExit(f"Missing admin token in environment variable {args.token_env}.")
        totals = _post_observations(obs, args.api_url, token)
        print("Staged into hosted DirectoryProposal (Contact rows untouched):", totals)
        return
    if not args.commit:
        print("Dry run only. Pass --api-url <url> (with IA_ADMIN_TOKEN) or --commit --user <username> to stage.")
        return

    import django
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.base")
    django.setup()
    from django.contrib.auth import get_user_model
    from contacts.directory_review import Observation, stage

    user = get_user_model().objects.get(username=args.user) if args.user else None
    ser = Observation(data=obs, many=True, allow_empty=True, max_length=5000)
    ser.is_valid(raise_exception=True)
    counts = stage(ser.validated_data, user)
    print("Staged into DirectoryProposal (Contact rows untouched):", counts)


if __name__ == "__main__":
    main()
