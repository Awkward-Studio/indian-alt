"""Select field-specific evidence without giving web access to the model."""
import re
from functools import lru_cache
from contacts.services.education_evidence import education_hold, education_holds
from contacts.services.directory_store import ACTIVE

from urllib.parse import urlsplit
from .directory_documents import investigate
from .directory_discovery import AGGREGATORS, classify
from .directory_identity import resolve, relationship, publisher
from .directory_web import candidate, follow, priority, rank, read_public, public_url
from bs4 import BeautifulSoup

from contacts.services.profile_discovery import profile_url, words
from .banker_research import DOMAINS
from .directory_employers import known_domain, routes, canonical, branded, signature

# Optional fallbacks when search omits a known directory.
PATHS = {
    "avendus.com": "https://www.avendus.com/about/leadership/{}",
    "dcadvisory.com": "https://www.dcadvisory.com/team/{}/",
    "grantthornton.in": "https://www.grantthornton.in/en/meet-our-people/{}/",
    "fundtq.com": "https://fundtq.com/our-leadership/",
    "o3capital.com": "https://www.o3capital.com/team",
}
EDU = re.compile(r"\b(?:alumn\w*|university|degree|graduat\w*|MBA|PGDM|FCA|BTech|B\.Tech|CA|CFA|B\.Com|"
                 r"chartered accountant|bachelor\w*|master\w*|college|institute|IIT|IIM)\b", re.I)
ROLE = re.compile(r"\b(?:managing|partner|director|CEO|head|associate|analyst|president|founder|principal|manager|lead|officer|chairman)\b", re.I)


def clean(value):
    return " ".join(re.sub(r"\S*@\S*|\+?\d[\d ()-]{7,}\d|https?://\S+", " ", value).split())


