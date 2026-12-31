# Main-branch images

Every green push to `main` publishes one container image for the home PC install in Compose. The pull deployer runs these images. Release tags (`v1.2.3`) still come from `release.yml`.

```mermaid
flowchart LR
  M[Push to main] --> CI[CI green]
  CI --> B[Build amd64]
  B --> S[Smoke test]
  S --> P[Push sha-&lt;sha&gt;]
  P --> A[Attest provenance]
  A --> R[Prune old sha- images]
```

## What gets published

- Name: `ghcr.io/<owner>/<repo>:sha-<full commit sha>`, lower case. One platform: `linux/amd64`.
- The workflow is `.github/workflows/images.yml`. It starts when the CI workflow finishes on a push to `main`, and only if CI passed. A pull request never publishes. The job checks out `main` and moves to the CI commit only when git finds that commit in the history of `main`.
- The pushed image is the exact image the smoke test ran. It is tagged and pushed, never rebuilt.
- A provenance attestation is pushed with it. Check it with `gh attestation verify oci://ghcr.io/<owner>/<repo>:sha-<sha> --owner <owner>`. `deploy/scripts/deploy.sh` and `rollback.sh` run this check on the pulled digest before they run an image, and refuse one that fails (docs/deploy.md, Updates).
- The job summary shows the tag and the digest. Deploy by digest (`@sha256:...`), not by tag.
- Rebuild the current `main` by hand: Actions, Images, Run workflow.

## The smoke test

`deploy/scripts/image-smoke.sh IMAGE` runs on every pull request (the `image` job in `ci.yml`) and again before the push. It fails when:

| Check | Fails when |
|---|---|
| Size | the image is over 1.5 GB (`IMAGE_MAX_MB`, default 1536) |
| Start | the container is not healthy within 2 minutes, under an init as in Compose |
| Migrations | `stonks db init` fails in its own container |
| Build | the console or the licence notices (`THIRD_PARTY_LICENSES.txt`, `THIRD_PARTY_NOTICES.md`, `web/dist/3rdpartylicenses.txt`) are missing, or the app does not run as uid 10001 |
| Stop | `docker stop` has to kill the app (exit 137 or the full grace period), the app was OOM killed, or it exits with a code other than 0 or 143 |

The stop check matters because Compose stops the api with SIGTERM. The api must drain and exit by itself, never wait to be killed.

## Retention

After each publish, `tools/ghcr_retention.py` deletes old `sha-` images. It keeps:

- the 30 newest `sha-` images,
- every image younger than 30 days (rollback, and the 14 day frozen folder after the cutover),
- every version with another tag (`v1.2.3`, `latest`),
- every untagged version (parts of multi-arch releases and attestations).

Try it without deleting: `GITHUB_TOKEN=... uv run python -m tools.ghcr_retention --owner <owner> --package <repo> --dry-run`.

If pruning fails, the run shows a warning and the image stays published. The usual cause is that the repository lacks admin access to the package: package settings, Manage Actions access, give the repository the Admin role.

## Public package

The owner chose a public package (2026-12-07), so the PC pulls without a token. A new GHCR package starts private. Set it once: the package page on GitHub, Package settings, Change visibility, Public. Until then each publish run shows a warning. The image holds no secrets: `.dockerignore` keeps `.env`, data and databases out.
