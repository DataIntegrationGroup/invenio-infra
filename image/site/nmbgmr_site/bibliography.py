"""The Bibliography of New Mexico Geologic Publications, as GeoInfo serves it.

GeoInfo's Geologic Information Center keeps a bibliography of New Mexico geology: the 12
printed bibliographies up to 1987, and everything since compiled straight into its
database, whoever published it (NMBGMR, USGS, NMGS, journals, theses). It has no API, only
a search form (https://geoinfo.nmt.edu/search/bibliography/home.cfml) whose result pages
are one citation per table row. This module reads those pages.

Standard library only, and no Flask or Invenio: the site (author pages, catalog.py) and the
importer (scripts/seed_bibliography.py) both use it, and its tests run without Invenio.

Limits of the source, which shape everything that uses it:

- A search returns at most 500 citations (SEARCH_CAP), 50 to a page.
- Entries have no identifier, so ``entry_key`` makes one from first author, year and title.
- The author field is a substring match on the printed author list ("Kelley, S" finds
  "Kelley, Shari A." and "Kelley, Sam"); ``author_matches`` narrows to one person.
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
import urllib.parse

GEOINFO = "https://geoinfo.nmt.edu"
SEARCH = GEOINFO + "/search/bibliography/home.cfml"
HOME = SEARCH
PAGE_SIZE = 50
SEARCH_CAP = 500  # GeoInfo stops counting (and listing) at 500 results
PUBLISHERS = ("NMBGMR", "USGS", "NMGS", "Other")  # the form's publisher choices besides ANY


def search_url(author="", title="", year="", publisher="ANY", start=1):
    """A bibliography search, in the form's own parameter order. ``start`` is 1-based."""
    params = [
        ("title", title), ("author", author), ("publisher", publisher or "ANY"), ("NMcounty", "ANY"),
        ("Formation", ""), ("keyword", ""), ("SpecificYear", str(year or "")), ("FromYear", ""),
        ("ToYear", ""), ("StartRow", str(start)), ("Submit", "Search"),
    ]
    return SEARCH + "?" + urllib.parse.urlencode(params)


# ---------------------------------------------------------------------------- parsing

_ROW = re.compile(r'<tr>\s*<td style="text-indent:-1em[^"]*">(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>', re.S)
_TOTAL = re.compile(r"returned\s*<strong>\s*([\d,]+)")
_TAG = re.compile(r"<[^>]+>")
# The DOI GeoInfo prints after a citation: a link whose text is the URL itself. (A title can
# also link to its DOI; that link is the title, not this.)
_DOI_LINK = re.compile(r'<a href="https?://(?:dx\.)?doi\.org/([^"]+)">\s*https?://[^<]*</a>')
_DOI_URL = re.compile(r"^https?://(?:dx\.)?doi\.org/(.+)$", re.I)
_ABSTRACT = re.compile(r'<a href="(abstract\.cfml\?ID=\d+)">\s*\[View Abstract\]\s*</a>')
_LEAD = re.compile(r"^\s*<strong>(.*?)</strong>\s*,\s*(?:(\d{4})[a-z]?\s*,)?\s*", re.S)
_TITLE_LINK = re.compile(r'^<a href="([^"]+)">(.*?)</a>', re.S)
_IN = "<em>in:</em>"
_EDS = re.compile(r",?\s*<em>ed\(s\)</em>\s*,?")
_ISBN = re.compile(r"ISBN:\s*([0-9Xx][0-9Xx -]{8,}[0-9Xx])")
_ISSN = re.compile(r"ISSN:\s*(\d{4}-\d{3}[\dXx])")
_VOL = re.compile(r"(?:^|,)\s*v\.\s*([^,]+?)\s*(?=,|$)")
_NO = re.compile(r"(?:^|,)\s*no\.\s*([^,]+?)\s*(?=,|$)")
_PP = re.compile(r"(?:^|,)\s*pp\.\s*(.+?)\s*\.?\s*$")
# A field that names a publisher rather than a place or a piece of a title.
_ORG = re.compile(r"\b(?:Society|Association|Survey|Union|Institute|University|College|Department|Bureau|"
                  r"Agency|Press|Commission|Laboratory|Office|Service|Council|Academy|Foundation|"
                  r"Federation|Center|Centre|Museum|Company|Corporation|Inc|Ltd|Publishing|Publishers)\b")