def same_name(value, name):
    return bool(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", value, re.I))


def _read(url):
    store = ACTIVE.get()
    if store is not None:
        return store.page(url, read_public)
    return _direct_read(url)


@lru_cache(maxsize=12)
def _direct_read(url):
    return read_public(url)


def reset_page_cache():
    _direct_read.cache_clear()


def parse(body, name, domain):
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script,style,footer,nav,aside,form"):
        node.decompose()
    heading = next((h for h in soup.select("h1,h2,h3,h4,h5") if words(h.get_text(" ", strip=True)) == words(name)), None)
    title = clean(soup.title.get_text(" ", strip=True)) if soup.title else ""
    if domain in ("fundtq.com", "o3capital.com"):
        if not heading or len(heading.parent.select("h1,h2,h3,h4,h5")) != 1:
            return "", "", []
        card = clean(heading.parent.get_text(" ", strip=True))
        if len(card) > 1400 or not card.startswith(name):
            return "", "", []
        bio = card[len(name):].strip()
        role = bio.split(name, 1)[0].split(". ")[0][:180]
        links = []
    else:
        if not same_name(title, name) and not heading:
            return "", "", []
        links = sorted({profile_url(a["href"]) for a in soup.select("a[href]")} - {None})
        bio = " ".join(clean(p.get_text(" ", strip=True)) for p in soup.select("p"))
        role = ""
        if domain == "grantthornton.in":
            text = clean(soup.get_text(" ", strip=True))
            hit = re.search(r"((?:Partner|Director|Manager|Executive Director)\b[^|]{0,85}?)\s+" + re.escape(name) + r"\b", text)
            if hit:
                role = hit.group(1)
        elif heading:
            line = next((clean(v) for v in heading.find_all_next(string=True)
                         if clean(v) and clean(v) != name), "")
            role = line if ROLE.search(line) and len(line) <= 180 else ""
        if not role and ROLE.search(title):
            role = title
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", bio)
    education = " ".join(dict.fromkeys(s for s in sentences if EDU.search(s) and len(s) <= 550))
    return role if ROLE.search(role) else "", education[:700], links


def person_words(text):
    return words(re.sub(r"^\s*(?:mr|mrs|ms|dr|prof)\.?\s+", "", text, flags=re.I))


def scoped_card(soup, name, *, require_firm=None):
    """Stop at the smallest container with details. Never consume the next card."""
    headings = "h1,h2,h3,h4,h5,h6,strong,b,span,a,div"
    matches = [h for h in soup.select(headings) if h.string and person_words(h.string) == words(name)]
    best = ("", "", [])
    observed_links = set()
    for h in matches:
        for card in h.parents:
            if card.name in ("html", "[document]"):
                break
            lines = list(dict.fromkeys(clean(x) for x in card.stripped_strings if clean(x)))
            lines = [x for x in lines if words(x)]
            if not lines or person_words(lines[0]) != words(name):
                break
            if len(lines) == 1:
                continue
            if sum(map(len, lines)) > 2400:
                break
            if any(person_words(x.get_text(" ")) != words(name) and not
                   (x.name != h.name and (ROLE.search(x.get_text()) or len(x.get_text()) > 120)) and not
                   re.match(r"^(position|location|categories|email|role|education)\b", x.get_text(strip=True), re.I)
                   for x in card.select("h1,h2,h3,h4,h5,h6")):
                break
            if any(x is not h and h not in x.descendants and x not in h.descendants
                   and x.name == h.name and x.get("class") == h.get("class")
                   and x.string and len(words(x.string)) >= 2 for x in card.select(h.name)):
                break
            lines = lines[1:]
            roles = [re.sub(r"^(position|role|title)\s*:?\s*", "", x, flags=re.I)
                     for x in lines if ROLE.search(x) and len(x) <= 105
                     and not re.search(r"\b(former|previous|was|joined|prior|is|worked|has)\b", x, re.I)]
            education = [sentence for x in lines
                         for sentence in re.split(r"(?<=[.!?]) +(?=[A-Z])", x)
                         if len(sentence) <= 550 and EDU.search(sentence)
                         and not re.search(r"\b(previously|prior to|worked at)\b", sentence, re.I)]
            role = roles[0] if len(set(roles)) == 1 else ""
            for x in lines:
                alt = re.search(r"\bis an? ([\w -]+?) (?:with|at|in)\b", x, re.I)
                if alt and ROLE.search(alt[1]) and words(alt[1]) != words(role):
                    role = ""
            links = sorted({profile_url(a["href"]) for a in card.select("a[href]")} - {None})
            if role or education:
                observed_links.update(links)
                if len(observed_links) > 1:
                    return "", "", sorted(observed_links)
            if require_firm:
                if not any(relationship(line, name, require_firm) == "affiliation" for line in lines):
                    continue
                education = [s for s in education if re.match(
                    re.escape(name) + r" (?:holds|earned|graduated|completed|received)\b", s, re.I)]
            if role or education:
                item = role, " · ".join(education)[:700], links
                if sum(map(bool,item[:2])) > sum(map(bool,best[:2])):
                    best = item
            if role and education:
                break
    if not require_firm and best[0] and not best[1]:
        for p in soup.select("p"):
            text = clean(p.get_text(" "))
            m = re.match(r"^(?:Mr\.? |Ms\.? )?" + re.escape(name) +
                         r" (?:is|holds) (?:an? )?(Chartered Accountant|MBA|CA)\b", text, re.I)
            if m:
                return best[0], m[1], best[2]
    return best


def related_pages(result, name, firm, urls, domain):
    """Read relevant third-party biographies as leads without granting employer trust."""
    other = {u for raw in urls if (u := public_url(raw)) and not u.lower().endswith(".pdf") and not candidate(u, firm, domain)
             and rank(u, name) == 0 and not profile_url(u)
             and publisher(u) not in AGGREGATORS
             and "ibsindia.org" not in urlsplit(u).hostname
             and not urlsplit(u).hostname.endswith("linkedin.com")}
    for url in sorted(other, key=lambda u: (len(u), u))[:2]:
        state, body = _read(url)
        result["checks"].append(dict(url=url, status=state, third_party=True))
        if not body:
            continue
        soup = BeautifulSoup(body, "html.parser")
        for node in soup.select("script,style,footer,nav,aside,form"):
            node.decompose()
        for p in soup.select("p,li"):
            text = clean(p.get_text(" ", strip=True))
            if len(text) <= 500 and same_name(text, name) and same_name(text, firm):
                result["related"].append(dict(url=url, excerpt=text, confidence="unverified", kind="Third-party page"))
                break
        # An outside bio may add education only when its own person card
        # links to the same profile as an employer card and names the firm.
        if len(result["links"]) != 1 or not result["fields"]["title"] or result["fields"]["education"]:
            continue
        _, edu, links = scoped_card(soup, name, require_firm=firm)
        if edu and links == result["links"]:
            result["fields"]["education"][url] = edu


def collect(name, firm, urls, recorded_profile=None, *, primary_only=False, hits=(), retained=()):
    domain = known_domain(firm)
    store = ACTIVE.get()
    slug = "-".join(words(name))
    result = dict(fields={"title": {}, "education": {}}, checks=[], links=[], conflict=False,
                  related=[], title_conflict=False)
    if not firm or firm.lower() == "unknown" or not re.fullmatch(r"[a-z]+(?:-[a-z]+)+", slug):
        return result
    hits = list(hits)
    recorded_profile = profile_url(recorded_profile)
    named, leads = classify(name, firm, hits)
    result["snippet_leads"] = leads
    result["named_employer_urls"] = sorted(named)
    urls = list(urls)
    indexed = routes(store, firm, name, domain) if store else []
    result["employer"] = dict(key=canonical(firm), known_domain=domain, indexed=indexed)
    urls.extend(indexed)
    pages = {u for raw in urls if (u := candidate(raw, firm, domain)) and rank(u, name) < 3}
    fallback = PATHS[domain].format(slug) if domain in PATHS else None
    if fallback:
        pages.add(fallback)
    # Named employer content can guide navigation even outside a standard route.
    pages.update(named)
    pages = {u for u in pages if not urlsplit(u).path.lower().endswith(".pdf")}
    hints = {u: 1 for u in named}
    seen = set()
    while pages and len(seen) < 5:
        url = min(pages, key=lambda u: priority(u, name, indexed, hints))
        pages.remove(url)
        seen.add(url)
        state, body = _read(url)
        check = dict(url=url, status=state, indexed=url in indexed,
                     priority=priority(url, name, indexed, hints)[0])
        result["checks"].append(check)
        if not body:
            continue
        soup = BeautifulSoup(body, "html.parser")
        if not domain and not branded(firm, url, signature(soup)):
            check["rejected"] = "unconfirmed employer alias"
            continue
        links_to_read = set(follow(soup, url, name, hints)) - seen
        if getattr(store, "economy", False):
            # Never follow a neighboring employee's biography from a team listing.
            links_to_read = {u for u in links_to_read if rank(u, name) < 3 or hints.get(u) == 0}
        pages.update(links_to_read)
        for node in soup.select("script,style,footer,nav,aside,form"):
            node.decompose()
        if url == fallback:
            role, edu, links = parse(body, name, domain)
        else:
            role, edu, links = scoped_card(soup, name)
        check["matched"] = bool(role or edu)
        result["links"] = sorted(set(result["links"] + links))
        if len(result["links"]) > 1 or (recorded_profile and links and recorded_profile not in links):
            result["conflict"] = True
            result["fields"] = {"title": {}, "education": {}}
            return resolve(name, firm, recorded_profile, result, hits)
        if role and not result["title_conflict"]:
            titles = result["fields"]["title"]
            if titles and words(role) != words(next(iter(titles.values()))):
                titles.clear()
                result["title_conflict"] = True
            elif len(titles) < 3:
                titles[url] = role
        if edu and len(result["fields"]["education"]) < 3:
            result["fields"]["education"][url] = edu
        if all(result["fields"].values()):
            # A second named page may contradict an otherwise complete first card.
            pages = {p for p in pages if p in named or priority(p, name, indexed, hints)[0] == 0}
    if primary_only:
        return resolve(name, firm, recorded_profile, result, hits)
    if store and (hits or retained):
        result["documents"] = investigate(store, name, firm, hits, retained=retained)
    if not all(result["fields"].values()) and not (
            getattr(store, "economy", False) and result["fields"]["title"] and not result["links"]):
        related_pages(result, name, firm, urls, domain)
    alumni = f"https://blog.ibsindia.org/notable-alumni-{slug}/"
    if alumni in urls and not result["fields"]["education"]:
        state, body = _read(alumni)
        result["checks"].append(dict(url=alumni, status=state))
        if body:
            soup = BeautifulSoup(body, "html.parser")
            text = clean(soup.get_text(" ", strip=True))
            if same_name(text, firm) and soup.title and same_name(soup.title.get_text(), name):
                line = next((clean(p.get_text(" ", strip=True)) for p in soup.select("p")
                             if same_name(p.get_text(), name) and EDU.search(p.get_text())), "")
                if line:
                    result["fields"]["education"][alumni] = line[:400]
    return resolve(name, firm, recorded_profile, result, hits)


def passages(bundle):
    grouped = {}
    for field, candidates in bundle["fields"].items():
        for url, text in candidates.items():
            grouped.setdefault(url, []).append(f"{field}: {text}")
    return {url: " | ".join(parts) for url, parts in grouped.items()}


def source_span(excerpt, value, field):
    # Preserve the publisher's wording when a model joins two qualifications.
    # Never allow an arbitrary gap that could hide a negation or a change of subject.
    tokens = list(re.finditer(r"[^\W_]+", excerpt, re.UNICODE))
    wanted = words(value)
    if not wanted:
        return None
    actual = [t.group().casefold() for t in tokens]
    bridges = ([], ["and", "is", "also", "a"], ["and", "her"], ["and", "his"]) if field == "education" else ([],)
    for bridge in bridges:
        length = len(wanted) + len(bridge)
        for start in range(len(actual) - length + 1):
            part = actual[start:start + length]
            if bridge:
                if not all(w in part for w in bridge):
                    continue
                positions = range(1, len(wanted))
                if not any(part == wanted[:k] + bridge + wanted[k:] for k in positions):
                    continue
            elif part != wanted:
                continue
            return excerpt[tokens[start].start():tokens[start + length - 1].end()]
    return None


def grounded(bundle, answer):
    """Never accept details from another field, a missing citation, or a different source."""
    urls = list(passages(bundle))
    accepted = {}
    if bundle["conflict"]:
        return accepted
    for field, candidates in bundle["fields"].items():
        number = answer[field + "_source"]
        value = answer[field].strip()
        if not value or not 1 <= number <= len(urls):
            continue
        url = urls[number - 1]
        excerpt = candidates.get(url)
        if not excerpt or not words(value):
            continue
        span = source_span(excerpt, value, field)
        if span and field == "education" and education_hold(span, excerpt):
            continue
        if span:
            accepted[field] = {"value": span, "url": url, "excerpt": excerpt}
    return accepted


def extract(row, bundle, predict):
    from .directory_extraction import packet

    sources = passages(bundle)
    if not sources or bundle["conflict"]:
        return
    answer = predict(packet(row, sources)).model_dump()
    bundle["extraction"] = answer
    bundle["grounded"] = grounded(bundle, answer)
    bundle["education_holds"] = education_holds(bundle)


def former_firm_mention(text, firm):
    """Keep the past-role cue and recorded employer in the same clause."""
    marker = re.compile(
        r"\b(previously|prior to joining|formerly|before joining|joins? from|previous roles?)\b", re.I)
    for sentence in re.split(r"[.!?;]\s+", text):
        for hit in marker.finditer(sentence):
            tail = sentence[hit.end():].strip()
            if hit[0].lower() in ("prior to joining", "before joining"):
                # The company immediately after "joining" is the destination.
                if re.match(re.escape(firm) + r"(?!\w)", tail, re.I):
                    continue
            prior = re.split(r"\b(?:now|currently|today)\b", tail, maxsplit=1, flags=re.I)[0]
            if same_name(prior, firm):
                return True
    return False


def change_leads(name, firm, rows):
    """A discovery hint only. A first name in a snippet never establishes identity."""
    from urllib.parse import urlsplit
    from .banker_research import clean as html_text

    if not firm:
        return []
    leads = []
    for row in rows:
        try:
            u = urlsplit(row.get("url", ""))
        except ValueError:
            continue
        if u.scheme != "https" or not u.hostname or u.netloc != u.hostname:
            continue
        domain = DOMAINS.get(firm)
        if domain and (u.hostname == domain or u.hostname.endswith("." + domain)):
            continue
        text = clean(html_text(row.get("description") or ""))
        if not former_firm_mention(text, firm):
            continue
        if same_name(text, name):
            match = "full name"
        elif same_name(text, name.split()[0]):
            match = "first name only"
        else:
            continue
        leads.append(dict(url=u._replace(query="", fragment="").geturl(), match=match,
                          excerpt=text[:450]))
    return leads[:3]
