# Local release verification

Verified on **November 24, 2026** from a clean source export, with no developer
environment file or local database included.

| Check | Result |
| --- | --- |
| Backend | Ruff and strict mypy pass; 1,909 pytest tests pass |
| Frontend | TypeScript, 213 tests and production build pass |
| Container | Builds successfully and runs as user 10001:10001 |
| Production browser | Five routes at 375, 768 and 1440 px, reduced motion on/off; 30 checks pass, no horizontal overflow or page errors |
| Connect privacy | Zero API requests while preparing and downloading an install file; no credential writes to browser storage |
| Secrets | Existing 112-commit history and clean exported source pass gitleaks |

## Installation and recovery on a fresh cluster

A separate kind cluster, `argus-verify`, was created alongside the existing demo.
It had the five victim Deployments, a default storage class and no Prometheus or
Alertmanager. A file downloaded through Connect installed Argus with a scoped
service account and persistent SQLite volume.

1. The watcher detected memory-zombie. Approving it in the dashboard recorded a
   dry-run action; its memory limit stayed at 64Mi.
2. After enabling live mode and restarting Argus, the same persistent problem got a
   fresh diagnosis and approval. The actual patch raised memory from 64Mi to 128Mi.
   Recovery was verified healthy and stable 25.1 seconds after the patch.
3. Frozen-specter recovered through an automatic low-risk restart, without a human
   decision. Its recovery check also took 25.1 seconds.
4. Crash-wraith was escalated with zero actions because its own code keeps exiting.
5. With demo-only chaos enabled, the dashboard broke cursed-release. The watcher
   detected the image failure, a dashboard approval allowed rollback, and verification
   passed. The complete click-to-recovery flow took 98 seconds in this run.
6. Reports and nonempty audit timelines for four checked incidents survived
   application restarts. The crash loop and bad release each retained one incident.

Kubernetes authorization checks refused Secret reads, pod deletes and Deployment
patches outside the watched namespace, while permitting the required patch inside
it. These are local integration measurements, not a production SLA.

## Evidence

- [Dashboard after real recovery](images/dashboard.png)
- [Connect page](images/connect.png)
- Automated regression coverage in `backend/tests/test_watcher.py`,
  `frontend/src/lib/install.test.ts` and `frontend/src/pages/ConnectPage.test.tsx`.

The local rehearsal recording is kept outside source control in
`tmp/qa/rollback-walkthrough.webm`. It contains the real UI workflow and is not the
final narrated submission video.

## Remaining publication requirements

The GitHub repository is private. The default versioned container image has not been
released with public pull access. A public demo host and public YouTube video do not
exist yet. Entrant eligibility, private judge credentials, optional-prize evidence
and the final Devpost submission still need the owner's account actions. The Kiro
hook commands pass; automatic hook execution should be demonstrated with an actual
Kiro execution log. The submission is not complete until these external requirements
are met.
