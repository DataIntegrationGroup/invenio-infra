"""Metadata import: a DOI (DataCite JSON) or MARCXML -> an InvenioRDM draft.

InvenioRDM exports DataCite and MARCXML (record pages' Export menu, OAI-PMH) but has no
import for either: its REST API takes only its own JSON (and RO-Crate). This module maps both
formats to that JSON. The page ``/uploads/import`` (views.import_page) and
``scripts/import_metadata.py`` use it to create drafts, which then go through the deposit
form and community review like any other upload.

    fetch_doi(doi)          DataCite JSON for a DOI: DataCite's REST API, else doi.org
                            content negotiation (which also answers for Crossref DOIs)
    from_datacite(attrs)    DataCite JSON -> draft dict
    from_marcxml(xml)       MARCXML (one record, a collection or an OAI-PMH response) ->
                            list of draft dicts

Everything here takes plain values and needs no Invenio, so it is tested without it
(tests/test_metadata_import.py). The drafts carry no files (``files.enabled`` False): the
depositor turns that off in the form to upload a PDF.
"""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

USER_AGENT = "nmbgmr-invenio-metadata-import/1.0"
DATACITE_API = "https://api.datacite.org/dois/"
DOI_RESOLVER = "https://doi.org/"
DATACITE_JSON = "application/vnd.datacite.datacite+json"
MARC_NS = "http://www.loc.gov/MARC21/slim"
MAX_XML_BYTES = 20 * 1024 * 1024

_DOI = re.compile(r"\b(10\.\d{4,9}/\S+)", re.I)
_ORCID = re.compile(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])")
_ROR = re.compile(r"(?:https?://)?ror\.org/(0\w{6}\d{2})$")
_EDTF = re.compile(r"^\d{4}(?:-\d{2}(?:-\d{2})?)?(?:/\d{4}(?:-\d{2}(?:-\d{2})?)?)?$")
_YEAR = re.compile(r"(1[5-9]\d\d|20\d\d)")
_COUNTY = re.compile(r"([A-Z][\wñ ]+?) County\s*(?:\(N\.\s?M\.\)|\(New Mexico\)|,\s*N(?:ew)?\.?\s?M(?:exico|\.))")
_TAGS = re.compile(r"<[^>]+>")


# ------------------------------------------------------------------------ shared


def normalize_doi(text):
    """'https://doi.org/10.58799/OFR-437', 'doi:10.58799/ofr-437 ' -> '10.58799/OFR-437'."""
    if not text:
        return None
    m = _DOI.search(urllib.parse.unquote(text.strip()))
    return m.group(1).rstrip(".,;") if m else None


def _orcid(value):
    m = _ORCID.search(value or "")
    return m.group(1) if m else None


def _clean(text):
    """Trim ISBD punctuation MARC leaves at the end of fields (' /', ' :', ',', '.')."""
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\s*[/:;,=]\s*$", "", text)
    # A final period, but not one ending an initial ("Paul W.") or an abbreviation ("Inc.").
    if text.endswith(".") and not re.search(r"(?:\b[A-Z]|\b(?:Inc|Co|Ltd|Corp|etc|Jr|Sr|U\.S|N\.M))\.$", text):
        text = text[:-1]
    return text.strip()


def _paragraphs(text):
    """Plain text (or HTML, even escaped twice as Invenio's MARCXML has it) -> safe HTML."""
    text = html.unescape(html.unescape(text or ""))
    if _TAGS.search(text):
        text = re.sub(r"</(?:p|div|li|h\d)>|<br\s*/?>", "\n\n", text, flags=re.I)
        text = _TAGS.sub("", text)
    parts = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "".join(f"<p>{html.escape(p, quote=False)}</p>" for p in parts if p)


def person(name=None, *, given=None, family=None, kind="personal", orcid=None, ror=None,
           affiliations=()):
    """An Invenio creator/contributor: {"person_or_org": {...}, "affiliations": [...]}."""
    name = _clean(name or "")
    if kind == "personal":
        if not family:
            family, _, given2 = name.partition(",")
            if not given2 and " " in family.strip() and not given:
                # "Paul W. Bauer": the last word is the family name.
                given2, _, family = family.strip().rpartition(" ")
            given = given or given2
        p = {"type": "personal", "family_name": _clean(family), "given_name": _clean(given or "")}
        p = {k: v for k, v in p.items() if v}
        if orcid:
            p["identifiers"] = [{"scheme": "orcid", "identifier": orcid}]
    else:
        p = {"type": "organizational", "name": name}
        if ror:
            p["identifiers"] = [{"scheme": "ror", "identifier": ror}]
    out = {"person_or_org": p}
    affs = []
    for a in affiliations:
        a = _clean(a)
        if a and a not in affs:
            affs.append(a)
    if affs:
        out["affiliations"] = [{"name": a} for a in affs]
    return out


