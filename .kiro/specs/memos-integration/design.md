# Design for the Memos integration

## Architecture

The prepared kind cluster, `argus-memos`, contains one Memos Deployment in
`memos-demo` and one Argus installation in `argus`. Memos uses the official pinned
image and a SQLite volume. Recreate avoids concurrent writers to its volume.
The Service's NodePort has a loopback host mapping, so the app's address survives
rollbacks. Argus's normal customer file is generated separately by Connect.

The fresh recording variant, `argus-recording`, exposes an independent Memos at
8089 and initially has no `argus` namespace. The operator uses the Connect form
and applies the downloaded file, then opens its dashboard on port 8021. The local
image is built and loaded ahead of time without installing the agent. Existing
rehearsal data is preserved in the other cluster.

The integration is Kubernetes-native: Argus's service account reads pods, events,
logs and Deployment history in `memos-demo`. It has no Memos account or database
access. The namespace allowlist and RoleBinding establish ownership.

## Failure and recovery

`Break-Memos.ps1` accepts only the two named local example contexts and fixes the
namespace to `memos-demo`. Before its
single image change, it checks the example annotation, expected container/image
and availability. A missing image is a real bad release; it has no application
logs because the container cannot start, so Kubernetes events are primary evidence.
The watcher opens the incident without an injected alert. A person approves the
normal rollback proposal, then Argus verifies a stable rollout. An authenticated
read of a pre-existing note proves that app data survived pod replacement.

## Telegram-first recording

`telegram-kind.yaml` starts a fresh Memos at port 8090 in `argus-telegram`. The
operator creates their own bot, chooses Telegram in Connect and installs Argus
with port 8022 for local access. Staging does not link an existing bot for them.

The recording overlay removes the liveness probe and sets a five-second
termination grace period, retaining readiness. For `unresponsive`, the operator
helper sends SIGSTOP only to the validated Memos task inside the named kind node.
The real process stops answering; the normal watcher and guarded low-risk restart
must provide recovery. For `bad-release`, it changes only the image. Neither path
opens an incident, repairs the app or calls the decision endpoint. Production
defaults and Argus's approval and cooldown guards remain intact.

The helper validates the context allowlist, app annotation and image, readiness,
live Argus connection, Telegram approvals and absence of an active incident. A
previous applied fix in cooldown prevents a misleading automatic demonstration.
`-DashboardOnly` permits isolated API verification without sending Telegram messages.

## Verification procedure

Validate the manifests against Kubernetes, run the upstream app, create a note,
generate and apply a customer installer, inspect dashboard API identity, trigger
the bounded failure, verify outage and awaiting approval, approve through the
normal access-code-protected decision endpoint, and check the applied action,
stable health and unchanged note. Keep live credentials and raw rehearsal output
under ignored `tmp/`; publish a credential-free account of the results.