# Where a thesis citation's degree starts: ", M.S. thesis", ", Ph.D. dissertation", ", Master's thesis"
_THESIS_AT = re.compile(r",\s*(?:(?:M\.?\s?S|M\.?\s?A|Ph\.?\s?D|B\.?\s?S|Master'?s|Doctoral|Senior|Honors)\.?\s+)?"
                        r"(?:thesis|dissertation)\b", re.I)


def text(fragment):
    """Plain text of an HTML fragment, whitespace collapsed."""
    return " ".join(html.unescape(_TAG.sub(" ", fragment or "")).replace("\xa0", " ").split())


def _clean(s):
    return text(s).strip(" ,")


def total_of(page):
    """How many citations the search found (at most SEARCH_CAP), or 0."""
    m = _TOTAL.search(page or "")
    return int(m.group(1).replace(",", "")) if m else 0


def parse_page(page):
    """(total, [entry, ...]) from a bibliography result page. A row that doesn't parse is
    left out rather than failing the page (and with it a whole author lookup)."""
    entries = []
    for left, right in _ROW.findall(page or ""):
        try:
            e = parse_row(left, right)
        except Exception:  # noqa: BLE001 - one odd citation; the rest of the page is fine
            continue
        if e:
            entries.append(e)
    return total_of(page), entries


def _absolute(href):
    href = html.unescape(href or "")
    if href.startswith("/"):
        return GEOINFO + href
    if href.startswith("abstract.cfml"):
        return GEOINFO + "/search/bibliography/" + href
    return href


def _split_container(inside):
    """'Book title, Cather, Steven M.; McIntosh, W. C.' -> ('Book title', 'Cather, ...').

    The editors come last, as "Family, Given" pairs joined by semicolons."""
    inside = inside.rstrip(" ,;")  # "Van Der Werff, Brittney;" (a stray separator)
    m = re.search(r"((?:[^,;]+,\s*[^,;]+;\s*)*[^,;]+,\s*[^,;]+)$", inside)
    if not m or m.start() == 0:
        return inside, ""
    return inside[: m.start()].rstrip(" ,"), m.group(1).strip()


def _numbers(tail):
    """Volume, issue and pages off the end of 'Publisher, Series, v. 160, no. 2, pp. 1-10.'

    Returns (rest, volume, issue, pages)."""
    out = {}
    for key, rx in (("pages", _PP), ("issue", _NO), ("volume", _VOL)):
        m = rx.search(tail)
        if m:
            out[key] = m.group(1).strip(" .,")
            tail = (tail[: m.start()] + tail[m.end():]).strip(" ,.")
    return tail.strip(" ,."), out.get("volume", ""), out.get("issue", ""), out.get("pages", "")


