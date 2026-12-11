# CLAUDE.md

Guidance for Claude Code, both in local sessions and as the software factory's coding agent
in GitHub Actions (`docs/software-factory.md`).

## What this repository is

Terraform that runs InvenioRDM on Google Cloud for the New Mexico Bureau of Geology and
Mineral Resources, plus the instance image that runs on it. `README.md` is the reference;
read the section for the area you are changing before you change it.

| Path | What | How it reaches production |
|---|---|---|
| `bootstrap/` | APIs, state bucket, CI identities (`github_ci.tf`). Local state. | A person applies it. Never CI. |
| `modules/`, `envs/prod/platform/` | GCP: network, GKE Autopilot, Cloud SQL, Redis, buckets, IAM | `deploy.yml` applies on merge |
| `envs/prod/app/` | Kubernetes resources and the helm-invenio release | `deploy.yml` applies on merge |
| `image/` | Instance image: `invenio.cfg`, templates, theme, static pages, the staff guide (`image/app_data/guide/`), and the `nmbgmr_site` package (`image/site/`) | Cloud Build, then the app apply |
| `scripts/` | Importers (`seed_geoinfo.py`, `seed_photoarchive.py`), maintenance, deploy helpers | Run by people |
| `dev/` | docker-compose stack for front-end work | Local only |

## Verify

```bash
scripts/check.sh            # everything CI checks without GCP credentials
scripts/check.sh python     # image/site/tests + scripts/tests
scripts/check.sh terraform  # fmt, validate (no backend), tflint
```

Run it before every commit. CI runs the same script, plus an image build when `image/` or
`dev/` changes (`.github/workflows/ci.yml`) and a real `terraform plan` on PRs that touch
`envs/` or `modules/` (`terraform-plan.yml`, after a person approves it).

`nmbgmr_site` runs inside the Invenio image. Its tests import only modules that don't need
Invenio, or stub what they need (see `image/site/tests/test_search_layers.py`). Put new
logic in functions that take plain values, so it can be tested the same way.

## Rules

- **You have no GCP access, and must not try to get it.** Don't run `terraform plan`,
  `apply`, `import` or `state`, or `gcloud`, `kubectl`, `helm`, or the deploy, import and
  maintenance scripts. `.claude/settings.json` denies them. The plan comes from CI.
- **Never commit** `*.tfvars` (only `*.tfvars.example`), state, `backend.hcl`, keys or
  tokens. New settings go in `variables.tf` with a safe default and an example line in
  `terraform.tfvars.example`.
- **Protect stateful resources.** Don't change anything that would destroy or replace the
  Cloud SQL instance, the GKE cluster, the files bucket, the static ingress IP or the
  certificate map. Don't lower `deletion_protection`. If a ticket truly needs one of these,
  stop and say so in the PR instead of doing it.
- **IAM:** grant the narrowest role on the narrowest resource. Explain any new binding in a
  comment next to it, the way `envs/prod/platform/main.tf` does.
- **Keep docs true.** If behaviour a person sees changes, update `README.md`, and the staff
  guide (`image/app_data/guide/inveniordm-guide.md`) for anything staff do on the site.
- **Never skip, delete or weaken a test or check** to make CI pass.
- Match the surrounding style: short comments that say *why*, `set -euo pipefail` in shell
  scripts, Terraform formatted by `terraform fmt`.

## Accessibility

The site is a public service of a state agency, so ADA Title II applies: web content must
meet **WCAG 2.1 AA by April 26, 2027** (DOJ rule, 28 CFR 35 subpart H, as extended in April
2026). Build to **WCAG 2.2 AA**, which adds target size and focus rules on top of 2.1, so a
change that passes 2.2 passes the legal floor. Documents created before that date may be
published unchecked as "historical" (`nmbgmr_site/accessibility.py`); new pages and new
markup may not.

Where fixes go:

- Our templates (`image/templates/nmbgmr/`, `image/site/nmbgmr_site/templates/`,
  `image/app_data/pages/`): fix the markup itself.
- InvenioRDM's React components and macros we can't override: add a CSS or idempotent JS fix
  to `image/templates/nmbgmr/a11y.html`, with a comment naming the WCAG criterion.
