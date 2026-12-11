#!/usr/bin/env python3
"""Build the LCSH starter set of the subjects vocabulary from id.loc.gov.

Library of Congress Subject Headings has ~450,000 headings; the deposit form needs the few
hundred the Bureau's publications use. This asks id.loc.gov for the headings that start with
each seed below (plus any in --seeds), keeps the real LC headings with their LC ids, and
writes image/app_data/vocabularies/subjects_lcsh.yaml (scheme LCSH). Curators edit the
seeds, re-run, review the diff, and commit; the file is loaded like the other vocabularies
(README "Subject vocabularies").

Standard library only. Polite: one request per second.

    python3 scripts/lcsh_subset.py                   # writes the file
    python3 scripts/lcsh_subset.py --dry-run         # prints what it would write
    python3 scripts/lcsh_subset.py --seeds more.txt  # extra seeds, one per line
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "image" / "app_data" / "vocabularies" / "subjects_lcsh.yaml"
SUGGEST = "https://id.loc.gov/authorities/subjects/suggest2?q={q}&searchtype=leftanchored&count={n}"
USER_AGENT = "invenio-infra-lcsh/0.1 (vocabulary builder)"
LC_PREFIX = "http://id.loc.gov/authorities/subjects/"
# Headings starting with these (topics, then the New Mexico subdivisions of each).
SEEDS = [
    "Geology--New Mexico", "Hydrogeology", "Groundwater--New Mexico", "Water-supply--New Mexico",
    "Aquifers", "Mines and mineral resources--New Mexico", "Mineral industries--New Mexico",
    "Petroleum--Geology", "Natural gas--Geology", "Coal--Geology", "Uranium ores",
    "Copper ores", "Gold ores", "Silver ores", "Geothermal resources", "Paleontology--New Mexico",
    "Geology, Stratigraphic", "Geology, Structural", "Volcanism", "Volcanoes--New Mexico",
    "Earthquakes--New Mexico", "Geomorphology", "Geochemistry", "Geophysics", "Mineralogy",
    "Petrology", "Sedimentology", "Rifts (Geology)", "Geologic maps", "Karst",
    "Landslides", "Land subsidence", "Abandoned mined lands reclamation", "Springs--New Mexico",
    "Rio Grande Rift", "Rio Grande Watershed", "Permian Basin", "San Juan Basin",
    "Jemez Mountains (N.M.)",
]


def fetch(seed, n=50):
    req = urllib.request.Request(SUGGEST.format(q=urllib.parse.quote(seed), n=n),
                                 headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def entries_from(response):
    """Vocabulary entries ({id, scheme, subject, props.uri}) from one suggest2 response.
    Only LCSH headings (subjects/sh... URIs); children's (sj) and others are skipped."""
    out = []
    for hit in response.get("hits") or []:
        uri = (hit.get("uri") or "").replace("https://", "http://")
        label = (hit.get("aLabel") or hit.get("label") or "").strip()
        lccn = uri.rsplit("/", 1)[-1]
        if not label or not uri.startswith(LC_PREFIX) or not lccn.startswith("sh"):
            continue
        out.append({"id": lccn, "scheme": "LCSH", "subject": label, "props": {"uri": uri}})
    return out


def to_yaml(entries):
    """A YAML list, written by hand so the script needs no PyYAML."""
    lines = ["# LCSH starter set (subjects vocabulary, scheme LCSH), written by scripts/lcsh_subset.py",
             "# from id.loc.gov. Edit the seeds there and re-run rather than editing by hand."]
    if not entries:
        return "\n".join(lines + ["[]", ""])
    for e in entries:
        lines += [f"- id: {e['id']}", "  scheme: LCSH", f"  subject: {json.dumps(e['subject'], ensure_ascii=False)}",
                  "  props:", f"    uri: {e['props']['uri']}"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", type=Path, help="extra seed headings, one per line")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    seeds = list(SEEDS)
    if args.seeds:
        seeds += [s.strip() for s in args.seeds.read_text().splitlines() if s.strip()]
    found = {}
    for i, seed in enumerate(dict.fromkeys(seeds)):
        if i:
            time.sleep(1)
        try:
            for e in entries_from(fetch(seed)):
                found.setdefault(e["id"], e)
        except Exception as ex:  # noqa: BLE001 - one failed seed shouldn't lose the rest
            print(f"! {seed}: {ex}", file=sys.stderr)
    entries = sorted(found.values(), key=lambda e: e["subject"].lower())
    text = to_yaml(entries)
    if args.dry_run:
        print(text)
    else:
        OUT.write_text(text)
        print(f"{len(entries)} headings -> {OUT}")


if __name__ == "__main__":
    main()