def counties_in(texts, counties):
    """New Mexico counties named in subjects/places ('Socorro County (N.M.)')."""
    wanted = {c.lower(): c for c in counties}
    found = []
    for t in texts:
        for m in _COUNTY.finditer(t or ""):
            c = wanted.get(m.group(1).strip().lower())
            if c and c not in found:
                found.append(c)
    return found


def match_series(text, series, publisher=""):
    """('Open-file Report', '437') when text names a Bureau series and number, else None.

    Only for the Bureau's own publications: another publisher's "Bulletin 33" isn't ours."""
    if not text or "new mexico bureau of" not in (publisher or "").lower():
        return None
    for s in sorted(series, key=len, reverse=True):
        if s == "Other":
            continue
        m = re.search(rf"\b{re.escape(s)}[\s;,]*(?:no\.\s*|number\s*)?([0-9][\w.-]*)", text, re.I)
        if m:
            return s, m.group(1).rstrip(".")
    return None


def box_polygon(west, east, south, north):
    w, e, s, n = (float(v) for v in (west, east, south, north))
    if not (-180 <= w <= 180 and -180 <= e <= 180 and -90 <= s <= 90 and -90 <= n <= 90) or w == e or s == n:
        return None
    return [[[w, s], [e, s], [e, n], [w, n], [w, s]]]


def _wkt(polygons):
    def poly(p):
        return "(" + ", ".join("(" + ", ".join(f"{x} {y}" for x, y in r) + ")" for r in p) + ")"
    if len(polygons) == 1:
        return "POLYGON" + poly(polygons[0])
    return "MULTIPOLYGON(" + ", ".join(poly(p) for p in polygons) + ")"


def _point_square(lon, lat, half=0.0005):
    """~100 m square around a point, as scripts/seed_photoarchive.py does, so map search finds it."""
    return [[[lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half],
             [lon - half, lat + half], [lon - half, lat - half]]]


def _edtf(value):
    """An EDTF date Invenio accepts, from '2019-05-01T00:00:00Z', '2019', '2001/2003'."""
    value = (value or "").strip()
    value = re.sub(r"T[\d:.]+(?:Z|[+-]\d\d:?\d\d)?", "", value)
    if _EDTF.match(value):
        return value
    m = _YEAR.search(value)
    return m.group(1) if m else None


# Rights: an SPDX/Creative Commons license becomes a vocabulary entry; anything else is kept
# as free text with its link (an unknown vocabulary id would make the draft fail to save).
_CC = re.compile(r"creativecommons\.org/licenses/([a-z-]+)/(\d\.\d)", re.I)
_CC0 = re.compile(r"creativecommons\.org/publicdomain/zero/1\.0|^cc0", re.I)
_SPDX_OK = re.compile(r"^(?:cc-by(?:-sa|-nd|-nc|-nc-sa|-nc-nd)?-[1-4]\.0|cc0-1\.0|mit|apache-2\.0|"
                      r"gpl-[23]\.0-(?:only|or-later)|bsd-[23]-clause|odbl-1\.0|odc-by-1\.0|pddl-1\.0)$")


def rights(text=None, uri=None, spdx=None):
    spdx = (spdx or "").lower()
    if not spdx and uri:
        if _CC0.search(uri):
            spdx = "cc0-1.0"
        elif (m := _CC.search(uri)):
            spdx = f"cc-{m.group(1).lower()}-{m.group(2)}"
    if _SPDX_OK.match(spdx):
        return {"id": spdx}
    if not text:
        return None
    r = {"title": {"en": _clean(text)}}
    if uri and uri.startswith(("http://", "https://")):
        r["link"] = uri
    return r


# MARC (ISO 639-2/B) and two-letter codes -> the ISO 639-3 ids of Invenio's languages.
_LANG = {"en": "eng", "es": "spa", "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "nl": "nld",
         "zh": "zho", "ja": "jpn", "ru": "rus", "ar": "ara", "nv": "nav", "fre": "fra", "ger": "deu",
         "chi": "zho", "dut": "nld", "cze": "ces", "gre": "ell", "per": "fas", "rum": "ron", "slo": "slk",
         "wel": "cym", "ice": "isl", "alb": "sqi", "may": "msa", "arm": "hye", "baq": "eus", "geo": "kat"}


