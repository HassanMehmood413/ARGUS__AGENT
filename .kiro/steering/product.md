---
inclusion: always
---

# Product: Argus Agent

Argus Agent is an AI on-call agent for Kubernetes. When an app in the cluster breaks
(crash loops, out-of-memory kills, bad deployments, CPU overload), it collects evidence,
uses an LLM to find the root cause, proposes a fix with a risk level, asks a human to
approve risky fixes, applies the fix through the Kubernetes API, and writes an incident report.

Audience: small DevOps and platform teams who get paged at night for problems that have
well-known fixes.

The UI is a "haunted graveyard" dashboard (Kiroween 2026, Costume Contest category):
each app is a grave, broken pods appear as undead or zombies, incident severity is shown
as fog, and approving a risky fix is "sealing the ritual". The spooky design must always
make the system state EASIER to understand, never harder.

Argus is the hundred-eyed watcher from Greek myth who never fully sleeps. In the UI,
Argus's eyes open on whichever pod it is currently investigating.

Non-goals: fixing bugs in application code, multi-service cascading failures,
replacing Grafana.