def parse_row(left, right=""):
    """One citation. Fields: authors (the printed list), creators ([(family, given)]), year,
    title, url (the title's link: a GeoInfo/NMGS page or the publisher's), container (the
    book or proceedings an "in:" entry is part of), editors, source (publisher and series as
    printed), volume, issue, pages, isbn, issn, doi, abstract_url, purchase_url, in_gic
    (a copy in the Geologic Information Center library), citation (the whole reference as
    plain text) and key (entry_key)."""
    m = _LEAD.match(left)
    if not m:
        return None
    authors, year = text(m.group(1)).strip(" ,;"), m.group(2) or ""
    body = left[m.end():]

    doi = next(iter(_DOI_LINK.findall(body)), "")
    abstract = _ABSTRACT.search(body)
    body = _ABSTRACT.sub("", _DOI_LINK.sub("", body))
    body = re.sub(r'<em class="smallertext">\s*</em>', "", body)
    isbn = (_ISBN.search(text(body)) or [None, ""])[1]
    issn = (_ISSN.search(text(body)) or [None, ""])[1]
    body = re.sub(r"(?:&nbsp;|\s)*IS[BS]N:\s*[0-9Xx -]+", " ", body)

    url, title = "", ""
    link = _TITLE_LINK.match(body.strip())
    if link:
        url, title = _absolute(link.group(1)), _clean(link.group(2))
        as_doi = _DOI_URL.match(url)
        if as_doi and not doi:
            doi = as_doi.group(1)
        rest = body.strip()[link.end():]
    elif _IN in body:
        title, rest = _clean(body.split(_IN, 1)[0]), body[body.index(_IN):]
    else:
        rest = None

    container = editors = source = volume = issue = pages = ""
    if rest is None:
        # No link and no "in:": "Title, Publisher, Series, v. 1, pp. 2." The publisher and
        # series are the template's last two fields before the numbers.
        plain, volume, issue, pages = _numbers(text(body).strip(" ,."))
        thesis = _THESIS_AT.search(plain)
        if thesis:
            # "Title, M.S. thesis, New Mexico State University, Las Cruces, NM": the degree,
            # school and place are the source, however many commas they take.
            title, source = plain[: thesis.start()], plain[thesis.start():].lstrip(" ,")
        else:
            # The last field is the journal or series; the one before it is a publisher only
            # when it names an organization ("American Association Petroleum Geologists,
            # Bulletin"). Otherwise it is the end of the title ("..., New Mexico, Geosphere").
            parts = [p.strip() for p in plain.split(",")]
            keep = max(1, len(parts) - 1)
            if len(parts) >= 3 and _ORG.search(parts[-2]):
                keep = len(parts) - 2
            title, source = ", ".join(parts[:keep]), ", ".join(parts[keep:])
    else:
        rest = rest.strip()
        if rest.startswith(_IN):
            rest = rest[len(_IN):]
            eds = _EDS.search(rest)
            if eds:
                container, editors = _split_container(_clean(rest[: eds.start()]))
                tail = rest[eds.end():]
            else:
                # No editors: the container runs to the publisher. Without a marker between
                # them, keep it whole and leave the source empty.
                tail = ""
                container = _clean(rest)
                container, volume, issue, pages = _numbers(container)
        else:
            tail = rest
        if tail or not container:
            source, volume, issue, pages = _numbers(_clean(tail))
        else:
            source = ""
    title = title.rstrip(" ,.")

    purchase = re.search(r'<a href="([^"]+)"[^>]*class="linkbutton"', right or "")
    entry = {
        "authors": authors,
        "creators": split_authors(authors),
        "year": year,
        "title": title,
        "url": url,
        "container": container,
        "editors": editors,
        "source": source,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "isbn": isbn.strip(),
        "issn": issn,
        "doi": html.unescape(doi).strip(),
        "abstract_url": _absolute(abstract.group(1)) if abstract else "",
        "purchase_url": _absolute(purchase.group(1)) if purchase else "",
        "in_gic": "[In" in (right or "") and "GIC]" in (right or ""),
        "citation": re.sub(r"\s+([,.])", r"\1", ", ".join(p for p in (authors, year, text(body).strip(" ,")) if p)),
    }
    entry["key"] = entry_key(entry)
    return entry


# ---------------------------------------------------------------------------- names

_INITIALS = re.compile(r"^(?:[A-Z]\.?\s*-?)+$")
# A given name as the bibliography prints one: initials, or a first name with initials after it.
_GIVEN = re.compile(r"^(?:[A-Z]\.?\s*-?)+$|^[A-Z][a-z\u00e0-\u00ff'-]+\.?(?:\s+(?:[A-Z]\.?\s*)+)?$")


def fold(s):
    """Accents off, case folded: 'Doña' -> 'dona'."""
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


def _person(piece):
    """'Kelley, Shari A.' or 'Shari A. Kelley' -> ('Kelley', 'Shari A.')."""
    piece = re.sub(r",?\s+(?:Jr|Sr|II|III|IV)\.?$", "", piece.strip(" ,;"))
    if "," in piece:
        family, given = piece.split(",", 1)
        return family.strip(" ."), given.strip()
    tokens = piece.split()
    if len(tokens) == 1:
        return tokens[0].rstrip("."), ""
    return tokens[-1].rstrip("."), " ".join(tokens[:-1])