- Copied upstream templates (e.g. `semantic-ui/invenio_app_rdm/searchbar.html`): say what
  changed and why at the top, so the fix survives the next re-copy.

Rules for templates and UI:

- **Target size (2.5.8):** anything clickable is at least 24 x 24 CSS px, or has 24 px of
  clear space around it. Semantic UI's tabs, pagination, checkboxes, labels and icon buttons
  are smaller by default; size them up as `a11y.html` does (2.75rem for primary controls).
- **Contrast (1.4.3, 1.4.11):** text 4.5:1 (3:1 at 24 px, or 18.7 px bold); icons, input
  borders and focus outlines 3:1 against what's next to them. Check every new colour in
  `styles.html` or the LESS theme, including hover, disabled and over-image states.
- **Colour alone (1.4.1):** never the only signal. Links in text are underlined or otherwise
  marked; status, required fields and map layers also use text, an icon or a pattern.
- **Labels (1.3.1, 3.3.2, 4.1.2):** every input has a `<label for>` or `aria-label`; icon-only
  buttons and links have an accessible name (`aria-label`, or visually hidden text); the
  visible label is part of that name (2.5.3). Use `<button>` for actions and `<a href>` for
  navigation, not a `div` with a click handler.
- **Structure (1.3.1, 2.4.6):** one `<h1>` per page, headings in order without skipped
  levels; landmarks (`header`, `nav`, `main`, `footer`, `role="search"`) with a label when two
  of the same kind are on a page; lists as lists, data as `<table>` with `<th scope>`.
- **Keyboard (2.1.1, 2.4.3):** everything works with Tab, Enter, Space and Escape, in reading
  order; no `tabindex` above 0; no keyboard traps in modals, dropdowns or the map.
- **Focus (2.4.7, 2.4.11):** a visible focus indicator on every focusable element; never
  `outline: none` without a replacement; sticky headers and banners don't cover the focused
  element.
- **Alt text (1.1.1):** informative images get `alt` that says what they show (a map's area,
  a figure's point); decorative images get `alt=""`, decorative icons `aria-hidden="true"`.
  Don't repeat the link text or the caption.
- **Dynamic content (4.1.3):** status messages use `role="status"` or `aria-live="polite"`;
  keep `role="alert"` for errors that need attention now.
- **Language and text:** user-facing strings go through `_()`; the page keeps `lang`; text
  reflows at 320 px wide and 200% zoom without horizontal scrolling (1.4.10, 1.4.4).

How to check:

- Run axe on every page your change touches, at desktop and at 320 px wide, against the dev
  stack (`dev/`, http://localhost:5000) or a deployed instance. In a Playwright script use
  `@axe-core/playwright`; from the shell,
  `npx @axe-core/cli <url> --tags wcag2a,wcag2aa,wcag21a,wcag21aa,wcag22aa`, or
  `npx pa11y --runner axe --standard WCAG2AA <url>`. Pages that need a login (the deposit
  form, dashboards) need a signed-in browser session.
- Fix every violation your change introduces. Automated tools find roughly a third of
  problems, so also tab through the page and confirm focus is visible and the order makes
  sense.
- In the PR, list the pages checked and the tool's result, and note any remaining violation
  that comes from upstream InvenioRDM.

## Working from an issue (the factory)

When a `claude` label or an `@claude` comment starts you on an issue:

1. Read the issue and the README sections it touches. If the request is ambiguous, or it
   needs one of the things the rules above forbid, comment with the question or the
   blocker and stop. Don't guess on infrastructure.
2. Work on the `claude/...` branch the action gave you. Keep the change to what the issue
   asks for.
3. Add or update tests for the logic you change, then run `scripts/check.sh` until it passes.
4. Commit in small, descriptive commits and push.
5. Open a **draft** PR with `gh pr create --draft --base main`. Use the template in
   `.github/pull_request_template.md` and fill in every section. Put `Closes #<issue>` in
   the body. Under "Production impact", list each Terraform resource you expect to change,
   and say whether `image/` changed, which means a new image build on merge.
6. Don't mark the PR ready, merge it, or approve deploys. People do that.

On a PR, `@claude` comments ask you to change the branch or answer a question. Push fixes to
the same branch, and reply with what you changed.
