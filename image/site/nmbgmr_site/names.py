"""Author authority entries: the ``names`` vocabulary learns each author from what is published.

The deposit form suggests creators from the ``names`` vocabulary and, when one is picked,
fills in their name, identifiers (ORCID) and affiliations. scripts/build_names_vocabulary.sh
fills that vocabulary from the records, but only when someone runs it, so an ORCID typed on
one record had to be typed again on the next.

Now every publish queues ``learn_names`` (NamesVocabularyComponent in components.py, run
after the commit so a vocabulary problem can never block a publish). It creates or updates
the entry of each person credited on the record, with the same ids as the build script
(``nmbgmr-<family>-<given>``): new identifiers are added, never removed; the record's
affiliations replace the entry's when it has any (people move). Entries added by hand
(other ids) are never touched.

Email and website: InvenioRDM's creator metadata has no place for them, so the authority
entry can't carry them into records.

The merge logic takes plain dicts (tested in image/site/tests/test_names.py).
"""

import re
import unicodedata

from celery import shared_task

PREFIX = "nmbgmr-"  # same as scripts/names_vocabulary.py
SCHEMES = ("orcid", "gnd", "isni")
NOT_A_PERSON = re.compile(r"(?i)^(anonymous|anon\.?|unknown|n/a|staff|various|et al\.?)$")


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def name_id(family, given):
    """'McLemore', 'Virginia T.' -> 'nmbgmr-mclemore-virginia-t' (scripts/names_vocabulary.py)."""
    slug = re.sub(r"[^a-z0-9]+", "-", fold(f"{family} {given}").lower()).strip("-")
    return PREFIX + slug[:200]


def people_on(metadata):
    """[(id, person)] for the personal creators and contributors of a record's metadata;
    person = {family_name, given_name, identifiers: {scheme: value}, affiliations: [...]}."""
    out = {}
    for c in (metadata.get("creators") or []) + (metadata.get("contributors") or []):
        p = c.get("person_or_org") or {}
        family = (p.get("family_name") or "").strip()
        given = (p.get("given_name") or "").strip()
        if p.get("type") != "personal" or not family or NOT_A_PERSON.match(family):
            continue
        key = name_id(family, given)
        person = out.setdefault(key, {"family_name": family, "given_name": given,
                                      "identifiers": {}, "affiliations": []})
        for i in p.get("identifiers") or []:
            if i.get("scheme") in SCHEMES and i.get("identifier"):
                person["identifiers"][i["scheme"]] = i["identifier"].strip()
        for a in c.get("affiliations") or []:
            aff = {"id": a["id"]} if a.get("id") else ({"name": a["name"].strip()} if a.get("name") else None)
            if aff and aff not in person["affiliations"]:
                person["affiliations"].append(aff)
    return list(out.items())


def _affiliation_key(a):
    return ("id", a["id"]) if a.get("id") else ("name", (a.get("name") or "").lower())


def merged_entry(key, person, existing=None):
    """The names entry for a person after a publish, or None when nothing changes.

    existing: the current entry (dict) or None. Identifiers are unioned (an ORCID once
    entered is kept); affiliations from the record replace the entry's when the record has
    some; props (counts the build script keeps, notes added by hand) are left as they are."""
    if existing is None:
        data = {"id": key, "family_name": person["family_name"],
                "props": {"source": "NMBGMR repository authors"}}
        if person["given_name"]:
            data["given_name"] = person["given_name"]
        else:
            data["name"] = person["family_name"]
        if person["identifiers"]:
            data["identifiers"] = [{"scheme": s, "identifier": v} for s, v in sorted(person["identifiers"].items())]
        if person["affiliations"]:
            data["affiliations"] = person["affiliations"]
        return data

    ids = {i.get("scheme"): i.get("identifier") for i in existing.get("identifiers") or [] if i.get("scheme")}
    new_ids = {**ids, **{s: v for s, v in person["identifiers"].items() if s not in ids}}
    old_affs = [{"id": a["id"]} if a.get("id") else {"name": a.get("name")} for a in existing.get("affiliations") or []]
    new_affs = person["affiliations"] or old_affs
    if new_ids == ids and sorted(map(_affiliation_key, new_affs)) == sorted(map(_affiliation_key, old_affs)):
        return None
    data = {k: existing[k] for k in ("family_name", "given_name", "name", "props") if existing.get(k)}
    if new_ids:
        data["identifiers"] = [{"scheme": s, "identifier": v} for s, v in sorted(new_ids.items())]
    if new_affs:
        data["affiliations"] = new_affs
    return data


@shared_task(ignore_result=True)
def learn_names(record_id):
    """Create or update the names entries of the people on a published record."""
    from flask import current_app
    from invenio_access.permissions import system_identity
    from invenio_pidstore.errors import PIDDoesNotExistError
    from invenio_rdm_records.proxies import current_rdm_records_service as records
    from invenio_records_resources.proxies import current_service_registry

    names = current_service_registry.get("names")
    metadata = records.read(system_identity, record_id).data.get("metadata") or {}
    for key, person in people_on(metadata):
        try:
            try:
                existing = names.read(system_identity, key).data
            except PIDDoesNotExistError:
                existing = None
            data = merged_entry(key, person, existing)
            if data is None:
                continue
            if existing is None:
                names.create(system_identity, data)
            else:
                names.update(system_identity, key, data)
        except Exception:  # noqa: BLE001 - one bad name shouldn't stop the rest
            current_app.logger.exception("names vocabulary: couldn't update %s from %s", key, record_id)
