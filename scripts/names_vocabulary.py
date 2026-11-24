"""Build the `names` vocabulary from the repository's own authors.

Run inside the instance by scripts/build_names_vocabulary.sh (creating names is limited to
system processes). Every person credited as creator or contributor on a published record
becomes one entry, so the deposit form suggests the Bureau's own authors ("McLemore,
Virginia T.") with their ORCID when a record has one. Records keep their own copy of each
name; this only feeds the suggestions.

Env: APPLY=1 creates / updates entries (else counts only); PRUNE=1 also deletes the entries
this script made (id prefix nmbgmr-) for people no longer on any record.
"""

import os
import re
import unicodedata

from invenio_access.permissions import system_identity
from invenio_rdm_records.proxies import current_rdm_records_service as records
from invenio_records_resources.proxies import current_service_registry

APPLY = os.environ.get("APPLY") == "1"
PRUNE = os.environ.get("PRUNE") == "1"
PREFIX = "nmbgmr-"  # ids of entries made here; others (added by hand) are never touched
SCHEMES = ("orcid", "gnd", "isni")
# Placeholders some records carry as a personal creator ("Anonymous" in New Mexico Geology).
NOT_A_PERSON = re.compile(r"(?i)^(anonymous|anon\.?|unknown|n/a|staff|various|et al\.?)$")


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def name_id(family, given):
    """'McLemore', 'Virginia T.' -> 'nmbgmr-mclemore-virginia-t' (stable across runs)."""
    slug = re.sub(r"[^a-z0-9]+", "-", fold(f"{family} {given}").lower()).strip("-")
    return PREFIX + slug[:200]


def collect_people(hits):
    """{id: entry data} for the personal creators/contributors of the records, with how
    many records each appears on and any ORCID/GND/ISNI they carry."""
    people = {}
    for hit in hits:
        md = hit.get("metadata") or {}
        seen_here = set()
        for c in (md.get("creators") or []) + (md.get("contributors") or []):
            p = c.get("person_or_org") or {}
            family = (p.get("family_name") or "").strip()
            given = (p.get("given_name") or "").strip()
            if p.get("type") != "personal" or not family or NOT_A_PERSON.match(family):
                continue
            key = name_id(family, given)
            entry = people.setdefault(key, {"id": key, "family_name": family, "records": 0, "identifiers": {}})
            if given:
                entry["given_name"] = given
            for i in p.get("identifiers") or []:
                if i.get("scheme") in SCHEMES and i.get("identifier"):
                    entry["identifiers"][i["scheme"]] = i["identifier"]
            if key not in seen_here:
                entry["records"] += 1
                seen_here.add(key)
    return people


def entry_data(person):
    data = {"id": person["id"], "family_name": person["family_name"],
            "props": {"source": "NMBGMR repository authors", "records": str(person["records"])}}
    if person.get("given_name"):
        data["given_name"] = person["given_name"]
    else:
        data["name"] = person["family_name"]  # a name needs family + given, or a full name
    ids = [{"scheme": s, "identifier": v} for s, v in sorted(person["identifiers"].items())]
    if ids:
        data["identifiers"] = ids
    return data


PEOPLE_FIELDS = ["metadata.creators.person_or_org", "metadata.contributors.person_or_org"]


def author_hits(records_service=records):
    """Every published record's creators and contributors, streamed from the index. Only
    those fields are fetched: whole records carry their PDFs' full text, and reading all of
    them at once got the worker pod killed for memory (exit 137)."""
    search = records_service._search("search", system_identity, {"q": ""}, None,
                                     permission_action="read").source(includes=PEOPLE_FIELDS)
    return (hit.to_dict() for hit in search.params(size=200).scan())


def run(records_service=records, names_service=None):
    names_service = names_service or current_service_registry.get("names")
    people = collect_people(author_hits(records_service))
    existing = {h["id"]: h for h in names_service.scan(system_identity).hits}
    ours = {k for k in existing if k.startswith(PREFIX)}
    print(f"people on records: {len(people)} | names entries now: {len(existing)} (made here: {len(ours)})")
    created = updated = unchanged = failed = 0
    for key, person in sorted(people.items()):
        data = entry_data(person)
        try:
            if key not in existing:
                if APPLY:
                    names_service.create(system_identity, data)
                created += 1
            else:
                old = existing[key]
                old_ids = {(i.get("scheme"), i.get("identifier")) for i in old.get("identifiers") or []}
                new_ids = {(i["scheme"], i["identifier"]) for i in data.get("identifiers") or []}
                if new_ids - old_ids or (old.get("props") or {}).get("records") != data["props"]["records"]:
                    if APPLY:
                        names_service.update(system_identity, key, {k: v for k, v in data.items() if k != "id"})
                    updated += 1
                else:
                    unchanged += 1
        except Exception as e:  # noqa: BLE001 - one bad name shouldn't stop the rest
            failed += 1
            print(f"  ! {key}: {str(e)[:200]}")
    stale = sorted(ours - set(people))
    pruned = 0
    if PRUNE:
        for key in stale:
            try:
                if APPLY:
                    names_service.delete(system_identity, key)
                pruned += 1
            except Exception as e:  # noqa: BLE001
                print(f"  ! delete {key}: {str(e)[:200]}")
    verb = "" if APPLY else "would be "
    print(f"{verb}created {created}, {verb}updated {updated}, unchanged {unchanged}, failed {failed}"
          + (f", {verb}pruned {pruned}" if PRUNE else f"; {len(stale)} made here are no longer on records (--prune)"))
    if not APPLY:
        print("Nothing changed. Run with --apply to write.")
    return {"created": created, "updated": updated, "unchanged": unchanged, "failed": failed, "pruned": pruned}


if __name__ in ("__main__", "builtins") or os.environ.get("NAMES_VOCAB_RUN") == "1":
    run()