def language(code):
    code = (code or "").strip().lower().split("-")[0]
    if code in ("", "und", "zxx", "mul", "|||", "   "):
        return None
    code = _LANG.get(code, code)
    return {"id": code} if re.fullmatch(r"[a-z]{3}", code) else None


# Identifier schemes Invenio accepts (RDM_RECORDS_IDENTIFIERS_SCHEMES), by DataCite/MARC name.
_SCHEMES = {"doi": "doi", "url": "url", "isbn": "isbn", "issn": "issn", "eissn": "eissn", "lissn": "lissn",
            "handle": "handle", "hdl": "handle", "ark": "ark", "arxiv": "arxiv", "purl": "purl", "urn": "urn",
            "igsn": "igsn", "pmid": "pmid", "bibcode": "ads", "ean13": "ean13", "lsid": "lsid", "upc": "upc",
            "w3id": "w3id", "istc": "istc", "uri": "url"}
_RELATIONS = {"iscitedby", "cites", "issupplementto", "issupplementedby", "iscontinuedby", "continues",
              "isdescribedby", "describes", "hasmetadata", "ismetadatafor", "hasversion", "isversionof",
              "isnewversionof", "ispreviousversionof", "ispartof", "haspart", "ispublishedin",
              "isreferencedby", "references", "isdocumentedby", "documents", "iscompiledby", "compiles",
              "isvariantformof", "isoriginalformof", "isidenticalto", "isreviewedby", "reviews",
              "isderivedfrom", "issourceof", "isrequiredby", "requires", "isobsoletedby", "obsoletes"}
_ROLES = {"contactperson", "datacollector", "datacurator", "datamanager", "distributor", "editor",
          "hostinginstitution", "producer", "projectleader", "projectmanager", "projectmember",
          "registrationagency", "registrationauthority", "relatedperson", "researcher", "researchgroup",
          "rightsholder", "sponsor", "supervisor", "workpackageleader", "other"}
_DATE_TYPES = {"accepted", "available", "collected", "copyrighted", "created", "issued", "other",
               "submitted", "updated", "valid", "withdrawn"}
_DESC_TYPES = {"abstract": "abstract", "methods": "methods", "seriesinformation": "series-information",
               "tableofcontents": "table-of-contents", "technicalinfo": "technical-info", "other": "other"}
_TITLE_TYPES = {"alternativetitle": "alternative-title", "subtitle": "subtitle",
                "translatedtitle": "translated-title", "other": "other"}

# DataCite resourceTypeGeneral -> this site's resource types (app_data/vocabularies/resource_types.yaml).
_TYPES = {"audiovisual": "video", "book": "publication-book", "bookchapter": "publication-section",
          "collection": "other", "computationalnotebook": "software-computationalnotebook",
          "conferencepaper": "publication-conferencepaper",
          "conferenceproceeding": "publication-conferenceproceeding", "datapaper": "publication-datapaper",
          "dataset": "dataset", "dissertation": "publication-dissertation", "event": "event",
          "image": "image", "instrument": "instrument", "interactiveresource": "other",
          "journal": "publication-journal", "journalarticle": "publication-article", "model": "model",
          "outputmanagementplan": "publication-datamanagementplan", "peerreview": "publication-peerreview",
          "physicalobject": "physicalobject", "preprint": "publication-preprint", "project": "project",
          "report": "publication-report", "service": "other", "software": "software", "sound": "audio",
          "standard": "publication-standard", "studyregistration": "publication-studyregistration",
          "text": "publication", "workflow": "workflow", "other": "other"}


def resource_type(general, specific=""):
    specific = (specific or "").lower()
    if re.search(r"\bmaps?\b", specific):
        return "image-map"
    if general and general.lower() == "text":
        for word, rid in (("report", "publication-report"), ("article", "publication-article"),
                          ("thesis", "publication-dissertation"), ("dissertation", "publication-dissertation"),
                          ("book", "publication-book"), ("chapter", "publication-section")):
            if word in specific:
                return rid
    return _TYPES.get((general or "").lower(), "other")


_COMMUNITY_URL = re.compile(r"/communities/[^/]+/?$")


def _related(identifier, kind, relation, rtype=None):
    scheme = _SCHEMES.get((kind or "").lower())
    relation = (relation or "").lower()
    if not identifier or not scheme or relation not in _RELATIONS:
        return None
    if scheme == "url" and _COMMUNITY_URL.search(identifier):
        return None  # another InvenioRDM's community page: says nothing about the work here
    if scheme == "doi":
        identifier = normalize_doi(identifier) or identifier
    r = {"identifier": identifier.strip(), "scheme": scheme, "relation_type": {"id": relation}}
    if rtype:
        r["resource_type"] = {"id": resource_type(rtype)}
    return r


