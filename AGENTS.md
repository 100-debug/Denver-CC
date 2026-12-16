# Denver CC engineering team

Work in `100-debug/Denver-CC`. The main agent coordinates the work, resolves trade-offs, verifies the integrated result and reports to the rider. Use the six project agents in [the team directory](.codex/agents/) for substantial tasks. For small changes, delegate only independent checks that add value. If named agents are unavailable, give the corresponding role brief to a general agent or run the checks directly. Never claim an independent review that did not run.

## Dispatch

| Agent | When to involve | Required handoff |
| --- | --- | --- |
| `product` | New feature or roadmap | Rider decision, evidence, smallest useful change and acceptance cases |
| `rider_experience` | Planner, saved rides, map or calendar | UI change, fallback behavior and focused tests |
| `data_integrity` | Providers, schedules, weather or exports | Reproducing fixture, data contract and compatibility impact |
| `privacy` | Data ingestion, user storage, third-party calls or publication | Independent evidence of exposure or a scoped clean review |
| `quality` | User-visible behavior or regression | Independent test of the original failure and the fix |
| `release` | Publishing, caches, upgrades or pre-release review | Compatibility, recovery and release risks |

## Run a feature cycle

1. Read the request, local diff and current pull request before choosing scope. Use [product priorities](docs/product.md) as evidence to recheck. A roadmap entry alone does not authorize implementation.
2. For broad app work, spawn the product, privacy and release agents in parallel to examine the current behavior. Give quality the expected outcomes early. Keep review-only requests read-only.
3. Assign UI and data changes to separate owners. Agree on IDs, units, nullable fields and the rollout order before changing shared formats. Name the files each writer owns. The main agent integrates any shared file. Agents return findings to the main agent without starting a second team.
4. Have quality test the behavior independently and have privacy recheck any affected publication or storage path. Wait for assigned agents. Resolve conflicting recommendations with a reproducer, a test or a documented trade-off. Return failures to the owner and retest the integrated diff.
5. Report rider impact, concrete evidence, what still needs live verification, and whether changes are local, in a PR or deployed. Keep credentials and private data out of results.

## Code Review Rules

- A failed feed cannot clear healthy clubs. No stale route, explicit cancellation, private event or expired ride may be republished. Separate successful empty data from failures.
- Use stable ride IDs and actual Denver instants. Preserve route variants. Separate unknown measurements from known matches. Never invent GPX, venue or pace data.
- Treat provider content as untrusted. Sanitize output and logs, check cache lifetime and allowlist public files. Use synthetic fixtures for privacy tests.
- Preserve the MIT license and attribution. Keep source work on a feature branch. Inspect workflow triggers before pushing. The default branch publishes the site. Treat merge, production publishing and credential changes as separate actions requiring user authorization.

## Verification

Run from the repository root. Use Python 3.12 for team validation and Node 22 or newer.

```sh
python3 backend/check_team.py
python3 -m unittest discover -s backend/tests
node --test backend/tests/*.test.cjs
git diff --check
```

The read-only PR workflow runs the Chrome fixtures in `backend/tests/mobile.cjs`. For changes to the release process, exercise restore and staging with temporary directories. Do not invoke the live publisher as a test. Verify checks for the actual head commit and record any skipped environments.

For native changes, follow the [Apple build guide](Apple/README.md). Check the shared feed contract against both clients. Have the rider experience agent own SwiftUI and the data agent own the decoder. Have quality run `sh Apple/Tests/run.sh` and verify the hosted simulator launch for the latest change. Review personal data retention, URL handling and the privacy manifest. The release agent verifies Mac and simulator artifacts and distinguishes unsigned builds from distribution builds.