def split_authors(raw):
    """[(family, given)] from the bibliography's author list, which comes as
    'Abbott, John C.; Goodwin, Laurel B.', 'Aslan, A., Karlstrom, K.E., Crossey, L.J.',
    'Domitrovic, Anna' or 'Bruce D. Allen and Snir Attia'."""
    raw = re.sub(r",?\s*et\.?\s*al\.?", "", raw or "").strip(" ,;")
    if not raw:
        return []
    if ";" in raw:
        return [_person(p) for p in raw.split(";") if p.strip()]
    parts = [p.strip() for p in raw.split(",")]
    # "Family, Given, Family, Given": an even count, every other part a given name
    # ("A.", "K.E.", "Anna", "Shari A.") and the rest bare family names.
    paired = (len(parts) % 2 == 0 and not re.search(r"\band\b|&", raw)
              and all(_GIVEN.match(p) for p in parts[1::2])
              and not any(_INITIALS.match(p) for p in parts[0::2]))
    if paired:
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts), 2)]
    pieces = [p for p in re.split(r",\s*(?:and\s+)?|\s+and\s+|\s*&\s*", raw) if p.strip()]
    return [_person(p) for p in pieces]


def _tokens(given):
    """'Shari A.' -> ('shari', 'a'); 'S.A.' -> ('s', 'a')."""
    return tuple(t for t in (fold(w).strip(".,()") for w in (given or "").replace(".", ". ").replace("-", " ").split()) if t)


def _compatible(a, b):
    """Two given names could be the same person's: position by position the same word, or an
    initial of it; one may stop early ('s' ~ 'shari a', 'shari' ~ 's a')."""
    for x, y in zip(a, b):
        if x == y:
            continue
        if (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y)):
            continue
        return False
    return True


def parse_name(name):
    """('Kelley', 'Shari A.') from an author page name ('Kelley, Shari A.' or 'Shari Kelley')."""
    return _person(name or "")


def author_matches(person, name):
    """Whether one bibliography author (family, given) is the author ``name``. The family
    names must match exactly (accents and case aside) and the given names fit each other;
    a bare family name on either side matches only another bare family name."""
    family, given = parse_name(name)
    if fold(person[0]) != fold(family):
        return False
    a, b = _tokens(person[1]), _tokens(given)
    if not a or not b:
        return not a and not b
    return _compatible(a, b)


def query_name(name):
    """What to type in GeoInfo's author box for ``name``: 'Kelley, S' (substring match)."""
    family, given = parse_name(name)
    initial = _tokens(given)[:1]
    return f"{family}, {initial[0][0].upper()}" if initial else family


# ---------------------------------------------------------------------------- identity

def norm_title(title):
    """Letters and digits only, lower case, accents off: for comparing titles."""
    return re.sub(r"[^a-z0-9]+", "", fold(title))


def entry_key(entry):
    """A stable identifier for a citation (GeoInfo gives none): first author's family name,
    year, title and where it appeared (container or source, volume, pages), hashed; 16 hex
    digits. The venue is part of it because the bibliography lists one abstract once per
    place it was printed (the NMGS spring meeting volume and New Mexico Geology)."""
    first = (entry.get("creators") or [("", "")])[0][0]
    venue = norm_title(entry.get("container") or entry.get("source") or "")[:80]
    basis = "|".join((fold(first), entry.get("year") or "", norm_title(entry.get("title"))[:160], venue,
                      fold(entry.get("volume") or ""), fold(entry.get("pages") or "")))
    return hashlib.sha1(basis.encode()).hexdigest()[:16]


_SERIES_SUFFIX = re.compile(r"\s*\([^()]*\d[^()]*\)\s*$")  # "Title (Bulletin 29)" on catalog records


def work_key_of(family, year, title):
    """The work a citation is a printing of: first author's family name, year and title.
    The bibliography lists one abstract once per place it was printed (the NMGS spring
    meeting volume, then New Mexico Geology); those share a work key, not an entry_key."""
    basis = "|".join((fold(family or ""), (year or "")[:4], norm_title(_SERIES_SUFFIX.sub("", title or ""))[:160]))
    return hashlib.sha1(basis.encode()).hexdigest()[:16]