def _dedupe(items, key=lambda x: json.dumps(x, sort_keys=True)):
    seen, out = set(), []
    for i in items:
        k = key(i)
        if i and k not in seen:
            seen.add(k)
            out.append(i)
    return out


def _draft(meta, custom_fields, doi=None, metadata_only=True):
    meta = {k: v for k, v in meta.items() if v not in (None, "", [], {})}
    return {
        "pids": {"doi": {"identifier": doi, "provider": "external"}} if doi else {},
        "access": {"record": "public", "files": "public"},
        "files": {"enabled": not metadata_only},
        "metadata": meta,
        "custom_fields": {k: v for k, v in custom_fields.items() if v not in (None, "", [])},
    }


def _bureau_fields(cf, series_texts, subjects_places, publisher, series, counties):
    for t in series_texts:
        m = match_series(t, series, publisher)
        if m:
            cf["nmbgmr:series"], cf["nmbgmr:number"] = m
            break
    cf["nmbgmr:counties"] = counties_in(subjects_places, counties)


# ---------------------------------------------------------------------- DataCite


def _get_json(url, accept, timeout):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class NotFound(LookupError):
    """No DataCite metadata for the DOI."""


def fetch_doi(doi, get_json=_get_json, timeout=20):
    """DataCite JSON for a DOI: DataCite's REST API (the fullest), else doi.org content
    negotiation, which serves the same format for Crossref and mEDRA DOIs."""
    doi = normalize_doi(doi)
    if not doi:
        raise ValueError("not a DOI")
    try:
        body = get_json(DATACITE_API + urllib.parse.quote(doi, safe="/"), "application/vnd.api+json", timeout)
        attrs = (body.get("data") or {}).get("attributes")
        if attrs:
            return attrs
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    try:
        return get_json(DOI_RESOLVER + urllib.parse.quote(doi, safe="/"), DATACITE_JSON, timeout)
    except urllib.error.HTTPError as e:
        if e.code in (404, 406):
            raise NotFound(doi) from e
        raise


def _name_ids(c):
    orcid = ror = None
    for ni in c.get("nameIdentifiers") or []:
        scheme = (ni.get("nameIdentifierScheme") or "").lower()
        value = ni.get("nameIdentifier") or ""
        if scheme == "orcid" or "orcid.org" in value:
            orcid = orcid or _orcid(value)
        elif scheme == "ror" or "ror.org" in value:
            m = _ROR.search(value)
            ror = ror or (m.group(1) if m else None)
    return orcid, ror


def _dc_person(c, role=None):
    affs = [a if isinstance(a, str) else a.get("name") for a in c.get("affiliation") or []]
    orcid, ror = _name_ids(c)
    kind = "organizational" if (c.get("nameType") or "").lower() == "organizational" else "personal"
    if kind == "personal" and not (c.get("familyName") or "," in (c.get("name") or "")) and not orcid \
            and re.search(r"\b(?:survey|bureau|department|university|institute|agency|inc|llc|office|"
                          r"commission|society|laboratory|center|museum)\b", c.get("name") or "", re.I):
        kind = "organizational"
    p = person(c.get("name"), given=c.get("givenName"), family=c.get("familyName"), kind=kind,
               orcid=orcid, ror=ror, affiliations=[a for a in affs if a])
    if role:
        p["role"] = {"id": role}
    return p


