"""The Bureau's own citation style, shown first in a record page's Citation box.

InvenioRDM's citations come from CSL styles (APA, Chicago, ...) fed by the record's core
metadata. CSL has no place for the NMBGMR series and number (custom fields), and imported
titles end in "(Memoir 50A)", so the APA citation of a Bureau publication read
"Broadhead, R. F. (2017). Energy and mineral resources of New Mexico: Petroleum geology
(Memoir 50A). New Mexico Bureau of Geology and Mineral Resources." with no series, and with
the repository address instead of the DOI when the record has none. GeoInfo and the
Bibliography print "Authors, year, Title: Publisher, Series Number. DOI", which is what the
How to cite page (app_data/pages/cite.html) asks for. This builds that from the record.

Plain values in, plain values out (no Invenio imports), so it is tested without Invenio
(image/site/tests/test_citation.py).
"""

import re

DOI_RESOLVER = "https://doi.org/"
DEFAULT_PUBLISHER = "New Mexico Bureau of Geology and Mineral Resources"
# Imported titles end in "(<series> <number>)": the citation states the series itself.
_TITLE_SERIES = re.compile(r"\s*\([^()]*\d[^()]*\)\s*$")
_INITIAL_SPLIT = re.compile(r"[\s.]+")


def initials(given):
    """'Virginia T.' -> 'V. T.', 'J.-P.' -> 'J.-P.', '' -> ''."""
    out = []
    for part in _INITIAL_SPLIT.split(given or ""):
        if not part:
            continue
        if "-" in part:
            out.append("-".join(p[0] + "." for p in part.split("-") if p))
        else:
            out.append(part[0] + ".")
    return " ".join(out)


def person_name(person_or_org):
    """A creator as cited: 'Family, G. I.' for people, the name for organizations."""
    p = person_or_org or {}
    if p.get("type") == "organizational" or not p.get("family_name"):
        return (p.get("name") or "").strip()
    given = initials(p.get("given_name"))
    return f"{p['family_name'].strip()}, {given}" if given else p["family_name"].strip()


def join_names(names):
    """['A', 'B', 'C'] -> 'A, B, and C'; two names -> 'A, and B' (GeoInfo's style keeps
    the comma, since each name already ends in initials)."""
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def doi_of(record):
    """The record's DOI (pids.doi, or a DOI in metadata.identifiers), or None."""
    doi = ((record.get("pids") or {}).get("doi") or {}).get("identifier")
    if doi:
        return doi.strip()
    for i in (record.get("metadata") or {}).get("identifiers") or []:
        if i.get("scheme") == "doi" and i.get("identifier"):
            return i["identifier"].strip()
    return None


def permanent_url(record, landing_url=None):
    """https://doi.org/<doi> when the record has a DOI, else the landing page."""
    doi = doi_of(record)
    if doi:
        return doi if doi.lower().startswith("http") else DOI_RESOLVER + doi
    return landing_url


def _title(md, cf):
    title = (md.get("title") or "").strip()
    if cf.get("nmbgmr:series"):
        title = _TITLE_SERIES.sub("", title)
    return title


def _end(text):
    """Text that ends a sentence-like segment: no doubled punctuation."""
    text = text.rstrip()
    return text if text[-1:] in ".?!" else text + "."


def _journal(cf):
    j = cf.get("journal:journal") or {}
    if not j.get("title"):
        return None
    parts = [j["title"].strip()]
    if j.get("volume"):
        parts.append(f"v. {j['volume']}")
    if j.get("issue"):
        parts.append(f"no. {j['issue']}")
    if j.get("pages"):
        parts.append(f"p. {j['pages']}")
    return ", ".join(parts)


def bureau_citation(record, landing_url=None):
    """(citation text, permanent URL) for a record (API or UI dump), or (None, None) when
    it lacks a title. The URL is the DOI when there is one, so it is never the repository's
    own address for a record that has a DOI."""
    md = record.get("metadata") or {}
    cf = record.get("custom_fields") or {}
    title = _title(md, cf)
    if not title:
        return None, None
    authors = join_names(person_name(c.get("person_or_org")) for c in md.get("creators") or [])
    year = (md.get("publication_date") or "")[:4]
    head = ", ".join(x for x in (authors, year) if x)

    journal = _journal(cf)
    j_title = ((cf.get("journal:journal") or {}).get("title") or "").strip()
    if j_title and j_title.lower() in title.lower():
        journal = None  # the record is the volume itself ("31st ...: Program and Abstracts")
    if journal:
        source = journal
    else:
        publisher = (md.get("publisher") or DEFAULT_PUBLISHER).strip()
        series = cf.get("nmbgmr:series")
        number = cf.get("nmbgmr:number")
        if series and series != "Other" and not re.match(r"v\d+n\d+", str(number or "")):
            source = f"{publisher}, {series}{' ' + str(number) if number else ''}"
        else:
            source = publisher

    title_part = title.rstrip(" .:")
    text = f"{head}, {title_part}: {source}" if head else f"{title_part}: {source}"
    return _end(text), permanent_url(record, landing_url)
