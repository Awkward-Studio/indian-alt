"""Conservative screening for directory research, independent of model and ORM."""
import re

_CREDENTIAL = re.compile(
    r"\b(?:[BM]\.?(?:Tech|Com|Sc|Phil|Eng|Arch|Ed|BA|CA|MS|Fin)|"
    r"E?M\.?B\.?A|PGDM|PGP(?:M|X)?|PGDBA|PGDBM|LLB|LLM|Ph\.?D|MBBS|"
    r"(?-i:CA|ACA|FCA|CFA|FRM|CPA|ACCA|CMA|CS|BA|MA|BS|MS|BE|B\.A|M\.A|B\.E)|"
    r"chartered (?:accountant|financial analyst)|company secretary|"
    r"bachelor(?:['’]?s)?|master(?:['’]?s)?|doctorate|diploma|degree in)\b", re.I)
_AFFILIATION = re.compile(
    r"\b(?:alumn(?:us|a|i|ae)|alums?|attended|studied at|university|college|"
    r"school|institute|IIT|IIM|ICFAI)\b", re.I)
_UNCONFIRMED = re.compile(
    r"\b(?:pursu(?:es?|ing)|enrolled|aspiring|candidate|student|dropout|"
    r"dropped out|in progress|expected|did not|never|without|not|incomplete)\b", re.I)

REASONS = {
    "affiliation_only": "School affiliation only. Look for an explicit qualification.",
    "unspecified": "No named qualification found.",
    "unconfirmed": "Completion is uncertain. Check the cited text.",
}


def education_hold(value, excerpt=None):
    """Return a hold reason, or None for a candidate still requiring review."""
    if not _CREDENTIAL.search(value):
        return "affiliation_only" if _AFFILIATION.search(value) else "unspecified"
    # A model may quote just 'MBA' from 'currently pursuing an MBA'.
    contexts = [value]
    if excerpt:
        sentences = re.split(r"(?<=[.!?;])\s+", excerpt)
        contexts = [s for s in sentences if value.casefold() in s.casefold()] or [excerpt]
    if any(_UNCONFIRMED.search(s) for s in contexts):
        return "unconfirmed"
    return None


def education_holds(bundle):
    """Show leads on old checkpoints too, including when the model abstained."""
    if bundle.get("conflict"):
        return []
    candidates = dict(bundle.get("fields", {}).get("education", {}))
    previous = bundle.get("grounded", {}).get("education")
    if previous:
        candidates[previous["url"]] = previous["excerpt"]
    leads = []
    for url, text in candidates.items():
        value = previous["value"] if previous and previous["url"] == url else text
        reason = education_hold(value, text)
        if reason:
            leads.append(dict(url=url, excerpt=text, reason=reason))
    return leads