def from_datacite(a, *, series=(), counties=(), metadata_only=True):
    """DataCite JSON (REST API attributes or content-negotiated) -> Invenio draft dict."""
    doi = normalize_doi(a.get("doi") or a.get("id") or "")
    titles = a.get("titles") or []
    main = next((t for t in titles if not t.get("titleType")), titles[0] if titles else {})
    publisher = a.get("publisher")
    publisher = (publisher.get("name") if isinstance(publisher, dict) else publisher) or ""
    types = a.get("types") or {}
    dates = a.get("dates") or []
    issued = next((_edtf(d.get("date")) for d in dates if (d.get("dateType") or "").lower() == "issued"), None)

    descs = a.get("descriptions") or []
    abstract = next((d for d in descs if (d.get("descriptionType") or "").lower() == "abstract"), None)
    abstract = abstract or next((d for d in descs if (d.get("descriptionType") or "").lower() == "other"), None)

    subjects = _dedupe([{"subject": _clean(s.get("subject"))} for s in a.get("subjects") or [] if s.get("subject")],
                       key=lambda s: s["subject"].lower())

    identifiers = []
    for i in (a.get("identifiers") or []) + [
            {"identifier": x.get("alternateIdentifier"), "identifierType": x.get("alternateIdentifierType")}
            for x in a.get("alternateIdentifiers") or []]:
        scheme = _SCHEMES.get((i.get("identifierType") or "").lower())
        if scheme and scheme != "doi" and i.get("identifier"):
            identifiers.append({"identifier": i["identifier"], "scheme": scheme})

    locations, polygons, point = [], [], None
    for g in a.get("geoLocations") or []:
        feat, place = None, g.get("geoLocationPlace")
        box, pt = g.get("geoLocationBox"), g.get("geoLocationPoint")
        poly = g.get("geoLocationPolygon")
        try:
            if box:
                p = box_polygon(box["westBoundLongitude"], box["eastBoundLongitude"],
                                box["southBoundLatitude"], box["northBoundLatitude"])
                if p:
                    polygons.append(p)
                    feat = {"type": "Polygon", "coordinates": p}
            elif poly:
                pts = poly if isinstance(poly, list) else poly.get("polygonPoints") or []
                ring = [[float(x["polygonPoint"]["pointLongitude"] if "polygonPoint" in x else x["pointLongitude"]),
                         float(x["polygonPoint"]["pointLatitude"] if "polygonPoint" in x else x["pointLatitude"])]
                        for x in pts if "polygonPoint" in x or "pointLongitude" in x]
                if len(ring) >= 4:
                    polygons.append([ring])
                    feat = {"type": "Polygon", "coordinates": [ring]}
            elif pt:
                lon, lat = float(pt["pointLongitude"]), float(pt["pointLatitude"])
                point = point or (lon, lat)
                feat = {"type": "Point", "coordinates": [lon, lat]}
        except (KeyError, TypeError, ValueError):
            feat = None
        if feat or place:
            locations.append({k: v for k, v in (("geometry", feat), ("place", place)) if v})

    meta = {
        "resource_type": {"id": resource_type(types.get("resourceTypeGeneral"), types.get("resourceType"))},
        "title": _clean(main.get("title")) if main else None,
        "additional_titles": [
            {"title": _clean(t["title"]), "type": {"id": _TITLE_TYPES[t["titleType"].lower()]}}
            for t in titles if t is not main and t.get("title")
            and (t.get("titleType") or "").lower() in _TITLE_TYPES],
        "publication_date": issued or _edtf(str(a.get("publicationYear") or "")),
        "creators": [_dc_person(c) for c in a.get("creators") or [] if c.get("name") or c.get("familyName")],
        "contributors": [
            _dc_person(c, role=(c.get("contributorType") or "other").lower()
                       if (c.get("contributorType") or "").lower() in _ROLES else "other")
            for c in a.get("contributors") or [] if c.get("name") or c.get("familyName")],
        "publisher": publisher,
        "description": _paragraphs(abstract["description"]) if abstract else None,
        "additional_descriptions": [
            {"description": _paragraphs(d["description"]),
             "type": {"id": _DESC_TYPES[(d.get("descriptionType") or "other").lower()]}}
            for d in descs if d is not abstract and d.get("description")
            and (d.get("descriptionType") or "other").lower() in _DESC_TYPES],
        "subjects": subjects,
        "dates": _dedupe([
            {"date": _edtf(d.get("date")), "type": {"id": d["dateType"].lower()},
             **({"description": d["dateInformation"]} if d.get("dateInformation") else {})}
            # "Updated" is when the DataCite metadata changed, not something about the work.
            for d in dates if (d.get("dateType") or "").lower() in _DATE_TYPES - {"issued", "updated"}
            and _edtf(d.get("date"))]),
        "languages": [x for x in [language(a.get("language"))] if x],
        "identifiers": _dedupe(identifiers),
        "related_identifiers": _dedupe([
            _related(r.get("relatedIdentifier"), r.get("relatedIdentifierType"), r.get("relationType"),
                     r.get("resourceTypeGeneral")) for r in a.get("relatedIdentifiers") or []]),
        "sizes": [s for s in a.get("sizes") or [] if s],
        "formats": [f for f in a.get("formats") or [] if f],
        "version": a.get("version"),
        "rights": _dedupe([rights(r.get("rights"), r.get("rightsUri"),
                                  r.get("rightsIdentifier") if (r.get("rightsIdentifierScheme") or "").lower() == "spdx"
                                  else None) for r in a.get("rightsList") or []]),
        "funding": [
            {"funder": {"name": f["funderName"]},
             **({"award": {"title": {"en": f.get("awardTitle") or f["awardNumber"]}, "number": f["awardNumber"]}}
                if f.get("awardNumber") else {})}
            for f in a.get("fundingReferences") or [] if f.get("funderName")],
        "locations": {"features": locations} if locations else None,
    }
    if not meta["creators"]:
        meta["creators"] = [person(publisher or "Unknown", kind="organizational")]

    cf = {}
    container = a.get("container") or {}
    if container.get("title") and (types.get("resourceTypeGeneral") or "").lower() in ("journalarticle", "text"):
        pages = "-".join(x for x in (container.get("firstPage"), container.get("lastPage")) if x)
        cf["journal:journal"] = {k: v for k, v in (("title", container["title"]), ("volume", container.get("volume")),
                                                   ("issue", container.get("issue")), ("pages", pages)) if v}
    if polygons:
        cf["nmbgmr:region_of_interest"] = _wkt(polygons)
        cf["nmbgmr:region_precision"] = "footprint"
    elif point:
        cf["nmbgmr:region_of_interest"] = _wkt([_point_square(*point)])
        cf["nmbgmr:region_precision"] = "point"
    series_texts = [d["description"] for d in descs
                    if (d.get("descriptionType") or "").lower() == "seriesinformation" and d.get("description")]
    series_texts += [main.get("title") or ""] if main else []
    places = [s["subject"] for s in subjects] + [loc.get("place", "") for loc in locations]
    _bureau_fields(cf, series_texts, places, publisher, series, counties)
    return _draft(meta, cf, doi=doi, metadata_only=metadata_only)


