"""Attach dates only to the named role they qualify, never to nearby page furniture."""

import re
from datetime import UTC, datetime

from .history_events import _DATE, date_key


def timing(name, claim, source):
    """Report timing language, preserving the distinction between start and observation."""
    subject = re.escape(name)
    title = re.escape(claim["title"])
    firm = re.escape(claim["employer"].rstrip("."))
    text = re.split(
        r"people also viewed|others named|related profiles|similar profiles|people you may know",
        source.text,
        flags=re.IGNORECASE,
    )[0]
    if claim["quote"] not in text:
        return
    captured = datetime.fromtimestamp(source.timestamp, UTC)
    date = rf"(?P<date>{_DATE})\b"
    phrase = rf"{title} (?:at |@ )?{firm}\b"
    patterns = [
        ("as_of", rf"\bas of {date},? {subject} (?:is|was) (?:an? )?{phrase}"),
        ("since", rf"\b{subject} (?:serves as|is) (?:an? )?{phrase} since {date}"),
        ("open_range", rf"\b{subject} Work: {date} *[–—-] *(?:now|present) {phrase}"),
        (
            "open_range",
            rf"(?:Graphic|Experience:) {phrase} {date} *[–—-] *(?:now|present)\b(?: (?P<years>\d{{1,2}}) years?)?(?: (?P<months>\d{{1,2}}) months?)?",
        ),
        (
            "claims_current",
            rf"\b{subject}(?:, based in [\w, -]{{1,60}},)? is currently (?:an? )?{phrase}",
        ),
    ]
    for kind, pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue
        head = text.index(claim["quote"]) + len(claim["quote"])
        if match.start() < head:
            continue
        between = text[head : match.start()]
        if len(between) > 80 or re.search(
            r"…|\.\.\.|(?:formerly|previously|related|others|similar|ex-|prior job)",
            between,
            re.IGNORECASE,
        ):
            continue
        if match[0].startswith(("Graphic", "Experience:")) and not re.fullmatch(
            rf"\s*\|\s*LinkedIn (?:{firm} )?", between, re.IGNORECASE
        ):
            continue
        if re.match(
            r" (?:Partners|Holdings|Capital|Group|Advisors|Ventures|until|through|to \d)\b",
            text[match.end() :],
            re.IGNORECASE,
        ):
            continue
        info = match.groupdict()
        stamp = info.get("date", "")
        if stamp:
            year, month = date_key(stamp)
            if (year, month) > (captured.year, captured.month):
                continue
            if month and info.get("months") and info.get("years"):
                age = (captured.year - year) * 12 + captured.month - month
                duration = int(info["years"]) * 12 + int(info["months"])
                if abs(age - duration) > 2:
                    kind = "duration_mismatch"
        yield dict(
            kind=kind,
            date=stamp,
            quote=match[0],
            title=claim["title"],
            employer=claim["employer"],
        )
        return


def observations(c, sources, claims):
    from .attribution import title_key
    from .evidence import firm
    from .lead_review import spans

    seen = set()
    for claim in claims:
        for i in [claim["source"], *claim["other_sources"]]:
            s = sources[i - 1]
            options = spans(dict(c, firm=claim["employer"]), s.text)
            for option in options:
                if firm(option["employer"]) != firm(claim["employer"]) or title_key(
                    option["title"]
                ) != title_key(claim["title"]):
                    continue
                for event in timing(c["name"], option, s):
                    key = (
                        event["kind"],
                        event["date"],
                        event["title"],
                        event["employer"],
                        s.url,
                    )
                    if key not in seen:
                        seen.add(key)
                        yield dict(**event, source=i)


def timing_field(fields, events):
    """A reference to 'Partner' cannot establish a longer departmental title."""
    from .attribution import title_key

    original = fields["recency"]
    if not events or original["state"] != "missing":
        return original
    order = ["duration_mismatch", "as_of", "since", "open_range", "claims_current"]
    cue = min(events, key=lambda item: order.index(item["kind"]))
    state = cue["kind"]
    title = fields["designation"]["value"]
    reason = "Reported by an indexed source. See Timing leads for limitations."
    if title and title_key(title) != title_key(cue["title"]):
        state = "different_title_scope"
        reason = (
            f"The source covers only “{cue['title']}”. The full title remains undated."
        )
    return dict(
        state=state,
        value=cue["date"],
        source=cue["source"],
        quote=cue["quote"],
        reason=reason,
    )


def staff_stamp(source, quote):
    """Do not borrow an adjacent date from another employee or a page timestamp."""
    from .attribution import subject_text

    passage = subject_text(source.text)
    if not quote or passage.count(quote) != 1:
        return None
    stamp = re.search(
        re.escape(quote)
        + rf"[ \t]*[(,]?[ \t]*as of ({_DATE})\b(?![-/]|[ \t]+(?:to|through|until|[-–—]))",
        passage,
        re.IGNORECASE,
    )
    if not stamp:
        return None
    now = datetime.now(UTC)
    captured = datetime.fromtimestamp(source.timestamp, UTC)
    cutoff = min(now, captured) if captured.year > 1970 else now
    if date_key(stamp[1]) > (cutoff.year, cutoff.month):
        return None
    return stamp
