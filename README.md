# RudderStack SDK E2E action

Dispatch the central server SDK validation workflow and wait for its exact result.
SDK repositories use this action instead of copying the dispatch script.

The action repository is public so public SDK repositories can use it directly.
The test runner stays in the internal `rudderlabs/rudder-sdk-e2e-tests` repository.
The action contains no test credentials or live pipeline configuration.
Publishing an action on GitHub Marketplace is not required.

## Comparing Go majors

Omitting `lane` keeps the original dispatch payload and validates the current
major. Set `lane: next` for Go v5 source commits or PR merge candidates. The
result must identify the requested lane and module, even when both SDKs declare
the same version. The verified `report` includes `skipped_cases` with the case
name and required behavior.

After a repository rotates, pass `lane: current` and `sdk-major: '5'` for a Go
release PR into `main`. Use `lane: previous` and `sdk-major: '4'` for a patch PR
into `main-v4`. The central mapping controls which majors are enabled. The
caller cannot select a branch by name. A mismatched base, module, major, or
result fails validation. The SDK's source version can lag its module major.

For a published release or manual tag retry, pass `lane: previous` to the
reusable published workflow for maintenance releases. An exact tag supplies
the major. Current remains the default. Published `next` is unsupported.
Retire the comparison workflow when the integration branch becomes current.

For an opt-in comparison, apply `run-sdk-e2e` to a same-repository PR targeting
`v5.0.0`. Run two jobs with fail-fast disabled. Only the current job supplies
`baseline-sha`, resolved from the current branch tip using the caller's read
token. The central workflow checks branch ancestry. The next job uses the PR
merge SHA and number as usual. Keep release gates separate from comparisons.
Deploy the central workflow before updating callers to a reviewed action SHA.

## Usage

Run on a Linux runner with Bash and Python 3.9–3.14. The action uses only the
Python standard library. No checkout of the SDK repository is required.

Pin `rudderlabs/github-action-sdk-e2e` to a reviewed full commit SHA.
Replace `ACTION_COMMIT_SHA` below with that SHA.

```yaml
name: Server SDK E2E

on:
  pull_request:
    branches: [master]
    types: [opened, reopened, synchronize]

permissions:
  contents: read

jobs:
  validate:
    # Fork and Dependabot PRs cannot access the release App secret.
    if: >-
      github.event.pull_request.head.repo.full_name == github.repository &&
      github.actor != 'dependabot[bot]' &&
      github.event.pull_request.user.login != 'dependabot[bot]' &&
      startsWith(github.head_ref, 'release-please--')
    runs-on: ubuntu-latest
    timeout-minutes: 55
    steps:
      - name: Harden the runner
        uses: step-security/harden-runner@dc2769abcc0fcfbadfc1df54081c1608579ef6b2 # v2.22.2
        with:
          egress-policy: audit
      - name: Create a central validation token
        id: token
        uses: actions/create-github-app-token@bcd2ba49218906704ab6c1aa796996da409d3eb1 # v3.2.0
        with:
          client-id: ${{ vars.RELEASE_APP_CLIENT_ID }}
          private-key: ${{ secrets.RELEASE_PRIVATE_KEY }}
          owner: rudderlabs
          repositories: rudder-sdk-e2e-tests
          permission-actions: write
      - name: Run SDK E2E
        id: e2e
        uses: rudderlabs/github-action-sdk-e2e@ACTION_COMMIT_SHA
        with:
          token: ${{ steps.token.outputs.token }}
          suite: full
```

Reuse the existing release App credentials already available to the SDK workflow.
Verify that its installation includes the central test repository and grants
Actions write permission. Scope the generated token to that repository and
permission, as shown above. A separate E2E App or private key is not required.