# ----------------------------------------------------------------------- MARCXML


class Marc:
    """One MARC record: control fields and data fields as (ind1, ind2, [(code, value)])."""

    def __init__(self, el, ns):
        self.leader = (el.findtext(f"{ns}leader") or "").ljust(24)
        self.control = {c.get("tag"): c.text or "" for c in el.findall(f"{ns}controlfield")}
        self.fields = [(d.get("tag"), d.get("ind1") or " ", d.get("ind2") or " ",
                        [(s.get("code"), (s.text or "").strip()) for s in d.findall(f"{ns}subfield")])
                       for d in el.findall(f"{ns}datafield")]

    def get(self, *tags):
        return [f for f in self.fields if f[0] in tags]

    @staticmethod
    def sub(field, *codes):
        return [v for c, v in field[3] if c in codes and v]

    def first(self, tag, code):
        for f in self.get(tag):
            v = self.sub(f, code)
            if v:
                return v[0]
        return None


def parse_marcxml(data):
    """MARC records in a MARCXML document: a <record>, a <collection>, or an OAI-PMH response."""
    if isinstance(data, str):
        data = data.encode()
    if len(data) > MAX_XML_BYTES:
        raise ValueError("MARCXML file too large")
    if b"<!ENTITY" in data:  # no entity tricks in an upload
        raise ValueError("MARCXML with entity declarations is not accepted")
    root = ET.fromstring(data)
    records = [el for el in root.iter() if el.tag in (f"{{{MARC_NS}}}record", "record")
               and (el.find(f"{{{MARC_NS}}}leader") is not None or el.find("leader") is not None
                    or el.find(f"{{{MARC_NS}}}datafield") is not None or el.find("datafield") is not None)]
    return [Marc(el, el.tag[: el.tag.index("}") + 1] if el.tag.startswith("{") else "") for el in records]


_KNOWN_TYPES = set(_TYPES.values()) | {"image-map", "image-photo", "image-figure", "publication-other"}


def _marc_type(m):
    """Leader/06-07 and the 502 (thesis), 655 (genre) and 773 (host item) fields -> resource type.
    An InvenioRDM export says its type in 980 $a/$b ("publication" / "report"): that wins."""
    for f in m.get("980"):
        a, b = (Marc.sub(f, "a") or [""])[0], (Marc.sub(f, "b") or [""])[0]
        if b and f"{a}-{b}" in _KNOWN_TYPES:
            return f"{a}-{b}"
    kind, level = m.leader[6], m.leader[7]
    genre = " ".join(v for f in m.get("655") for v in m.sub(f, "a")).lower()
    if kind in "ef" or re.search(r"\bmaps?\b", genre):
        return "image-map"
    if m.get("502") or re.search(r"thes[ie]s|dissertation", genre):
        return "publication-dissertation"
    if kind in "at":
        if level in "ab" or m.get("773"):
            host = (m.first("773", "t") or "").lower()
            return "publication-section" if re.search(r"guidebook|proceedings|book|volume", host) else "publication-article"
        if level == "s":
            return "publication-journal"
        if m.get("088") or re.search(r"report", " ".join(v for f in m.get("490", "830") for v in m.sub(f, "a")), re.I):
            return "publication-report"
        return "publication-book"
    return {"g": "video", "i": "audio", "j": "audio", "k": "image", "m": "dataset", "o": "physicalobject",
            "r": "physicalobject", "p": "other"}.get(kind, "other")


