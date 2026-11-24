#!/usr/bin/env bash
# Remove the demo `names` vocabulary entries InvenioRDM's fixtures loaded before
# image/app_data/vocabularies.yaml kept them out: 6,585 sample ORCID profiles, offered as
# creators in the deposit form. (The CodeMeta code:* vocabularies are kept on purpose.)
#
# Usage:  scripts/remove_demo_vocabularies.sh            # counts only; changes nothing
#         scripts/remove_demo_vocabularies.sh --apply    # delete them
#
# Deletes through the names service, by id, from the names PIDs only. (Never use
# `invenio vocabularies delete -v <type> --all` on a generic vocabulary such as code:*: it
# scans and deletes every generic vocabulary - languages, licenses, resource types.)
# Records keep their own copy of names, so they are unaffected.
set -euo pipefail
NS=${NS:-invenio}
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1

kubectl -n "$NS" exec -i deploy/invenio-worker -- env APPLY=$APPLY invenio shell <<'PY'
import os
from invenio_access.permissions import system_identity
from invenio_pidstore.models import PersistentIdentifier, PIDStatus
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
targets = [  # (vocabulary, pid type, delete one id)
    ("names", "names", lambda i: names.delete(system_identity, i)),
]
for vocab, pid_type, delete in targets:
    ids = [p.pid_value for p in PersistentIdentifier.query.filter_by(pid_type=pid_type, status=PIDStatus.REGISTERED)]
    print(f"{vocab}: {len(ids)} entries")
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
