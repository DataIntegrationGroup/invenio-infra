# Community logos

400×400 PNGs uploaded by `scripts/seed_geoinfo.py` (any run, or `--communities-only`) as each
community's logo, named after the community slug. Drawn without text: Invenio shows the
community name next to the logo, and at list/card sizes text would be unreadable.

Sources are in `src/` (SVG). After editing one, re-render it at 400×400, e.g.

    rsvg-convert -w 400 -h 400 src/nm-geothermal.svg -o nm-geothermal.png

and refresh its 96 px copy in `image/static/images/communities/` (front-page topic buttons).

| Logo | Community | Color |
|---|---|---|
| bureau mark | NMBGMR Publications (umbrella) | `#7a3324` |
| folded strata on a map sheet | Geologic mapping | `#55692c` |
| steaming hot spring | Geothermal | `#b5571f` |
| water drop with aquifer layers | Hydrogeology & water | `#1d6f75` |
| quartz crystal cluster | Mining & minerals | `#a34a36` |
| pumpjack | Petroleum & energy | `#3b2a25` |
| database with a water-level line | Data & Web Services | `#34506b` |
