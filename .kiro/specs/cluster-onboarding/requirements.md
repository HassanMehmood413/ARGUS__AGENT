# Requirements for cluster onboarding

## Introduction

Install Argus without first installing an observability stack. Argus watches pods
itself; a Connect section at the end of the public landing page creates a local install file. This
continuation spec describes the watcher and existing deployment manifests.

## Glossary

- **Watcher**: the process-owned loop that reads watched namespaces.
- **Problem**: a sustained OOM kill, crash loop, image failure or unready process.
- **Simulation**: an incident whose recorded actions all have status `dry_run`.
- **Connect**: the client-only installer at `/#connect`; `/connect` redirects there.
- **Business instance**: one business's Argus installation, dashboard and database
  in its own Kubernetes cluster. Namespace, Deployment and pod identify its apps.

## Requirements

### R1 Detect problems without an external alert source

1. WHEN cluster mode is real and `WATCH_INTERVAL_SECONDS` is nonzero, Argus SHALL
   read watched namespaces at that interval using the existing guarded client.
2. WHEN an OOM persists for 30 seconds, an image failure for 60 seconds, or a crash
   loop or unready running container for 120 seconds, the watcher SHALL report it
   through the same incident-opening function as Alertmanager.
3. The watcher SHALL ignore terminating pods and tolerate brief gaps between crashes.
4. WHEN a namespace read fails, Argus SHALL continue with other namespaces and log
   only the exception kind, without provider error text.
5. WHEN the interval is zero or cluster mode is fake, the watcher SHALL not start.

### R2 Investigate one problem once

1. WHEN concurrent detectors report one workload, Argus SHALL create at most one
   open incident in its supported single-process deployment.
2. The watcher SHALL suppress a handled problem of the same ReplicaSet, including
   after restart, until it goes away and recurs. Failed investigations may retry
   after 15 minutes.
3. WHEN live fixes are enabled after a completed simulation, Argus SHALL investigate
   a persistent problem afresh without copying the old approval.
4. WHEN Argus shuts down, the watcher SHALL cancel and await its owned runs.
5. Existing namespace restrictions, action bounds, approval policy, revision checks,
   at-most-once intents and verification SHALL apply to watcher incidents.

### R3 Generate a private install file

1. The Connect form SHALL work without the backend, make no API requests and write no
   choices or credentials to browser storage.
2. The operator SHALL choose namespaces, dry run or live fixes, rules or an AI
   provider, and exactly one of dashboard only, Telegram or Slack. Dry run, rules
   and dashboard only are defaults. Switching channels SHALL discard the previous
   channel's credentials; a generated file SHALL never enable both channels.
3. Secrets SHALL be masked. Invalid fields SHALL be revealed and focused, including
   inside collapsed sections, before file generation.
4. The file SHALL include the namespace, service account, scoped RoleBindings,
   ClusterRole, ConfigMap, Secret, volume, Deployment and Service. Fixed documents
   SHALL match `deploy/`; no ClusterRoleBinding is permitted.
5. The access code and token SHALL use independent browser cryptographic randomness.
   Free-form settings SHALL be quoted safely; namespace and image names SHALL be
   validated before interpolation.
6. The page SHALL explain explicit context selection, image and storage prerequisites,
   dashboard access, credential privacy and enabling live fixes after dry run.
7. AI choices SHALL include OpenAI, OpenRouter, Claude, Gemini and Grok with the
   correct endpoint, default model and provider key. Recognisable provider keys
   SHALL be rejected for another provider's endpoint before any request is sent.
   Claude SHALL accept an optional workspace ID for unscoped keys.
8. After file generation, a four-step guide SHALL provide context selection,
   installation and readiness checks, dashboard access and app verification.
   Context names and local ports SHALL be validated before copyable commands are
   shown. The guide SHALL explain common image, storage and permission failures.
9. The guide SHALL explain that installation creates the business's own instance,
   and that its case files identify the affected namespace, Deployment and pod.

### R4 Make onboarding usable

1. Connect SHALL have labels, logical headings, keyboard focus, field errors and
   touch targets at least 44 px high.
2. It SHALL work at 375, 768 and 1440 px without horizontal page scrolling, with
   reduced motion on or off.
3. It SHALL load separately from dashboard incident state and be reachable from
   landing-page and dashboard navigation.
4. Connect SHALL precede the final "Let Argus take the first call" section, which
   SHALL sit directly above the footer. Landing links SHALL scroll to Connect;
   the legacy route SHALL redirect.