def work_key(entry):
    first = (entry.get("creators") or [("", "")])[0][0]
    return work_key_of(first, entry.get("year"), entry.get("title"))


def _printing_rank(e):
    """Which printing of a work stands for it: a Bureau publication (the catalog has it),
    then one with a DOI, a title link, an abstract link."""
    return (is_bureau(e), bool(e.get("doi")), bool(e.get("url")), bool(e.get("abstract_url")))


def group_printings(entries):
    """[[primary, other printings...], ...]: the entries grouped by work_key, the best
    printing first (_printing_rank), groups in first-seen order."""
    groups = {}
    for e in entries:
        groups.setdefault(work_key(e), []).append(e)
    return [sorted(g, key=_printing_rank, reverse=True) for g in groups.values()]


def link(entry):
    """The best link for a citation: its DOI, else its title link (GeoInfo, NMGS or the
    publisher), else its abstract on GeoInfo, else None."""
    if entry.get("doi"):
        return "https://doi.org/" + entry["doi"]
    return entry.get("url") or entry.get("abstract_url") or None


def is_bureau(entry):
    """Whether a citation is a Bureau publication the catalog imports from GeoInfo: an
    NMBGMR DOI (10.58799) or a GeoInfo publications page."""
    return (entry.get("doi") or "").lower().startswith("10.58799/") or "geoinfo.nmt.edu/publications/" in (entry.get("url") or "")


# ---------------------------------------------------------------------------- author pages

def best_copies(rows):
    """One citation per entry_key: the bibliography enters some citations two or three times,
    not always with the same links, so keep the copy with a DOI, then a title link, then an
    abstract link. First-seen order."""
    best = {}
    for e in rows:
        score = (bool(e.get("doi")), bool(e.get("url")), bool(e.get("abstract_url")))
        if e["key"] not in best or score > best[e["key"]][0]:
            best[e["key"]] = (score, e)
    return [e for _, e in best.values()]


def pick_entries(rows, name):
    """The citations naming ``name``, one per work: repeated entries (best_copies) and
    printings of the same work (group_printings) count once."""
    named = best_copies(e for e in rows if any(author_matches(p, name) for p in e["creators"]))
    return [g[0] for g in group_printings(named)]


def not_held(entries, held):
    """The entries that aren't records the page already shows. ``held``: one dict per record,
    {"dois", "urls", "title", "key"}. The same publication matches on its DOI, its GeoInfo
    (or other) page URL, its bibliography key or its title, letters and digits only."""
    dois = {d.lower() for h in held for d in h.get("dois") or [] if d}
    urls = {u.lower().rstrip("/") for h in held for u in h.get("urls") or [] if u}
    titles = {norm_title(h.get("title")) for h in held} - {""}
    keys = {h.get("key") for h in held} - {None, ""}
    return [e for e in entries
            if e["key"] not in keys
            and not (e.get("doi") and e["doi"].lower() in dois)
            and not (e.get("url") and e["url"].lower().rstrip("/") in urls)
            and norm_title(e.get("title")) not in titles]


def work(e, record_url=None):
    """One line of an author page's "Published elsewhere" list: citation parts and links."""
    numbers = ", ".join(p for p in (f"v. {e['volume']}" if e.get("volume") else "",
                                    f"no. {e['issue']}" if e.get("issue") else "",
                                    f"p. {e['pages']}" if e.get("pages") else "") if p)
    where = e.get("container") or e.get("source") or ""
    source = e.get("source") or "" if e.get("container") else ""
    return {
        "title": e.get("title") or e.get("citation") or "",
        "year": e.get("year") or "",
        "authors": e.get("authors") or "",
        "where": where,
        # The publisher and series, unless the container already says them (NMGS guidebooks
        # print "New Mexico Geological Society, Guidebook, 74th Field Conference" twice).
        "source": source if source and norm_title(source) not in norm_title(where) else "",
        "numbers": numbers,
        "link": link(e),
        "doi": e.get("doi") or "",
        "abstract_url": e.get("abstract_url") or "",
        "purchase_url": e.get("purchase_url") or "",
        "in_gic": bool(e.get("in_gic")),
        "record_url": record_url,
    }
