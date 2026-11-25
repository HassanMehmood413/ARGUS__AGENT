# Memos integration verification

Verified locally on **November 24, 2026**, in a separate kind cluster named
`argus-memos`. The original `argus` and `argus-verify` clusters were not reinstalled.

## Independent application

- Official upstream `neosmemo/memos:26.11.2`, with no source changes, Argus SDK,
  injected failure endpoint or `argus.dev/victim` label.
- One Deployment, its own SQLite volume, non-root process, health checks and
  loopback-only NodePort exposure at port 8088. Kubernetes accepted the manifest
  in both client and server validation, and the app became ready.
- A real Memos account and private note were created through its documented API
  before Argus was installed. The app's page and health endpoint returned HTTP 200.

## Customer installation and ownership

The actual `frontend/src/lib/install.ts` generator used by Connect produced an
installer with `WATCHED_NAMESPACES=memos-demo`, live fixes, built-in rules,
dashboard-only notifications and the local Argus image. kubectl applied it to the
new cluster. No demo chaos privileges were installed, and `DEMO_MODE` stayed false.

The dashboard API reported exactly one app, `memos-demo / memos`, healthy with one
ready replica and `victim=false`. Kubernetes connection checks could read its
namespace. Service-account authorization permitted Deployment patches there,
refused Secret reads there, and refused Deployment patches in `default`.

## Real outage and approved recovery

1. The bounded operator script replaced only this example's Memos image with
   `registry.invalid/argus-example/memos:missing-release`. Its guard refused a
   second break while the expected healthy release was absent.
2. The app became unavailable. Kubernetes reported a real `ErrImagePull` /
   `ImagePullBackOff`; there was no injected incident or Alertmanager request.
3. Argus's watcher opened a Memos incident **66.1 seconds after the image change**.
   The rules proposed rollback, and the incident paused at `awaiting_approval`
   with zero actions. This was a rules diagnosis, not a paid model call.
4. The normal access-code-protected decision API recorded approval as
   `Integration rehearsal`. Argus applied exactly one rollback, with recorded
   before/after images restoring `neosmemo/memos:26.11.2`.
5. Argus verified the new pod healthy and stable **25.1 seconds after its patch**.
   The incident resolved and retained 18 timeline entries. The app again returned
   HTTP 200, the original private note was unchanged, and a new note saved.

These durations describe this local run. The verification time excludes detection,
waiting for a person and initial installation.

The break-and-recover sequence was repeated against the same app and volume. The
second failure created a different watcher incident with no inherited decision or
actions, waited for a new approval, applied its own rollback, and verified healthy
in 25.0 seconds after the patch. The original note was still unchanged. The prepared
app is left healthy; both resolved case files remain available for rehearsal.

The final backend gate passes Ruff, strict mypy and 1,924 tests. The frontend gate
passes TypeScript, 223 tests and the production build. The Kiro structure, steering,
hook definitions and local documentation links validate successfully.

## Two-command Telegram scenario — November 25, 2026

The new helper was exercised against an isolated `argus-tg-check` cluster using
`-DashboardOnly`, without connecting an existing bot or changing the owner's
recording app. A private test note was saved before both faults.

- `unresponsive` stopped the validated upstream Memos server process. The real
  readiness probe failed. Argus's watcher diagnosed it and applied exactly one
  `restart_deployment` automatically, with no decision or approver recorded.
  Recovery was verified healthy 30.1 seconds after the patch.
- `bad-release` changed the image and produced a second watcher incident. It
  paused at `awaiting_approval` with no actions. A clearly labelled verification
  approval through the normal protected HTTP API allowed exactly one rollback.
  Recovery was verified healthy 25.1 seconds after the patch.
- The original note was intact and a new note could be saved after recovery.
  Unknown contexts, missing Telegram setup and a subsequent automatic test during
  cooldown were refused. The approval policy and cooldown were not disabled.
- Ruff, strict mypy and all 1,924 backend tests pass, including the existing
  Telegram formatting, callback authorization, acknowledgement and thread tests.

The temporary test cluster was removed after collecting results. This check proves
the real fault-to-recovery paths and preserves the distinction between automatic
and approved fixes. It does **not** claim a live Telegram delivery or button press.
The owner creates and connects their own new bot for that recording; follow
[TELEGRAM-DEMO.md](TELEGRAM-DEMO.md).

## Other verification limits and recording

A separate fresh recording environment has also been staged with
`recording-kind.yaml`: Memos responds at port 8089 in `argus-recording`, and the
`argus` namespace is absent. The updated Argus image is loaded locally, but the
user performs the Connect download and apply themselves. No new Memos account,
Argus credentials or failure was created during staging. The script refuses a
context outside its two explicitly allowed local examples. See the
[fresh recording guide](FRESH-RECORDING.md) for that sequence.

The installer was generated by executing the same TypeScript function used by the
form. This check did not automate a browser download. Memos's account, note and
recovery checks and Argus's approval check used their real HTTP APIs. Browser
automation was unavailable, so this is not a claim of a captured UI walkthrough.

Private credentials, generated installers and raw rehearsal evidence stay in the
ignored `tmp/memos-customer/` directory. See [README.md](README.md) for the browser
addresses, fresh-install steps and repeatable recording flow. Public hosting,
HTTPS, a published Argus image, live paid-model testing and the final narrated
video remain separate work.
