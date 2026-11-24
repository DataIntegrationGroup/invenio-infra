#!/usr/bin/env bash
# Remove the demo `names` vocabulary entries InvenioRDM's fixtures loaded before
# image/app_data/vocabularies.yaml kept them out: 6,585 sample ORCID profiles, offered as
# creators in the deposit form. (The CodeMeta code:* vocabularies are kept on purpose.)
#
# Usage:  scripts/remove_demo_vocabularies.sh            # counts only; changes nothing
#         scripts/remove_demo_vocabularies.sh --apply    # delete them
#
# Deletes through the names service, by id. Names keep their ids in their own table
# (ModelPIDField), not in the PID store, so the ids come from the names service's own scan,
# which covers only the names index. (Never use
# `invenio vocabularies delete -v <type> --all` on a generic vocabulary such as code:*: it
# scans and deletes every generic vocabulary - languages, licenses, resource types.)
# Only the demo entries go: their ids are ORCID iDs (0000-0001-7673-1000). Entries made by
# build_names_vocabulary.sh (ids nmbgmr-...) or by hand are kept.
# Records keep their own copy of names, so they are unaffected.
set -euo pipefail
NS=${NS:-invenio}
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1

kubectl -n "$NS" exec -i deploy/invenio-worker -- env APPLY=$APPLY invenio shell <<'PY'
import os
import re
from invenio_access.permissions import system_identity
from invenio_rdm_records.proxies import current_rdm_records_service as records
from invenio_records_resources.proxies import current_service_registry

apply = os.environ.get("APPLY") == "1"
# Records or drafts whose creators/contributors carry identifiers (e.g. an ORCID picked
# from the names vocabulary): listed for information; deleting vocabulary entries
# doesn't change them.
q = ("_exists_:metadata.creators.person_or_org.identifiers OR "
     "_exists_:metadata.contributors.person_or_org.identifiers")
print("records with person identifiers:", records.search(system_identity, params={"q": q, "size": 1}).total)
print("drafts with person identifiers: ", records.search_drafts(system_identity, params={"q": q, "size": 1}).total)

names = current_service_registry.get("names")
targets = [  # (vocabulary, service whose index holds only that vocabulary)
    ("names", names),
]
for vocab, service in targets:
    all_ids = [hit["id"] for hit in service.scan(system_identity).hits]
    orcid = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
    ids = [i for i in all_ids if orcid.match(i)]  # the demo profiles; nmbgmr-... and others stay
    print(f"{vocab}: {len(all_ids)} entries, {len(ids)} of them demo (ORCID-id) entries to remove")
    delete = lambda i, service=service: service.delete(system_identity, i)
    if not apply:
        continue
    done = failed = 0
    for i in ids:
        try:
            delete(i)
            done += 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  ! {i}: {e}")
        if done and done % 500 == 0:
            print(f"  {done} deleted...")
    print(f"  deleted {done}, failed {failed}")
print("" if apply else "Nothing changed. Run with --apply to delete.")
PY
