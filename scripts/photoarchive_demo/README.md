# Photo & Document Archive demo sample

47 resources from photoarchive.nmt.edu (37 photos, 10 documents) for a demo import that
needs no ResourceSpace API key and no copy of the archive's files:

```bash
INVENIO_URL=... INVENIO_TOKEN=... python3 scripts/seed_photoarchive.py --demo
```

- `demo.csv`: their rows from the archive's anonymous "CSV Export - metadata" (November 2026).
- `files/`: the file each item's public "Download" button offers, named
  `<resource id>_<size>_<archive file name>`. `original` is the archive's original; `scr`
  (screen, about 2,000 px) and `lpr` (low-resolution print) are the archive's smaller copies,
  used where the original is large or not offered. The importer keeps the original's name with
  a `_screen` / `_print` suffix and says which copy it is.

Picked for a demo: open access; dated; mapped; a New Mexico county; a named creator; rights
coded NMBGMR, USGS, BLM, "use citation" or "educational use"; spread across donor collections,
counties and decades (1880 to 2024). Left out: two documents the archive offers no anonymous
download for, and the seven largest files, to keep the repository small (about 16 MB here).

The demo records are ordinary imported records: a later full import (`--export ... --rs-url ...`)
recognises them by their archive URL and skips them, or refreshes them with `--update`. Before
importing, deploy the `invenio.cfg` with the archive custom fields and run
`invenio rdm-records custom-fields init`; until then the records' new custom fields are rejected.
