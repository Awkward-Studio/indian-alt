"""Measure recovery of a particular fact, not truth of every word in a response."""
import re


def normalize(text):
    return " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "


def contains(text, groups):
    # Every group must match. The pipe separates accepted aliases.
    value = normalize(text)
    return all(any(normalize(word) in value for word in group.split("|")) for group in groups)


def measure(answer, passages, field, groups):
    value = answer[field]
    index = answer[field + "_source"]
    available = any(contains(t, groups) for t in passages)
    supported = (bool(value) and 1 <= index <= len(passages)
                 and contains(value, groups) and contains(passages[index-1], groups))
    return available, supported