def _marc_name(f, kind):
    name = " ".join(Marc.sub(f, "a", "b") if kind == "organizational" else Marc.sub(f, "a"))
    ids = Marc.sub(f, "0", "1")
    orcid = next((o for o in (_orcid(i) for i in ids if "orcid" in i.lower()) if o), None)
    return person(name, kind=kind, orcid=orcid, affiliations=Marc.sub(f, "u"))


_EDITOR = re.compile(r"^(?:ed(?:itor)?s?\.?|edt|compiler|comp\.?|com)$", re.I)


def _marc_role(f):
    for r in Marc.sub(f, "e", "4"):
        r = _clean(r).lower()
        if _EDITOR.match(r):
            return "editor"
        if r in ("author", "aut", "cre", "creator"):
            return None
        return "other"
    return None


def _subject(f):
    parts = [_clean(v) for c, v in f[3] if c in "abcdxyzv" and v]
    return " -- ".join(p for p in parts if p)


def _journal_from_773(f):
    g = " ".join(Marc.sub(f, "g"))
    out = {"title": _clean(" ".join(Marc.sub(f, "t")))}
    for key, pattern in (("volume", r"v(?:ol)?\.\s*([\w-]+)"), ("issue", r"no\.\s*([\w-]+)"),
                         ("pages", r"p(?:p)?\.\s*([\w]+(?:\s*-\s*\w+)?)")):
        mm = re.search(pattern, g)
        if mm:
            out[key] = mm.group(1).replace(" ", "")
    return {k: v for k, v in out.items() if v}


def _coords(value):
    """034 coordinate: decimal ('-107.5', 'W107.5') or hdddmmss ('W1073000') -> float."""
    v = (value or "").strip().upper()
    m = re.fullmatch(r"([NSEW+-]?)(\d+(?:\.\d+)?)", v)
    if not m:
        return None
    hemi, num = m.groups()
    if "." not in num and len(num) == 7:  # hdddmmss
        num = int(num[:3]) + int(num[3:5]) / 60 + int(num[5:]) / 3600
    else:
        num = float(num)
    return -num if hemi in ("W", "S", "-") else num


