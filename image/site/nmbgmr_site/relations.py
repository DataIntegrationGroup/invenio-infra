"""Container and item links on record pages, both ways ("Part of" / "Contents" / "In this issue").

An article, abstract or chapter is linked to its container by one entry in Related works:
*Is part of* the container's DOI or address. Until now only that one record showed the
link, so an item didn't lead to its siblings and the container didn't list its items unless
someone also added *Has part* entries to it by hand. This reads the links from whichever end
has them, so one *Is part of* on the item is enough:

- Part of: the records this one *Is part of* (or that list it with *Has part*), found by
  DOI, doi.org link, alternate identifier (GeoInfo page) or repository address.
- Contents: the records that are *part of* this one, or that it *Has part*.
- In this issue: other articles of the same journal volume and issue (New Mexico Geology,
  Earth Matters, Isochron/West), which have no issue record of their own.

Query building takes plain values (tested in image/site/tests/test_relations.py); the
searches run in ``record_links`` with the visitor's identity, so restricted records stay
hidden.
"""

import re

PART_OF = ("ispartof",)
HAS_PART = ("haspart",)
MAX_ITEMS = 50
_DOI_URL = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)
_RECORD_ID = re.compile(r"[a-z0-9]{5}-[a-z0-9]{5}")


def quote(value):
    """A value as a quoted query-string term."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def own_identifiers(record, landing_url=None):
    """Every way another record may point at this one: DOI (bare and as a doi.org link),
    alternate identifiers (the GeoInfo page) and the repository address."""
    out = []
    doi = ((record.get("pids") or {}).get("doi") or {}).get("identifier")
    if doi:
        out += [doi, "https://doi.org/" + doi, "http://doi.org/" + doi, "https://dx.doi.org/" + doi]
    for i in (record.get("metadata") or {}).get("identifiers") or []:
        if i.get("identifier"):
            out.append(i["identifier"])
    if landing_url:
        out.append(landing_url)
    if out and record.get("id"):
        # Some items name their container by its bare record id. (Only alongside the others:
        # pages always pass the address, and a bare id alone shouldn't start a search.)
        out.append(record["id"])
    return list(dict.fromkeys(out))


def related(record, relations):
    """Identifiers this record lists in Related works with one of ``relations``."""
    return [r["identifier"] for r in (record.get("metadata") or {}).get("related_identifiers") or []
            if (r.get("relation_type") or {}).get("id") in relations and r.get("identifier")]


def find_query(identifiers):
    """Records known by any of these identifiers (DOI, alternate identifier, address)."""
    terms = []
    for ident in identifiers:
        bare = _DOI_URL.sub("", ident)
        if bare != ident or bare.startswith("10."):
            terms.append(f"pids.doi.identifier:{quote(bare)}")
        terms.append(f"metadata.identifiers.identifier:{quote(ident)}")
        m = re.search(r"/records/([a-z0-9]{5}-[a-z0-9]{5})(?:[/?#]|$)", ident)
        if m:
            terms.append(f"id:{quote(m.group(1))}")
        elif _RECORD_ID.fullmatch(ident):
            terms.append(f"id:{quote(ident)}")
    return " OR ".join(dict.fromkeys(terms))


def pointing_query(identifiers, relations):
    """Records that list one of ``identifiers`` in Related works with one of ``relations``."""
    if not identifiers:
        return ""
    ids = " OR ".join(quote(i) for i in identifiers)
    rels = " OR ".join(relations)
    return (f"(metadata.related_identifiers.identifier:({ids}) AND "
            f"metadata.related_identifiers.relation_type.id:({rels}))")


def issue_query(record):
    """Other articles of the same journal issue, or "" when the record isn't one."""
    j = (record.get("custom_fields") or {}).get("journal:journal") or {}
    if not j.get("title") or not j.get("issue"):
        return ""
    q = f"custom_fields.journal\\:journal.title.keyword:{quote(j['title'])} AND custom_fields.journal\\:journal.issue:{quote(j['issue'])}"
    if j.get("volume"):
        q += f" AND custom_fields.journal\\:journal.volume:{quote(j['volume'])}"
    return q


def issue_label(record):
    j = (record.get("custom_fields") or {}).get("journal:journal") or {}
    parts = [j.get("title")] + ([f"v. {j['volume']}"] if j.get("volume") else []) + [f"no. {j['issue']}"]
    return ", ".join(p for p in parts if p)