Use the identifier configured by the repository's release workflow. Node uses
`client-id: vars.RELEASE_APP_CLIENT_ID`; Go currently uses the supported legacy
`app-id: vars.RELEASE_APP_ID` input. The Client ID and numeric App ID are distinct.
Keep the private key in GitHub Secrets and pass only the generated token to this
action. The caller's ordinary `GITHUB_TOKEN` cannot dispatch into the internal
test repository.
The example runs full live E2E only on Release Please PRs. Normal build, unit,
and integration checks remain separate checks on every SDK PR. The central
repository runs its local harness tests in its own CI. Do not check out or execute SDK candidate code in
the caller job that holds App credentials. Fork and Dependabot PRs skip this job;
do not copy the release App key into Dependabot secrets.

Full PR validation requires the central SDK-6012 and SDK-6015 implementations. It tests the
current synthetic PR merge commit, sends through the real development pipeline,
and requires verified delivery and verified deletion of owned resources. The SDK container
receives only the dedicated dev source submission key and test identifiers;
workspace/GitHub credentials remain outside. Treat that source key as visible
to candidate code. The action verifies the result's PR number, commit and run.
A PR result cannot be used as non-PR publication evidence.

Require the caller's stable check and an up-to-date release branch before
merging. Let the official Release Please action publish normally after merge;
no custom version/changelog recovery or duplicate post-merge full gate is
needed. Keep exact published-package acceptance separate. It checks the package
consumers download, rather than promising identical bytes from a later rebuild.
A failed release PR remains open while a separate fix is merged and Release
Please refreshes the candidate. Do not cancel central live runs during cleanup.

Rollout: central live-PR support → reviewed shared action pin → SDK caller and
required-check configuration → recorded full live acceptance on the release PR.
Credential-free action tests do not establish that live acceptance.

## Published package validation

The reusable workflow `.github/workflows/published-sdk-e2e.yml` validates the
**published package**, not a source candidate. After the SDK's native publisher
has completed successfully, call the workflow on the `release: published` event.
For a validation-only retry of an existing published version, use
`workflow_dispatch` on its release tag; do not republish or dispatch the central
suite from a PR or branch. The caller must pass its exact stable package version
(`X.Y.Z` or `vX.Y.Z`). Both input spellings require the canonical `vX.Y.Z`
release tag; the central published-package validator verifies that tag.
Bare release tags, prereleases, and drafts are rejected.