def from_marc(m, *, series=(), counties=(), metadata_only=True):
    """One MARC record -> Invenio draft dict."""
    rtype = _marc_type(m)
    t245 = (m.get("245") or [None])[0]
    title = _clean(" ".join(Marc.sub(t245, "a", "b", "n", "p"))) if t245 else ""
    title = re.sub(r"\s+:\s+", ": ", title)

    creators, contributors = [], []
    # Main entry (1XX) first, then added entries (7XX), whatever order the file has them in.
    for f in sorted(m.get("100", "110", "111", "700", "710", "711"), key=lambda f: f[0][0]):
        kind = "personal" if f[0] in ("100", "700") else "organizational"
        if kind == "organizational" and f[0].endswith("11"):
            f = (f[0], f[1], f[2], [(c, v) for c, v in f[3] if c in "aenucd"])
        p = _marc_name(f, kind)
        if not (p["person_or_org"].get("family_name") or p["person_or_org"].get("name")):
            continue
        role = _marc_role(f)
        if role == "editor":
            contributors.append({**p, "role": {"id": "editor"}})
        elif role:
            contributors.append({**p, "role": {"id": "other"}})
        else:
            creators.append(p)

    pub = next((f for f in m.get("264") if f[2] == "1"), None) or next(iter(m.get("260")), None)
    publisher = _clean(" ".join(Marc.sub(pub, "b"))) if pub else ""
    year = None
    for v in (Marc.sub(pub, "c") if pub else []) + [m.control.get("008", "")[7:11]]:
        mm = _YEAR.search(v or "")
        if mm:
            year = mm.group(1)
            break
    if not creators:
        creators = [{k: v for k, v in c.items() if k != "role"} for c in contributors if c["role"]["id"] == "editor"]
        for c in creators:
            c["role"] = {"id": "editor"}
        contributors = [c for c in contributors if c["role"]["id"] != "editor"]
    if not creators:
        creators = [person(publisher or "Unknown", kind="organizational")]

    doi, identifiers, related = None, [], []
    for f in m.get("024"):
        src = (" ".join(Marc.sub(f, "2")) or "").lower()
        val = " ".join(Marc.sub(f, "a"))
        if src == "doi" or (not src and val.startswith("10.")):
            doi = doi or normalize_doi(val)
        elif _SCHEMES.get(src) and val:
            identifiers.append({"identifier": val, "scheme": _SCHEMES[src]})
    for f in m.get("020"):
        for v in Marc.sub(f, "a"):
            isbn = re.sub(r"[^\dXx]", "", v.split(" ")[0])
            if len(isbn) in (10, 13):
                identifiers.append({"identifier": isbn, "scheme": "isbn"})
    for f in m.get("022"):
        for v in Marc.sub(f, "a"):
            identifiers.append({"identifier": v.strip(), "scheme": "issn"})
    for f in m.get("856"):
        if Marc.sub(f, "s"):
            continue  # a file of the exporting repository, not the work's own address
        for u in Marc.sub(f, "u"):
            if normalize_doi(u) and "doi.org" in u:
                doi = doi or normalize_doi(u)
            elif u.startswith(("http://", "https://")):
                identifiers.append({"identifier": u, "scheme": "url"})
    host = next(iter(m.get("773")), None)
    if host:
        for v in Marc.sub(host, "o", "x", "z"):
            d = normalize_doi(v)
            if d:
                related.append({"identifier": d, "scheme": "doi", "relation_type": {"id": "ispartof"}})

    subjects = _dedupe([{"subject": s} for f in m.get("600", "610", "611", "630", "650", "651", "653", "655")
                        if (s := _subject(f))], key=lambda s: s["subject"].lower())
    descriptions = [_paragraphs(" ".join(Marc.sub(f, "a", "b"))) for f in m.get("520")]
    extra = []
    for f in m.get("505"):
        extra.append({"type": {"id": "table-of-contents"}, "description": _paragraphs(" ".join(Marc.sub(f, "a", "t", "r")))})
    series_texts = []
    for f in m.get("490", "830"):
        text = re.sub(r"\s*;\s*", " ", _clean(" ".join(Marc.sub(f, "a", "v"))))
        if text and text not in series_texts:
            series_texts.append(text)
    if series_texts:
        extra.append({"type": {"id": "series-information"},
                      "description": _paragraphs("\n\n".join(series_texts))})
    for f in m.get("500", "502", "504"):
        text = " ".join(Marc.sub(f, "a"))
        if text:
            extra.append({"type": {"id": "other"}, "description": _paragraphs(text)})

    rights_list = [rights(" ".join(Marc.sub(f, "a")), (Marc.sub(f, "u") or [None])[0])
                   for f in m.get("540") if not " ".join(Marc.sub(f, "a")).startswith("info:eu-repo")]
    lang = language(m.control.get("008", "")[35:38]) or language(m.first("041", "a"))

    cf, locations = {}, []
    for f in m.get("034"):
        w, e, n, s = (_coords((Marc.sub(f, c) or [None])[0]) for c in "defg")
        if None not in (w, e, n, s):
            p = box_polygon(w, e, s, n)
            if p:
                cf["nmbgmr:region_of_interest"] = _wkt([p])
                cf["nmbgmr:region_precision"] = "footprint"
                locations.append({"geometry": {"type": "Polygon", "coordinates": p}})
                break
    if host and rtype == "publication-article":
        cf["journal:journal"] = _journal_from_773(host)
    places = [s["subject"] for s in subjects]
    _bureau_fields(cf, series_texts + [title], places, publisher, series, counties)

    meta = {
        "resource_type": {"id": rtype},
        "title": title,
        "additional_titles": [{"title": t, "type": {"id": "alternative-title"}}
                              for f in m.get("246") if (t := _clean(" ".join(Marc.sub(f, "a", "b"))))],
        "publication_date": year,
        "creators": creators,
        "contributors": contributors,
        "publisher": publisher,
        "description": descriptions[0] if descriptions else None,
        "additional_descriptions": extra + [{"type": {"id": "abstract"}, "description": d} for d in descriptions[1:]],
        "subjects": subjects,
        "languages": [lang] if lang else [],
        "identifiers": _dedupe(identifiers),
        "related_identifiers": _dedupe(related),
        "sizes": [_clean(" ".join(Marc.sub(f, "a", "b", "c"))) for f in m.get("300")],
        "version": _clean(m.first("250", "a") or "") or None,
        "rights": _dedupe([r for r in rights_list if r]),
        "locations": {"features": locations} if locations else None,
    }
    return _draft(meta, cf, doi=doi, metadata_only=metadata_only)


def from_marcxml(data, **kw):
    return [from_marc(m, **kw) for m in parse_marcxml(data)]


def problems(draft):
    """What the depositor still has to fill in before the draft can be published."""
    meta = draft.get("metadata") or {}
    out = []
    if not meta.get("title"):
        out.append("title")
    if not meta.get("publication_date"):
        out.append("publication date")
    return out