def either(*queries):
    queries = [q for q in queries if q]
    return " OR ".join(f"({q})" for q in queries)


def without(query, record_id):
    return f"({query}) AND NOT id:{quote(record_id)}" if query and record_id else query


def link_queries(record, landing_url=None):
    """{"part_of", "contents", "issue"}: the search query of each group ("" when none)."""
    mine = own_identifiers(record, landing_url)
    rid = record.get("id")
    part_of = either(find_query(related(record, PART_OF)), pointing_query(mine, HAS_PART))
    contents = either(pointing_query(mine, PART_OF), find_query(related(record, HAS_PART)))
    return {"part_of": without(part_of, rid), "contents": without(contents, rid),
            "issue": without(issue_query(record), rid)}


def _norm(value):
    """An identifier as compared: no doi.org prefix, no trailing slash, lower case."""
    return _DOI_URL.sub("", str(value or "").strip()).rstrip("/").lower()


def _names(hit):
    """Every normalized way to point at a search hit."""
    out = {_norm(i) for i in own_identifiers(hit)}
    return out | {_norm(hit["id"])} if hit.get("id") else out


def _points_at(values, hit):
    """Whether one of ``values`` names ``hit`` exactly (by DOI, identifier, id or address)."""
    names, rid = _names(hit), hit.get("id")
    for v in values:
        n = _norm(v)
        if n in names or (rid and re.search(rf"/records/{re.escape(rid)}(?:[/?#]|$)", str(v))):
            return True
    return False


def is_linked(key, record, hit, landing_url=None):
    """Whether a search hit really belongs in the ``key`` group of ``record``.

    The queries are phrase matches on analyzed text, so "…/memoirs/50/" also finds
    "…/memoirs/50/A/" (Memoir 50A's siblings showed as its containers). This checks the
    link exactly. Citation-only bibliography records are citations, not holdings: left out."""
    if ((hit.get("custom_fields") or {}).get("nmbgmr:bibliography") or {}).get("key"):
        return False
    if key == "issue":
        return True
    mine = own_identifiers(record, landing_url)
    if key == "part_of":
        return (_points_at(related(record, PART_OF), hit)
                or _points_at(related(hit, HAS_PART), record) or _in(related(hit, HAS_PART), mine))
    return (_points_at(related(hit, PART_OF), record) or _in(related(hit, PART_OF), mine)
            or _points_at(related(record, HAS_PART), hit))


def _in(values, identifiers):
    wanted = {_norm(i) for i in identifiers}
    return any(_norm(v) in wanted for v in values)


def _hit(h):
    md = h.get("metadata") or {}
    cf = h.get("custom_fields") or {}
    meta = " ".join(x for x in (cf.get("nmbgmr:series"), cf.get("nmbgmr:number")) if x)
    return {"id": h.get("id"), "title": md.get("title") or h.get("id"),
            "year": (md.get("publication_date") or "")[:4], "meta": meta}


def record_links(record, landing_url=None):
    """[{key, label, items, total, search}] for the record page, empty groups left out."""
    from flask import current_app, g
    from invenio_rdm_records.proxies import current_rdm_records_service as records

    queries = link_queries(record, landing_url)
    labels = {"part_of": "Part of", "contents": "Contents", "issue": "In this issue"}
    sorts = {"part_of": "published-desc", "contents": "number", "issue": "number"}
    groups, seen = [], {record.get("id")}
    for key in ("part_of", "contents", "issue"):
        q = queries[key]
        if not q:
            continue
        try:
            result = records.search(g.identity, params={"q": q, "size": MAX_ITEMS, "sort": sorts[key]})
            found = list(result.hits)
            hits = [h for h in found if h.get("id") not in seen and is_linked(key, record, h, landing_url)]
        except Exception:  # noqa: BLE001 - a bad query must not break the record page
            current_app.logger.exception("record links: %s query failed for %s", key, record.get("id"))
            continue
        if not hits:
            continue
        seen.update(h.get("id") for h in hits)
        label = labels[key] if key != "issue" else f"{labels[key]} ({issue_label(record)})"
        groups.append({"key": key, "label": label, "items": [_hit(h) for h in hits],
                       # When the search returned everything, count what was kept.
                       "total": len(hits) if result.total <= len(found) else result.total, "search": q})
    return groups