Pin the **reusable workflow** to a reviewed full commit SHA when it is merged;
do not use `./.github/workflows/...` across repositories. The caller job must
allow `contents: read` (the preflight reads the caller's release and tag), pass
the existing release App secret explicitly, and use exactly one release App
identifier. Use the identifier already configured in the SDK's release workflow.
The shared workflow accepts either identifier for every approved SDK. Current Go
callers use `vars.RELEASE_APP_ID`; the other eight callers use
`vars.RELEASE_APP_CLIENT_ID`.

In the SDK's existing `release: published` workflow, add this job under `jobs:`
after the native publisher job. Replace `publish` with the job that verifies the
package on the public registry. The `needs:` dependency allows acceptance only
after that job succeeds. Do not add `workflow_dispatch` to the publisher for
validation retries:

```yaml
  published-e2e:
    needs: publish
    permissions:
      contents: read
    uses: rudderlabs/github-action-sdk-e2e/.github/workflows/published-sdk-e2e.yml@WORKFLOW_COMMIT_SHA
    with:
      package-version: ${{ github.event.release.tag_name }}
      release-app-client-id: ${{ vars.RELEASE_APP_CLIENT_ID }}
    secrets:
      RELEASE_PRIVATE_KEY: ${{ secrets.RELEASE_PRIVATE_KEY }}
```

Create a separate `.github/workflows/retry-published-sdk-e2e.yml` for manual
validation of an existing release. This workflow has no publisher job or
publishing credentials:

```yaml
name: Retry published SDK E2E

on:
  workflow_dispatch:
    inputs:
      package-version:
        description: Existing published stable version to revalidate
        required: true
        type: string

permissions: {}

jobs:
  published-e2e:
    permissions:
      contents: read
    uses: rudderlabs/github-action-sdk-e2e/.github/workflows/published-sdk-e2e.yml@WORKFLOW_COMMIT_SHA
    with:
      package-version: ${{ inputs.package-version }}
      release-app-client-id: ${{ vars.RELEASE_APP_CLIENT_ID }}
    secrets:
      RELEASE_PRIVATE_KEY: ${{ secrets.RELEASE_PRIVATE_KEY }}
```

The retry workflow must exist on the SDK's default branch and at the selected
release tag. Use the CLI to dispatch that tag explicitly. Replace
`SDK_REPOSITORY` and `X.Y.Z` with the SDK repository and existing release version:

```sh
gh workflow run retry-published-sdk-e2e.yml \
  --repo rudderlabs/SDK_REPOSITORY \
  --ref vX.Y.Z \
  -f package-version=X.Y.Z
```

The tag and package version must identify the same release. The web UI's branch
selector cannot select the required release tag. See GitHub's
[manual workflow requirements](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)
and the CLI's [tag ref option](https://cli.github.com/manual/gh_workflow_run).

For Go, replace `release-app-client-id` in both jobs with
`release-app-id: ${{ vars.RELEASE_APP_ID }}`. Keep publication and public-registry
verification in the SDK's release workflow; the retry workflow cannot invoke
them. Do not run validation for release candidates or fork PRs. The preflight,
before any App token is created, checks the approved SDK
repository, inherited ref and SHA, the published release, and the tag's commit
(including annotated tags) using the caller's read-only token. The generated App
token is limited to Actions write on `rudder-sdk-e2e-tests` and is revoked at
job completion. The workflow runs the full suite and exposes `run-id` and
`run-url` outputs on success. On failure, use the central run URL in the logs or
job summary; failed reusable jobs may not deliver outputs. A retry never cancels
a previous central run; inspect that run and its cleanup before retrying.

The composite action above remains the entry point for source candidates. The
reusable workflow pins the merged shared result verifier at
`b5370b94e03b098f67cafa3dc8871c52092507f2`. Central PR #32 provides published
adapters and version selection; merged central PRs #33 and #35 provide shared
isolation and validation results. Pin each SDK caller to the reviewed reusable
workflow commit after this workflow merges. Record hosted delivery and cleanup
acceptance at each SDK's next normal release. No SDK callers are changed here.

## Interface

| Input | Default | Purpose |
| --- | --- | --- |
| `token` | Required | Short-lived GitHub App token for central dispatch and polling. |
| `suite` | `full` | Full live delivery for the selected SDK. Local tests stay in central CI. |
| `package-version` | Empty | Exact stable published version (`X.Y.Z` or `vX.Y.Z`). |
| `pr-number` | Unset | Explicit PR number for a trusted caller; requires `merge-sha`. |
| `merge-sha` | Unset | Explicit full lowercase current PR merge SHA; requires `pr-number`. |
| `timeout-seconds` | `3000` | Wait budget from 1 to 3000 seconds. Set the caller job timeout higher. |

| Output | Purpose |
| --- | --- |
| `run-id` | ID returned by GitHub for this dispatch. |
| `run-url` | Link to that run. Also written to the job summary. |
| `report` | Verified shared validation result JSON after full validation. |
| `validated-sha` | Commit from the verified result. Check its selection before using it for publication. |
| `package-file` | Local path to the verified tested package, when the adapter includes one. |

By default, the action derives the source repository and SHA from the caller's
GitHub event. For `pull_request`, it also sends the PR number from
`refs/pull/<number>/merge`. A trusted workflow that runs at a different event
SHA (for example, a base-branch workflow selecting a Release Please PR) may
pass both `pr-number` and `merge-sha` to select an explicit PR candidate:

```yaml
# In a trusted job, after retrieving the current PR number and merge_commit_sha
# from the GitHub API without checking out or executing PR-controlled code:
- uses: rudderlabs/github-action-sdk-e2e@ACTION_COMMIT_SHA
  with:
    token: ${{ steps.token.outputs.token }}
    suite: full
    pr-number: ${{ steps.candidate.outputs.pr-number }}
    merge-sha: ${{ steps.candidate.outputs.merge-sha }}
```

Both inputs are required together; partial, malformed, or conflicting
`pull_request` inputs fail before dispatch. On `pull_request_target`, explicit
PR numbers must match the event payload's PR number or dispatch fails.
Explicit inputs are claims,
not authorization: this action keeps the existing `selection: auto` central
contract, which checks repository eligibility and verifies that the supplied
SHA is the PR's **current merge SHA**. It never trusts a bot actor or branch
prefix as proof. The central harness checks current PR merge parents before testing and again
before recording success. A changed candidate invalidates the result. Strict
up-to-date required checks also protect the interval between CI and merge. For the Node release gate, use a separate caller PR pinned to the
reviewed full action commit and link it to this action change. Require a
stable aggregate check for eligible PRs and define fork, Dependabot, and
skipped-job behavior in that caller; review the required-check rule separately
and verify repository rules before claiming enforcement. This action alone
cannot gate npm publication or control upload order. Its current source-candidate
adapters support Go and Node; other SDKs need central adapter support before
using this action.

## Published-package validation

After the publishing job succeeds, call the action with `suite: full` and
`package-version: ${{ needs.publish.outputs.version }}`. Export that version from
the exact release commit used by the publishing job. The central workflow checks
that the corresponding `vX.Y.Z` tag resolves to the event commit and belongs to
the SDK's default-branch history. It installs the exact public registry package,
checks its resolved version and integrity, then runs the existing delivery and
cleanup checks. No SDK source package is substituted in this mode.

Deploy central `package_version` support before adopting this input. Published
adapters cover Go, Node, Python, Ruby, Ruby Sync, PHP, Rust, .NET and Java; each SDK
still needs its own caller workflow. This interface alone does not enable those
release workflows. PR events, ranges, prereleases and `latest` are rejected.

Keep the pre-publication source check before publishing and the published-package
check after publishing. For Go and PHP, creating the version tag starts
publication, so a release-event check is already post-publication. Report release
acceptance only after the published-package check passes. If acceptance fails,
the package remains published.

Retry only the failed validation job, or dispatch a validation-only workflow at
the existing release tag with the same exact package version. Never rerun a
successful publishing job merely to repeat E2E. Keep the shared action pinned to
a reviewed full commit SHA in both paths. Candidate and published invocations
use distinct request IDs, even within one caller run.

The target is fixed to `server-sdk-validation.yml` on `main` in
`rudderlabs/rudder-sdk-e2e-tests`. That workflow must be deployed before use.
The action uses GitHub API version `2026-03-10`, which returns the dispatched run
ID directly. It verifies the run's repository, workflow, event, branch, and request
identity on every poll. It never guesses the latest matching run.

GitHub can briefly return the workflow name before expanding the request-specific
run title. The action waits up to 30 seconds for that title while checking all
other identity fields. This wait is part of the overall timeout. A completed run
must have the exact request title before its result can pass.

Only a `success` conclusion passes. Failed, cancelled, skipped, mismatched, or
timed-out runs fail the action. API errors and missing run IDs also fail.
The action does not retry the dispatch POST because that could start duplicate
runs. Once dispatched, the run URL remains available even if validation fails.

Timeout or cancellation of the caller does not cancel the central run. A live
run may need to delete its owned resources. Inspect the linked run before retrying.
The caller controls triggers and release dependencies. The action does not
change branch protection or require release-please to wait for E2E.

## Verified SDK validation results

After a successful full, non-PR run, the action verifies the current shared
central result contract. Reliability runs use exact-run success and do not export
a full result. Source candidates and published packages use the same verifier.

The bundle is named `sdk-validation-result-<sdk>-<run ID>-<attempt>` and contains
`validation-result.json` plus an optional tested package. The action uses the
returned central run ID and attempt, requires exactly one matching non-expired
artifact, and verifies its GitHub SHA-256 archive digest. Downloads are bounded.
The GitHub credential is sent only to the API, never to the signed archive URL.

The result must match the request, run, attempt, SDK, repository, commit, package,
and selection. The SDK/package identity table contains data only; registry and
source installation stay in the central harness. Published results must match
the exact requested version and carry integrity evidence. Candidate results
must carry a source tree. Delivery, owned resource deletion and cleanup verification must all be
verified. Any missing or mismatched result fails the action, even when the
central run concluded successfully. Run ID and URL remain available on failure.

When the bundle includes a tested package, the action verifies SHA-256 and
SHA-512 integrity before retaining those bytes in a private temporary directory.
It exports the path through `package-file`. The action never extracts or executes
the native package. Unexpected archive entries, unsafe filenames and corrupted
bytes fail validation. The package remains available for the rest of the job.

Before publication, the SDK publisher must require `selection=candidate` and
compare the expected SDK, repository, commit, package, version and source tree.
A published-package result cannot authorize source publication. Recheck the
current branch immediately before creating the tag or uploading the package.
If the adapter produces a package, publish the verified `package-file` bytes, or
reject a rebuild whose checksum differs. Parse `report` as JSON, never as shell
code. Keep independent post-publication acceptance and final notification gates.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m pip install -r requirements-dev.txt
python3 -m ruff check .
go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.12
"$(go env GOPATH)/bin/actionlint" -shellcheck=
```

Tests simulate the GitHub API and do not dispatch real workflows. CI checks each
Python minor version from 3.9 through 3.14. Prefer a currently supported Python
release for callers; the older versions are retained for compatibility.
The CLI and composite tests cover success, propagated failure, retained outputs,
missing credentials and transport-error redaction. All tests are credential-free.
The required `test` check fails if any matrix or lint job fails or is skipped.
Superseded local CI runs are cancelled; live central runs are never cancelled.

PR titles use Conventional Commits with lowercase subjects. The organization
title action skips bot authors, so reviewers must also check bot PR titles.
CODEOWNERS requests SDK team review. Dependabot and pinact delay external action
updates by seven days; internal `rudderlabs/*` actions are exempt. All action
references remain pinned to full commit SHAs.

## Releasing this action

Release Please runs on `main` with the existing release App. Its short-lived
token has contents and pull-request write access to this repository only.
The ordinary workflow token remains read-only. No npm package is published.

The first releasable commit after bootstrap commit
`8fcd9661885616652b992c1fea8df5c2a163f6e2` starts the `1.0.0` release PR.
The empty initial manifest means there is no previous release. `version.txt`
starts at `0.0.0` as an unreleased placeholder; it is not a published version.
The bootstrap boundary is ignored after the first release. Subsequent versions
follow Conventional Commits: fixes increment patch, features increment minor,
and breaking changes increment major. CI, docs and maintenance entries are hidden
from user-facing notes and do not alone require a release.

Review the generated version/changelog PR and its checks. Merging that release PR
creates the version tag and GitHub release. It does not publish or release an SDK.
Consumers continue to use full commit SHAs with version comments. Resolve the
approved version tag to its commit and update consumer pins in reviewed PRs;
there is no mutable major-version tag. Full live acceptance remains in each SDK's
normal release process.

## License

MIT

## Deployment dependency

This revision requires the ephemeral lifecycle result contract (schema 2) from
central SDK-6015. The previous schema described restored persistent pipelines.
The new schema requires `pipeline_mode: ephemeral`, `resources_destroyed: true`,
and `cleanup_verified: true`. Old results are rejected.

Deploy the central lifecycle, this action, and caller pins as a coordinated
rollout. Update the reusable published workflow's internal action pin too.
Existing callers pinned to the old verifier cannot consume the new contract.
Keep these PRs unmerged until the dependent caller updates are ready.
