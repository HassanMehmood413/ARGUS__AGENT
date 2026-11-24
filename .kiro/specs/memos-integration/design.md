# Design for the Memos integration

## Architecture

An isolated kind cluster, `argus-memos`, contains one Memos Deployment in
`memos-demo` and one Argus installation in `argus`. Memos uses the official pinned
image and a SQLite volume. Recreate avoids concurrent writers to its volume.
The Service's NodePort has a loopback host mapping, so the app's address survives
rollbacks. Argus's normal customer file is generated separately by Connect.

The integration is Kubernetes-native: Argus's service account reads pods, events,
logs and Deployment history in `memos-demo`. It has no Memos account or database
access. The namespace allowlist and RoleBinding establish ownership.

## Failure and recovery

`Break-Memos.ps1` hardcodes the local example's context and namespace. Before its
single image change, it checks the example annotation, expected container/image
and availability. A missing image is a real bad release; it has no application
logs because the container cannot start, so Kubernetes events are primary evidence.
The watcher opens the incident without an injected alert. A person approves the
normal rollback proposal, then Argus verifies a stable rollout. An authenticated
read of a pre-existing note proves that app data survived pod replacement.

## Verification

Validate the manifests against Kubernetes, run the upstream app, create a note,
generate and apply a customer installer, inspect dashboard API identity, trigger
the bounded failure, verify outage and awaiting approval, approve through the
normal access-code-protected decision endpoint, and check the applied action,
stable health and unchanged note. Keep live credentials and raw rehearsal output
under ignored `tmp/`; publish a credential-free account of the results.
