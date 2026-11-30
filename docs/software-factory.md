# Software factory

How a change gets from an idea to production in this repository, and which parts are
automated. Two layers:

1. **Pipeline**: PR checks, a Terraform plan against the real state, and a deploy on merge
   to `main`. It replaces running `scripts/deploy.sh` by hand.
2. **Agent**: Claude Code in GitHub Actions takes a labelled issue to a draft PR, reviews
   PRs, and fixes its own failing CI.

People stay at three gates: they **label** the issue, **merge** the PR, and **approve** the
production deploy.

```
issue ──label `claude`──▶ claude.yml ──▶ claude/<branch> + draft PR
                                            │
            ┌───────────────────────────────┤ PR checks
            │                               ▼
            │        ci.yml            python tests, image build (if image/ or dev/ changed)
            │        terraform.yml     fmt, validate, tflint
            │        terraform-plan.yml  plan vs real state (envs/, modules/), after approval ◀── gate
            │        claude-review.yml   first-pass review comments
            │                               │
            └── claude-ci-fix.yml ◀─ fail ──┤ (claude/* branches, ≤3 attempts)
                                            │
                            person marks ready, reviews, merges ◀── gate
                                            ▼
                         deploy.yml  plan (terraform-plan env) ─▶ approve (production env) ◀── gate
                                     apply platform ─▶ Cloud Build image ─▶ apply app
                                     ─▶ image_tag written back to the invenio-tfvars-app secret
```

## Workflows

| File | Trigger | Identity | Does |
|---|---|---|---|
| `ci.yml` | every PR, push to `main` | none | `scripts/check.sh python`; Docker build of `image/` (not pushed) when `image/` or `dev/` changed |
| `terraform.yml` | every PR, push to `main` | none | `terraform fmt`, `validate`, `tflint` (existing) |
| `terraform-plan.yml` | PRs touching `envs/`, `modules/` | `ci-plan` via env `terraform-plan-pr` | `terraform plan -lock=false` for platform and app, in the job summary |
| `deploy.yml` | push to `main` touching `image/`, `envs/`, `modules/`; manual | `ci-plan`, then `ci-deploy` via env `production` | plan, wait for approval, apply, build, apply |
| `claude.yml` | `claude` label / assignment on an issue; `@claude` in a comment | GitHub App token only | implement, push, open a draft PR; iterate on PR comments |
| `claude-review.yml` | PR opened / ready / reopened | GitHub App token only | inline review comments plus a summary |
| `claude-ci-fix.yml` | `ci` or `terraform` failed on a `claude/*` PR | GitHub App token only | read the failed log, fix, push; stops after 3 `ci-autofix:` commits |

`scripts/check.sh` is the one verification command. CI, the agent and people all run it.

## Guardrails

- **The agent has no cloud access.** Its jobs run in no GitHub environment, and the
  Workload Identity Federation provider only accepts tokens from jobs that do
  (`attribute_condition` in `bootstrap/github_ci.tf`). `.claude/settings.json` also denies
  `gcloud`, `kubectl`, `helm`, `terraform apply/state/import`, the deploy scripts and
  reading `*.tfvars`. `CLAUDE.md` gives the rules it works by.
- **The agent can't change the gates.** GitHub App tokens can't modify
  `.github/workflows/`, so the agent can't loosen these workflows. It also can't merge
  (`gh pr merge` is denied, and branch protection should require a human review).
- **Only people with write access trigger the agent.** `claude-code-action` checks it.
  Fork PRs are skipped by the review, plan and fix workflows.
- **A PR plan needs a person.** A Terraform plan runs the PR's code (data sources,
  providers) as `ci-plan`, which can read state and therefore secrets. The
  `terraform-plan-pr` environment requires a reviewer first. The `terraform-plan`
  environment, which `deploy.yml` uses for already-merged code, doesn't.
- **A production apply needs a person.** The `production` environment requires a reviewer,
  who should read the plan job's summary first. `ci-deploy` can change project IAM
  (owner-equivalent), so that approval is the control. Its trust binding lives in
  bootstrap, which CI never applies.
- **The CI-fix loop is bounded.** After 3 attempts it comments and stops. It's told to fix
  code, never checks.
- **Deploys are serialized** (`concurrency: deploy-production`, never cancelled
  mid-apply).

## One-time setup

### 1. GCP (a project owner, locally)

```bash
cd bootstrap
# terraform.tfvars: add  github_repository = "DataIntegrationGroup/invenio-infra"
terraform apply
terraform output github_actions_variables
```

That creates the `github` Workload Identity pool, the `ci-plan` and `ci-deploy` service
accounts, and the empty secrets `invenio-tfvars-platform` and `invenio-tfvars-app`.

Turn on the GKE control plane's DNS endpoint so GitHub-hosted runners (no fixed IP) can
reach the cluster. The app stack uses it automatically once the platform output exists:

```bash
# envs/prod/platform/terraform.tfvars:  gke_dns_endpoint = true
cd envs/prod/platform && terraform apply
```

Upload the tfvars CI should use (they stay gitignored):

```bash
scripts/ci_tfvars.sh push platform
scripts/ci_tfvars.sh push app
```

### 2. GitHub (a repository admin)

- **Variables** (Settings → Secrets and variables → Actions → Variables): the five values
  from `github_actions_variables` (`GCP_WORKLOAD_IDENTITY_PROVIDER`,
  `GCP_PLAN_SERVICE_ACCOUNT`, `GCP_DEPLOY_SERVICE_ACCOUNT`, `TF_STATE_BUCKET`,
  `GCP_PROJECT_ID`). Until they are set, the plan and deploy workflows skip.
- **Secret**: `ANTHROPIC_API_KEY` for the agent workflows.
- **Claude GitHub App**: install it on the repository (https://github.com/apps/claude), or
  run `/install-github-app` from Claude Code.
- **Environments** (Settings → Environments):
  - `terraform-plan-pr`: required reviewers.
  - `terraform-plan`: deployment branches limited to `main`.
  - `production`: required reviewers, deployment branches limited to `main`, and
    "prevent self-review" if the team is big enough.
- **Label**: create `claude`.
- **Branch protection on `main`**: require a PR, one approving review, and the
  `python tests` and `validate` / `tflint` checks. The image build runs only when `image/`
  or `dev/` changes, so don't make it required.

### 3. Day to day

- **Start agent work**: open an issue from the "Task for the coding agent" template, then
  add the `claude` label. Give feedback on the PR with `@claude ...`.
- **Deploy**: merge to `main`, read the `deploy` run's plan summary, and approve
  `production`. To roll the image without a code change, run `deploy` manually with
  `build_image`.
- **Local applies still work.** Run `scripts/ci_tfvars.sh pull app` first. The deploy
  writes the `image_tag` it rolled out to the secret, and a stale local tfvars would roll
  the site back.

## Known limits

- The app plan in `deploy.yml` uses the running `image_tag`. A new image's tag only exists
  after the build, so the image rollout isn't in the plan the reviewer approves. It is the
  same `helm_release` change every image deploy makes.
- The apply job re-plans rather than applying the reviewed plan file. A saved plan would
  carry secrets into a workflow artifact. If state moves between the two jobs, the apply
  can differ from what was reviewed. Deploys are serialized, so only a local apply in that
  window could cause it.
- `ci-deploy`'s role list covers what the stacks manage today. A new kind of resource may
  need another role in `bootstrap/github_ci.tf`, and a person has to apply that.
- `bootstrap/` itself is never planned or applied by CI.
