"""Review-only employment history from bounded, verbatim source passages."""

import re
from datetime import UTC, datetime
from types import SimpleNamespace

from contacts.services.profile_discovery import profile_url

from .attribution import ROLE, employer_key, extended_name, subject_text
from .discovery import _headline, employer_hints, profile_match
from .evidence import contains, directed, firm, owns

_MONTH = (
    r"(?i:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
_DATE = rf"(?:{_MONTH} )?(?:19|20)\d\d"
_RANGE = (
    rf"(?P<wrapped>\()?(?:(?:from|in) )?(?P<start>{_DATE})"
    rf"(?: (?:to|until|through) |\s*[-–—]\s*)(?P<end>{_DATE})\b(?(wrapped)\))"
)
_WORD = rf"(?!{_DATE}\b)(?:Pvt\.|[A-Z][\w&'-]*|[a-z]\d+|&|of|the)"
_ORG = rf"{_WORD}(?: {_WORD}){{0,7}}"
_ITEM = re.compile(rf"(?P<org>{_ORG})(?: \([A-Z]+\))?(?: {_RANGE})?")
_PARTIAL_DATE = re.compile(
    rf"\s*\(?(?:from|since|{_DATE}|\d{{4}}|{_MONTH} \d|present|current)\b"
    rf"|\s+in {_DATE}\s*(?:to|until|through|[-–—])"
    r"|\s*[-–—]\s*(?:present|current|now|\d)",
    re.IGNORECASE,
)
_GRAPHIC = re.compile(
    rf"\|\s*LinkedIn\s*(?:[·•]\s*)?Experience: (?P<org>{_ORG}) Graphic "
    rf"(?i:{ROLE.pattern})(?: Investment Banking)? (?P=org) {_RANGE}"
)
_OTHER_PERSON = re.compile(
    r"\b[A-Z](?:[\w'’-]+|\.)? [A-Z][\w'’-]+(?:\s*[,|:–—-]\s*| )"
    rf"(?i:is|was|has|had|worked|joined|served|spent|led|holds?|previously|{ROLE.pattern})\b"
)


def employment_clauses(name, text, *, brief=False):
    """Parse each intact passage independently. Never carry names over omissions."""
    if len(name.split()) < 2:
        return
    text = subject_text(text)
    for part in re.split(r"(?<=…)|(?<=\.\.\.)", text):
        yield from _clauses(part, name, brief)


def _clauses(text, name, brief):
    full = re.escape(name)
    subject = rf"(?:{full}|{re.escape(name.split()[0])}|{re.escape(name.split()[-1])}|[Hh]e|[Ss]he|[Tt]hey)"
    intro = re.compile(
        rf"\b(?:{subject} (?:has )?(?:previously worked (?:at|for|with)|formerly at|"
        rf"was previously (?:an? )?(?i:{ROLE.pattern}) at|"
        rf"joined (?:{_ORG} )?from|started (?:his|her|their) career (?:at|in|with)) |"
        rf"Previously at |"
        rf"Before (?:joining )?(?P<destination>{_ORG}), {subject} spent [1-9]\d?(?:\.\d+)? years? at |"
        rf"(?:Previously, |Prior to (?:this role|joining [^,.;]{{1,65}}), |Before joining [^,.;]{{1,65}}, )"
        rf"{subject} (?:(?:has )?worked (?:at|for|with)|(?:was (?:an? )?|held the position of )"
        rf"(?i:{ROLE.pattern}|AGM) (?:at|with)) |"
        rf"(?P<needs_dates>{subject} (?:worked (?:at|for|with)|(?:was (?:an? )?|[-–—] )?(?i:{ROLE.pattern}) at) ))"
        r"(?:the |leading organisations including )?"
    )
    for anchor in re.finditer(rf"(?<![\w'’-]){full}(?![\w'’-])", text):
        suffix = text[anchor.end() :].lstrip()
        if not ROLE.match(suffix) and re.match(
            rf"[A-Z][a-z]+(?:\s*[,|–—-]\s*| )(?:previously|formerly|worked|was|has|(?i:{ROLE.pattern}))",
            suffix,
        ):
            continue
        start = anchor.start()
        before = text[:start]
        if extended_name(before):
            continue
        ex = re.search(rf"\[Ex-({_ORG})\] $", before)
        if ex and not before[: ex.start()].rstrip().endswith("]"):
            yield ex[1], text[ex.start() : anchor.end()], "", ""
        prefix = re.search(
            rf"(?:Prior to joining|Before(?: joining)?) {_ORG}, $", before
        )
        body = text[prefix.start() if prefix else start : start + 750]
        for marker in intro.finditer(body):
            context = body[: marker.start()].replace(name, "")
            if re.search(
                r"(?:^|[.] )[A-Z][a-z]+ [A-Z][a-z]+(?:,? (?:Director|Partner))?[.] $",
                context,
            ):
                continue
            if any(
                not ROLE.match(context, candidate.start())
                for candidate in _OTHER_PERSON.finditer(context)
            ):
                break
            # A surname shared with the target does not identify another full name.
            if marker[0].startswith(name.split()[-1] + " ") and re.search(
                r"\b[A-Z][\w'’-]+ $", context
            ):
                continue
            prior = marker["needs_dates"] is None
            pos = marker.end()
            found = []
            while item := _ITEM.match(body, pos):
                end = item.end()
                if not prior and not item["end"]:
                    break
                if (
                    re.match(r"[\w-]|…|\.\.\.", body[end:])
                    or _PARTIAL_DATE.match(body, end)
                    or (
                        item["end"]
                        and not _closed_period(item["start"], item["end"], 0)
                    )
                ):
                    break
                if marker["destination"] and (
                    firm(item["org"]) == firm(marker["destination"])
                    or re.search(
                        r"\b(?:University|School|College|Institute)\b", item["org"]
                    )
                    or re.match(
                        r" (?:studying|as (?:an? )?student)\b",
                        body[end:],
                        re.IGNORECASE,
                    )
                ):
                    break
                found.append(item)
                separator = re.match(r"(?:, (?:and )?| and )", body[end:])
                if not separator or not prior or item["end"] or marker["destination"]:
                    break
                pos = end + separator.end()
                if _OTHER_PERSON.match(body, pos) or ROLE.match(body, pos):
                    break
            for item in found:
                yield (
                    item["org"],
                    body[marker.start() if brief else 0 : found[-1].end()],
                    item["start"] or "",
                    item["end"] or "",
                )


def date_key(value):
    if not value:
        return (9999, 0)
    months = [
        "jan",
        "feb",
        "mar",
        "apr",
        "may",
        "jun",
        "jul",
        "aug",
        "sep",
        "oct",
        "nov",
        "dec",
    ]
    return (
        int(value[-4:]),
        months.index(value[:3].lower()) + 1 if len(value) > 4 else 0,
    )


def _closed_period(start, end, timestamp):
    """Year precision allows any month. A future end cannot establish a past job."""
    first, last = date_key(start), date_key(end)
    if first > (last[0], last[1] or 12):
        return False
    captured = datetime.fromtimestamp(timestamp, UTC)
    if captured.year == 1970:
        # Without a usable capture time we can still reject future endpoints.
        captured = datetime.now(UTC)
    return last <= (captured.year, captured.month)


def _profile_periods(c, sources, labels):
    """Resolve profile owners before de-duplication with public employment evidence."""
    index, ambiguous = profile_match(SimpleNamespace(c=c, sources=sources))
    if ambiguous:
        return {}
    anchor = profile_url(c.get("profile") or (sources[index - 1].url if index else ""))
    disputed = set()
    periods = {}
    for i, source in enumerate(sources, 1):
        link = profile_url(source.url)
        if not link or (anchor and anchor != link):
            continue
        if not _headline(source, c["name"]):
            disputed.add(link)
            continue
        text = subject_text(source.text)
        graphic = _GRAPHIC.search(text)
        if not graphic or (not anchor and firm(graphic["org"]) not in labels):
            continue
        if re.search(r"…|\.\.\.|\|\s*LinkedIn\b", text[: graphic.start()]):
            continue
        if _PARTIAL_DATE.match(text, graphic.end()):
            continue
        periods.setdefault(link, {})[i] = (
            graphic["org"],
            text[: graphic.end()],
            graphic["start"],
            graphic["end"],
        )
    if len(periods) != 1 or disputed.intersection(periods):
        return {}
    return next(iter(periods.values()))


def history_events(c, sources):
    """Require a recorded employer link or anchored profile. Prefer dated duplicates."""
    name = c["name"]
    labels = {firm(c["firm"]), *employer_hints(c["firm"])} - {""}
    periods = _profile_periods(c, sources, labels)
    events = {}
    for i, source in enumerate(sources, 1):
        if not directed(source, name):
            continue
        link = profile_url(source.url)
        if link:
            if i not in periods:
                continue
            rows = [periods[i]]
        else:
            rows = employment_clauses(name, source.text)
        for employer, quote, start, end in rows:
            # A different business with the recorded name as a prefix is insufficient.
            context = " ".join(quote.rsplit(employer, 1))
            if (
                not link
                and not owns(source.url, c["firm"])
                and not any(
                    firm(employer) == label or contains(context, label)
                    for label in labels
                )
            ):
                continue
            if start and not _closed_period(start, end, source.timestamp):
                continue
            company = employer_key(employer)
            key = (company, date_key(start), date_key(end))
            if not start and any(k[0] == company for k in events):
                continue
            if start:
                events.pop((company, date_key(""), date_key("")), None)
            if company and key not in events:
                events[key] = {
                    "source": i,
                    "employer": employer,
                    "quote": quote,
                    "kind": "dated" if start else "prior",
                    "start": start,
                    "end": end,
                }
    return sorted(events.values(), key=lambda event: date_key(event["start"]))
