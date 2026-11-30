## What and why

<!-- One paragraph. Link the issue: Closes #123 -->

## Production impact

<!-- What merging does, via .github/workflows/deploy.yml: -->
- Platform resources changed:
- App resources changed:
- `image/` changed (new image build and rollout): yes / no
- Anything destroyed or replaced:

## Verification

- [ ] `scripts/check.sh` passes
- [ ] `terraform-plan` summary reviewed (if `envs/` or `modules/` changed)
- [ ] Docs updated (README, staff guide) if behaviour changed
