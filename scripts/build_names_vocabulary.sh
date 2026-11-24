#!/usr/bin/env bash
# Fill the `names` vocabulary with the repository's own authors, so the deposit form
# suggests them as creators (see scripts/names_vocabulary.py). Re-run after imports.
#
# Usage:  scripts/build_names_vocabulary.sh                    # counts only; changes nothing
#         scripts/build_names_vocabulary.sh --apply            # create / update entries
#         scripts/build_names_vocabulary.sh --apply --prune    # also drop entries made here for
#                                                              # people no longer on any record
#
# Runs inside the worker (creating names is limited to system processes). The script is sent
# to `invenio shell` as one base64 line, so the interactive shell can't misread its blocks.
set -euo pipefail
NS=${NS:-invenio}
APPLY=0; PRUNE=0
for a in "$@"; do
  case "$a" in --apply) APPLY=1 ;; --prune) PRUNE=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac
done
CODE=$(base64 < "$(dirname "$0")/names_vocabulary.py" | tr -d '\n')
printf 'exec(__import__("base64").b64decode("%s").decode(), {"__name__": "__main__"})\n' "$CODE" \
  | kubectl -n "$NS" exec -i deploy/invenio-worker -- env APPLY=$APPLY PRUNE=$PRUNE invenio shell
