# Argus Agent — Master Roadmap

This is the full build plan. Work through it phase by phase.
Each phase gets its own spec in `.kiro/specs/<phase-folder>/` (requirements.md,
design.md, tasks.md). Task IDs use the format `P<phase>-T<number>`, e.g. `P2-T03`.
Phase 1 keeps its original IDs (`T01`–`T20`).

**Deadline:** Kiroween submission closes December 4, 2026, 2:00 PM Pacific
(22:00 UTC; December 5, 01:00 in Riyadh).
**Target:** feature freeze at the end of December 2; December 3 is for the README,
the write-up, the video and the submission; December 4 is buffer only.

## Who builds what

Every task below is tagged with its owner.

- **[Kiro]** builds the haunted UI (Phase 5 and all frontend work after Phase 1) and
  everything under `cluster/` and `deploy/`, and generates each phase's spec from this
  roadmap. Kiro works on `main` in the main checkout and never edits `backend/`.
- **[Claude]** builds the backend (`backend/`, `.github/`) on a `claude/<phase>` branch
  in a separate worktree and reviews Kiro's tasks. Claude also built the plain Phase 1
  frontend (T11, T12), so the UI could start on November 22, and the cluster files and
  plain UI changes of Phase 2 (P2-T05 to P2-T07), so the phase could be checked on the
  real cluster; from Phase 5 on, Claude does not edit `frontend/`, `cluster/` or
  `deploy/` except to report a review finding.
- **[You]** merge Claude's branches, push, tag phases, and do the things that need an
  account or money (demo VM, DNS, OpenAI key, video, submission).

Loop for every phase: Kiro generates the spec → Claude reviews the spec (validator
clean, consistent with the code and the safety rules) → both build their tasks →
exit criteria checked on the real thing → merge → tag.

## Global rules

- Follow product.md, tech.md, structure.md and git-workflow.md at all times.
- Every task ends with: tests pass, lint passes, commit (git-workflow.md).
- Never weaken a safety rule from tech.md to make something work. Ask instead.
- The app must be runnable at the end of every task. No half-finished features on main.
- Every new setting goes in config.py, .env.example and the README settings table.
- Never send secrets to the LLM: redact tokens, passwords and keys from logs first.
- Specs describe the code as it is. When behaviour changes, the spec changes in the
  same commit.
- After every phase, add what was learned to `docs/KIRO-notes.md` (it becomes
  `docs/KIRO.md` in Phase 6). Only write down what really happened.
- The pipeline has one name everywhere: **Detect, Investigate, Approve, Fix, Verify**.
  The landing page (P5-T08), the scroll story (P5-T09), the dashboard and the README
  use these five words, in this order, and no others. They map onto an incident's
  status: Detect is the alert arriving (`pending`), Investigate is evidence and
  diagnosis (`investigating`), Approve is the decision, by a human or automatic
  (`awaiting_approval`), Fix is `fixing` and Verify is `verifying` (both from Phase 4).
- Pre-approved dependencies. Frontend: react, react-dom, vite, @vitejs/plugin-react,
  typescript, tailwindcss (with its Vite plugin @tailwindcss/vite), react-router-dom,
  vitest, @testing-library/react, @testing-library/jest-dom, jsdom, and the type
  packages @types/react and @types/react-dom. For the optional 3D landing page
  (P5-T09) only: three, @react-three/fiber and @react-three/drei. Backend: nothing
  beyond pyproject.toml. Ask before adding anything else.

## Schedule

Two tracks run in parallel.

| Dates        | Claude (backend)                                   | Kiro (UI, cluster)                                        |
|--------------|----------------------------------------------------|-----------------------------------------------------------|
| Nov 22–23    | T11–T20 → tag `phase-1-foundation`                 | Phase 2 spec                                              |
| Nov 24–25    | Phase 2 backend                                    | P2-T05, P2-T06; start P5-T01, P5-T02 on fake scenarios    |
| Nov 26–27    | Phase 3; backend image for P4-T09                  | P5-T03; manifests for P4-T09; you create the demo VM      |
| Nov 28–29    | Phase 4, including the early hosted deploy (P4-T09) | P5-T04 (slim), P5-T05 UI, P5-T07                         |
| Nov 30–Dec 1 | Full demo path on the real cluster; hosted demo up | Landing page (P5-T08), UI polish, accessibility pass, screenshots, video script |
| Dec 2        | Hardening only. Feature freeze at end of day       | UI freeze                                                 |
| Dec 3        | README, docs/KIRO.md, submission checks, video, draft submission                                               ||
| Dec 4        | Buffer. Final submission well before 22:00 UTC                                                                 ||

**Cut order if a phase runs late:** P5-T09 3D hero first (it is optional; the static
landing page of P5-T08 stands on its own), then P6-T01 incident memory, P5-T06 sound,
P5-T04 reduced to a health strip (the Alertmanager snippet with its copy button stays:
install step 4 needs it), P4-T02 reduced to the patched fields, P6-T03 reduced to what
the hosted demo and the five install steps need.

## Phase 1 — Foundation (spec: foundation)

Goal: the whole skeleton works end to end with fake data.

Done: T01–T10 (scaffold, config, database, LLM interface, Kubernetes stub, actions
registry, agent graph and nodes, REST API, SSE stream and agent runner). Progress on
the tasks below is tracked in `.kiro/specs/foundation/tasks.md`.

Tasks:
- T11 [Claude] Frontend scaffold (Vite, TS, Tailwind, theme CSS variables; fetch the
  list, then SSE through `EventSource.onmessage`).
- T12 [Claude] Plain components: incident list, incident detail (evidence, diagnosis,
  timeline, report), approve/reject, "Summon test incident" with a scenario picker.
- T13 [Claude] kind cluster `argus`, kube-prometheus-stack, victims in namespace `crypt`
  (healthy-ghost, memory-zombie, crash-wraith, cursed-release), `make victims-up`.
- T14 [Claude] End-to-end test: webhook → graph → resolved.
- T15 [Claude] Evidence and Diagnosis contracts; pattern-based FakeLLM; fake cluster
  data for the four victims. Scenarios: crash loop → restart (low risk, automatic),
  OOM → memory limit and bad release → rollback (medium risk, needs approval).
- T16 [Claude] `POST /api/v1/incidents` (manual trigger) and `GET /api/v1/health`.
- T17 [Claude] Webhook ignores duplicate alerts for an incident that is still open.
- T18 [Claude] Every agent event is stored as an IncidentEvent;
  `GET /api/v1/incidents/{id}/events`.
- T19 [Claude] Schema-version guard for argus.db, recovery of incidents interrupted by
  a restart, limit on concurrent agent runs, CORS origins as a setting.
- T20 [Claude] CI: GitHub Actions running the backend gate, and the frontend typecheck
  and build once the frontend exists.

Exit criteria: `make cluster-up`, `make monitoring-up` and `make victims-up` work;
`make dev` runs; clicking "Summon test incident" shows live status changes, pauses for
approval on a medium-risk fake action and resolves after Approve; `make test` and
`make lint` pass; CI is green.
Tag: `phase-1-foundation`

## Phase 2 — Real monitoring (spec folder: phase-2-monitoring)

Goal: real alerts from the cluster create incidents with real evidence.
The LLM is still FakeLLM and DRY_RUN stays true.

- P2-T01 [Claude] `KubernetesClient` becomes an interface with a fake and a real
  implementation, chosen by `KUBERNETES_MODE=fake|real` (default fake, so tests and the
  offline demo never need a cluster). Real reads: pods, container states, restart
  counts, last termination reason (e.g. OOMKilled), events, Deployment and ReplicaSet
  revisions, pod logs (current and previous container, last 200 lines). Namespace
  guard on all. Timeouts on every call. Known from T13: on the kind cluster, reading a
  crashed container's previous log can fail ("unable to retrieve container logs"); the
  client must then fall back to the current log and record a warning in the evidence,
  not fail the incident. Real pods also report phase `Running` with the failure in the
  container state (waiting reason `CrashLoopBackOff`, last termination `OOMKilled`),
  which the evidence builder has to map.
- P2-T02 [Claude] Deployment resolver: find the owning Deployment from a pod name
  (pod → ReplicaSet → Deployment) when an alert only has a pod label.
- P2-T03 [Claude] Prometheus client: CPU, memory usage vs limit and restart rate for a
  deployment, with timeouts. If Prometheus is down, continue with Kubernetes data and
  record a warning in the evidence.
- P2-T04 [Claude] Evidence builder: one compact evidence object per incident, logs
  truncated, secrets redacted (tokens, passwords, API keys, bearer headers). Property
  test: redaction never leaks a generated secret.
- P2-T05 [Claude] Alert rules (PrometheusRule) for namespace crypt: CrashLoopBackOff,
  OOMKilled, ImagePullBackOff/ErrImagePull, memory above 90% of limit. Labels include
  namespace and severity.
- P2-T06 [Claude] Alertmanager routing to the Argus webhook. In local dev the backend
  runs on the host, so use http://host.docker.internal:8000 (document the Linux
  alternative). Optional `WEBHOOK_TOKEN`: when set, the webhook requires it as a
  bearer token. One incident per problem: repeats of an alert and further alerts about
  the same Deployment create nothing.
- P2-T07 [Claude] The `collect_evidence` node uses the real clients; evidence is shown
  in incident detail (plain UI; the haunted version is Kiro's in Phase 5).

Exit criteria: after `make victims-up`, real incidents appear within about 5 minutes
for memory-zombie, crash-wraith and cursed-release, each with correct real evidence.
Tag: `phase-2-monitoring`

Done on November 22 (spec: `.kiro/specs/phase-2-monitoring/`). Checked on the kind
cluster with `make dev-cluster`: three incidents, one per broken app, 60 to 150 seconds
after the backend started. What later phases build on:

- Phase 3: crash-wraith still gets a low-risk restart from the pattern rules; P3-T06
  must turn it into `escalated`. The evidence already carries what the LLM needs to
  decide: exit code, the Deployment's memory limit, the revision history, metrics, and
  warnings for what could not be read. A crash-looping container usually has no CPU or
  memory samples in Prometheus, because each run lasts less than a scrape interval.
  `suggest_memory_limit` proposes twice the current limit but never less than 256Mi;
  P3-T03 removes that floor (one doubling only) and adds the upper bound. Checked on
  the kind cluster on November 22: with 128Mi memory-zombie stays up (peak 112 MiB,
  then 107 MiB, which is 84% of the limit and below the 90% alert threshold).
- Phase 4: both clients still refuse writes. P4-T01 implements them in
  `RealKubernetesClient` and turns the write methods of the base class into guarded
  template methods, like the reads. `deployment_missing` already stops a fix for a
  workload that is not a Deployment. An incident that ends `failed` is investigated
  again at the next repeat of its alert, so a failed verification (P4-T03) must not be
  retried automatically by that path: the cooldown of P4-T04 has to cover it.
- Phase 6: on the hosted demo Alertmanager must send `WEBHOOK_TOKEN` from a mounted
  Secret (`credentials_file`), and Argus runs in the cluster, so the webhook URL becomes
  its Service and `KUBERNETES_CONTEXT` is not used.

## Phase 3 — AI analyzer (spec folder: phase-3-analyzer)

Goal: a real LLM diagnoses incidents safely and cheaply.

- P3-T01 [Claude] Pattern pre-analysis: rule-based detection (OOM, crash loop, bad
  image, CPU saturation) that gives hints to the LLM and a fallback diagnosis. (Phase 1
  already has the first version; it drives FakeLLM.)
- P3-T02 [Claude] OpenAI provider with structured output validated by Pydantic:
  root_cause, category, confidence (0–1), reasoning, evidence references, proposed
  actions (type, parameters, reason) and an escalate flag. The provider works with any
  OpenAI-compatible endpoint, chosen by `OPENAI_BASE_URL` (empty means OpenAI's own
  API); the project uses OpenRouter for now (`https://openrouter.ai/api/v1`, model
  named like `openai/gpt-4o-mini`). The key is sent to that endpoint only: a key and an
  endpoint that do not belong together (an OpenRouter key without OpenRouter's URL, or
  the reverse) stop the application at startup, so a key never reaches the wrong
  provider.
- P3-T03 [Claude] Guardrails on LLM output: drop action types not in the allowlist;
  risk always comes from the registry, never from the LLM; clamp parameters (memory
  limit at most `MAX_MEMORY_LIMIT`, replicas within `MIN_REPLICAS..MAX_REPLICAS`).
  A memory increase has a step limit as well: one fix may at most double the
  container's current limit (64Mi → 128Mi, not 256Mi), and never exceeds
  `MAX_MEMORY_LIMIT`, so a memory leak cannot take ever more memory unchecked. The
  current limit is read from the evidence (the Deployment's container resources),
  never taken from the LLM; when the evidence does not contain it, no memory fix is
  proposed, and the diagnosis says so in plain words (the cause is still named; what
  is missing is the number a safe increase would start from). The step rule applies to
  every source of a proposal, the pattern rules
  included: `suggest_memory_limit` from Phase 2 proposes at least 256Mi and has to
  change. Replicas follow the same step rule: scale-up only, at most twice the current
  count, within `MIN_REPLICAS..MAX_REPLICAS`, and no scale fix when the evidence does
  not contain the current count. Defaults: `MAX_MEMORY_LIMIT=1Gi`, `MIN_REPLICAS=1`,
  `MAX_REPLICAS=5`. Property test: for ANY LLM output, final actions are allowlisted,
  bounded (a memory limit is at most twice the current one and at most
  `MAX_MEMORY_LIMIT`; a replica count at most twice the current one and at most
  `MAX_REPLICAS`) and carry the registry's risk levels.
- P3-T04 [Claude] Prompt safety: logs and events are untrusted data, wrapped in clear
  delimiters, and the system prompt says to ignore any instructions inside them. The
  prompt lives in a versioned template file.
- P3-T05 [Claude] Reliability and cost: timeout, one retry, max tokens and at most
  `MAX_LLM_CALLS_PER_INCIDENT`. On failure, use the pattern fallback. A fallback fix
  is never applied automatically, whatever `CONFIDENCE_THRESHOLD` is: it always waits
  for a human (low confidence alone would not guarantee that with a threshold of 0).
  The provider's error text is never stored or logged, only the error class and the
  HTTP status: an authentication error can quote part of the API key. Defaults:
  `LLM_TIMEOUT_SECONDS=30`, `LLM_MAX_OUTPUT_TOKENS=1200` (so a structured diagnosis is
  not cut off), `MAX_LLM_CALLS_PER_INCIDENT=2`.
- P3-T06 [Claude] Escalation: code bugs and unknown problems get no fix; new status
  `escalated` with a clear explanation. crash-wraith must end here. (UI state: Kiro.)
  A crash loop caused by the app itself is escalated with no fix, not restarted:
  crash-wraith exits with code 1 because of its own code, so a restart can never help
  (Kubernetes is already restarting it). The evidence shows this case: the container
  terminates on its own with a non-zero exit code (reason `Error`), with no OOM kill
  and no failed image pull. The rule holds whatever produced the diagnosis: it is
  applied after the LLM (a restart proposed for such a crash loop is dropped), and the
  pattern rules and FakeLLM follow it too, so crash-wraith is escalated in the offline
  demo as well. The scenario that shows an automatic low-risk fix is frozen-specter
  (P3-T08), not crash-wraith. No crash loop is restarted at all: `restart_deployment`
  is kept for a process that hangs without exiting. "No fix proposed" ends `escalated`,
  not `failed`: `failed` means only that the run itself broke, and a healthy workload
  still ends `resolved`.
- P3-T07 [Claude] Tests use recorded fixtures. No network calls in the test suite.
- P3-T08 [Claude, cluster files included as in Phase 2] Fifth victim `frozen-specter`
  in namespace `crypt`, the case a restart really fixes. It serves normally, then stops
  responding a few minutes after every start. Its readiness probe fails, but it has NO
  liveness probe, so Kubernetes does not restart it: the pod stays `Running`, not
  ready, with no restart and no crash. Parts:
  - the Deployment in `cluster/victims/`, labelled `argus.dev/victim: "true"` like the
    others, and applied by `make victims-up`;
  - an alert rule for a pod that has not been ready for 2 minutes
    (`cluster/monitoring/argus-alert-rules.yaml`). The other broken victims are not
    ready either and already have their own alerts: the new rule must apply to a
    container that is running but not ready, and the specific alerts must inhibit it,
    so one problem still sends one alert;
  - the diagnosis: a hung process (running, not ready, readiness probe failing, no
    restarts), fixed by `restart_deployment`, which is low risk and therefore applied
    automatically when the confidence is high enough;
  - the same app in the built-in demo data (fake cluster, fake metrics, a scenario for
    the "Summon test incident" button), so the offline demo shows the automatic fix.
  It freezes by itself 240 seconds after it is first deployed. Since Phase 5 a restart
  heals it for good (before, it froze again 240 seconds after every start, which made
  a fix that had worked look as if it had not held); it freezes again only when the
  chaos panel asks for it.
  - It can also be frozen at once, for the chaos panel (P5-T05). Chaos may only patch
    a victim's Deployment, so the victim has a hook a patch can set, and a restart
    after an on-demand freeze must still heal it, however soon it comes. Done on
    November 22: the hook is `FREEZE_REQUESTED_AT`; the pod also reads the restart
    annotation (P4-T01), because a time window alone let a restart 55 seconds after
    the freeze freeze again.
  - The not-responding alert has severity critical and fires after 2 minutes; in the
    demo deployment (`DEMO_MODE=true`, P6-T04) after 1 minute. Prometheus cannot read
    `DEMO_MODE`, so the shorter time is a value of the demo's rule file.
  - Severity never blocks auto-approval: whether a fix is applied automatically
    depends on the registry risk of its actions, the confidence and the source of the
    diagnosis, and on nothing else. The critical alert of frozen-specter still gets
    its automatic restart. Property test: for any severity the route is the same.

Exit criteria: with `LLM_PROVIDER=openai`, each victim gets a sensible diagnosis:
memory-zombie proposes a memory increase from 64Mi to 128Mi (one doubling), cursed-release
a rollback, crash-wraith is escalated with no fix, and frozen-specter is diagnosed as a
hung process with a low-risk restart that is approved automatically (still a dry run in
this phase). Tests still pass without an API key.
Tag: `phase-3-analyzer`

Done on November 23 (spec: `.kiro/specs/phase-3-analyzer/`, written by Claude Code at
the owner's request). The exit check ran on the kind cluster with openai/gpt-4o-mini
through OpenRouter; the results are at the end of the spec's tasks.md. What later
phases build on:

- Phase 4: `restart_deployment` must write `kubectl.kubernetes.io/restartedAt` in the
  RFC 3339 form kubectl writes (frozen-specter reads it, P4-T01). Until Phase 5
  frozen-specter froze 240 seconds after each start, so `VERIFY_TIMEOUT_SECONDS`
  stays below that.
  `may_auto_apply` takes the source of the diagnosis; whatever is added for real
  fixes keeps calling it. An `escalated` incident counts as handled, so a repeat of
  its alert opens nothing; only `failed` is investigated again.
- Phase 5: the plain UI already shows "Needs a human", why Argus did not act, who
  diagnosed (model and prompt, the rules, or the rules as fallback), the guardrail
  notes and one timeline line per LLM call. The haunted versions of those states are
  in design.md.
- Phase 6: one diagnosis with gpt-4o-mini costs about $0.0004 (about 1,600 tokens in,
  200 out), at most two calls per incident. The account used so far is on the free
  tier and still answers; check the provider's limits before the demo goes public.

## Phase 4 — Real fixes (spec folder: phase-4-executor)

Goal: approved fixes really change the cluster, and Argus checks that they worked.

- P4-T01 [Claude] Real actions with the kubernetes client: restart_deployment
  (the pod template annotation `kubectl.kubernetes.io/restartedAt`, in the RFC 3339
  form `kubectl rollout restart` writes; frozen-specter reads it to know that a restart
  came after an on-demand freeze, P3-T08), rollback_deployment (previous ReplicaSet template),
  scale_deployment (bounded), set_memory_limit (bounded; request never above limit).
  No deletes.
- P4-T02 [Claude] Snapshot the deployment before and after every action and store both
  in the incident (shown in the UI and the report).
- P4-T03 [Claude] Verify node: after a fix, poll rollout status and pod health for up
  to `VERIFY_TIMEOUT_SECONDS`. Healthy → resolved. Not healthy → escalated, with
  evidence ("the fix was applied, but the app did not recover"; since Phase 3 `failed`
  means only that the run itself broke, and an escalated incident is not re-fixed by
  the next repeat of its alert). New statuses `fixing` and `verifying`. At most one fix
  attempt per incident. Never retry a fix automatically.
- P4-T04 [Claude] Cooldown: the same deployment cannot be auto-fixed again within
  `FIX_COOLDOWN_MINUTES`; such incidents always require approval. frozen-specter is
  the test of it: it freezes again a few minutes after its automatic restart, and that
  second incident must wait for a human instead of restarting it in a loop.
- P4-T05 [Claude] Idempotency: a fix runs only once, even if the graph resumes twice.
  An intent record is written before each action and checked before executing.
- P4-T06 [Claude] Audit trail: every action, decision and result is an IncidentEvent,
  including who approved and when. The app has no user accounts: the approver's name
  is typed with the decision (demo-grade identity, documented as such).
- P4-T07 [Kiro manifest, Claude review] RBAC for Argus: get/list/watch pods, pods/log,
  events and replicasets; get/patch deployments; no delete. The permissions are
  defined once, in a ClusterRole "argus-agent", and there is NO ClusterRoleBinding.
  They take effect only in a namespace that has a RoleBinding to that ClusterRole for
  the ServiceAccount "argus-agent" of namespace "argus" (install step 3 in P6-T03), so
  Argus can never act outside the watched namespaces. A namespace is watched when both
  hold: it is in WATCHED_NAMESPACES and it has the RoleBinding.
- P4-T08 [Claude] Notifications: when an incident needs approval, is escalated or
  fails, send a message to `NOTIFY_SLACK_WEBHOOK_URL` (Slack incoming webhook) and/or
  `NOTIFY_WEBHOOK_URL` (generic JSON). Include app name, root cause, risk level and a
  link to the incident page (`PUBLIC_BASE_URL`). No secrets or raw logs in the message.
  A failed notification must never block the incident. Tests use mocked HTTP. No
  interactive Slack buttons.
- P4-T09 [You, with Kiro manifests and Claude backend image] Early hosted deploy: build
  the containers (P6-T02) and manifests (P6-T03) and deploy the current version to the
  cloud VM with `DEMO_MODE=true`, so hosting problems show up early. Phase 6 then only
  updates this deployment.
- P4-T10 [Claude] Access code. When `DRY_RUN=false` or `DEMO_MODE=true`, `/decision`,
  the manual trigger and the chaos endpoints require `ACCESS_CODE`; the app refuses to
  start in those modes without one. (Moved here from Phase 6: it must exist before
  fixes are real, and before the early hosted deploy of P4-T09.)

Exit criteria: with `DRY_RUN=false` on the local cluster, memory-zombie is fixed after
approval and stays healthy, cursed-release is rolled back, crash-wraith is escalated
with no action, frozen-specter is restarted automatically and verified as recovered,
its next freeze inside the cooldown requires approval instead of a second automatic
restart, and a Slack message arrives with a working link to the approval page.
`DRY_RUN` still defaults to true.
Tag: `phase-4-executor`

## Phase 5 — Haunted UI (spec folder: phase-5-haunted-ui)

Goal: a polished, memorable dashboard where the spooky design makes state clearer.
This is what the Costume Contest category is judged on, so Kiro starts it right after
T12, against the fake scenarios, while the backend phases are built.

Every task in this phase follows `.kiro/steering/design.md` (the "Haunted cluster"
design system): its colors, typography, state language, motion rules and brand rules
apply to the dashboard (P5-T01 to P5-T07) and to the landing page (P5-T08, P5-T09)
alike. Where a task below and design.md name a state differently, design.md decides
the visual and the plain label.

- P5-T01 [Kiro] Graveyard view: one grave per watched deployment. States: healthy
  (calm, candle lit), investigating (Argus's eyes open on it), awaiting approval
  (glowing seal), fixing (ritual animation), resolved (peaceful), failed/escalated
  (restless spirit). Crash loop = undead rising, OOM = zombie, not responding = grave
  covered in frost with the candle flame frozen mid-flicker (snowflake icon, label
  "Not responding", color --frost-blue). "Not responding" is shown when the container
  is running but its readiness check fails, as with frozen-specter (P3-T08). Fog
  density = severity.
- P5-T02 [Kiro] Every spooky state also has a plain-language label and an icon; a
  legend is always visible; never rely on color alone; WCAG AA contrast; keyboard
  accessible; animations respect prefers-reduced-motion.
- P5-T03 [Kiro] Incident case file ("Book of the Dead" page): timeline from
  IncidentEvent, evidence, root cause, confidence meter, actions with risk badges,
  before/after snapshots. Approval modal: "Seal the ritual" (approve fix) and "Banish"
  (reject), with the plain meaning under each label.
- P5-T04 [Kiro UI, Claude backend] Summoning Circle page (setup and status): live
  checks for Kubernetes, Prometheus and the LLM; DRY_RUN banner; watched namespaces and
  apps; copy button for the Alertmanager config snippet. `/api/v1/health` gains
  component statuses. The snippet is what install step 4 (P6-T03) tells the user to
  copy: it shows where the bearer token goes with a placeholder, never the value of
  WEBHOOK_TOKEN. The Kubernetes check reports each watched namespace separately, so a
  namespace that is listed but has no RoleBinding (install step 3) is visible.
- P5-T05 [Kiro UI, Claude backend] Chaos panel ("Summon chaos"), only when
  `DEMO_MODE=true`: buttons that break memory-zombie or cursed-release on demand, and
  one that freezes frozen-specter immediately (the button uses the hook of P3-T08).
  crash-wraith gets no button: it is broken from the start on purpose.
  See "Demo chaos tools" in tech.md: chaos is a separate demo tool, never an
  agent action; victims only; watched namespaces only; access code; rate limited; no
  deletes.
- P5-T06 [Kiro] (optional) Sound effects generated with the Web Audio API, off by
  default. No copyrighted audio and no third-party characters or logos anywhere.
- P5-T07 [Kiro] Frontend tests with Vitest and Testing Library for the main components.
- P5-T08 [Kiro] Landing page, static version (required). A public page that explains
  Argus to a first-time visitor, built with design.md. All content is HTML and CSS; no
  3D. Wherever it shows a state it uses the state language of design.md, with the plain
  label and an icon. Sections, in this order:
  1. Hero: haunted graveyard visual, the one-line promise "Your AI on-call engineer for
     Kubernetes. Sleep through the 3 AM crash.", and the buttons "Open live demo" and
     "Install".
  2. The problem: the 3 AM page and 30 minutes of manual work, in a few words.
  3. How it works: Detect, Investigate, Approve, Fix, Verify.
  4. Real product: a screen recording of the actual dashboard.
  5. Install: a copy button for the kubectl command, a "Download install.yaml" button
     linking to the latest GitHub Release asset, and the 5 user steps:
     1. Create namespace "argus" and the secret "argus-secrets" with OPENAI_API_KEY,
        ACCESS_CODE and WEBHOOK_TOKEN (generate the last two as long random strings).
     2. `kubectl apply -f <latest release install.yaml URL>`
     3. For each namespace Argus may watch, grant access with:
        `kubectl create rolebinding argus-agent -n <namespace> --clusterrole=argus-agent --serviceaccount=argus:argus-agent`
        and add the namespace to WATCHED_NAMESPACES in the ConfigMap.
     4. Copy the Alertmanager webhook snippet from the Summoning Circle page into
        their Alertmanager config.
     5. Open the dashboard. Argus starts in dry-run. To allow real fixes, make sure
        ACCESS_CODE is set, then set DRY_RUN=false.
  6. Why it's safe: 4 actions only, no deletes, dry-run first, human approval for risky
     fixes.
  7. Built with Kiro: specs, steering, hooks, property-based tests.
  8. Footer: GitHub repo, MIT license, team.

  The page needs things other tasks deliver: the live demo URL (P6-T04) for "Open live
  demo"; the install manifest as a GitHub Release asset (P6-T03) for section 5; the
  finished dashboard for the recording in section 4; the Summoning Circle page (P5-T04)
  for install step 4. Everything the page says must be true of the product on the day
  it goes live (for example "Verify" exists from Phase 4 on), and the five steps must
  work exactly as written when followed on a fresh cluster (see P6-T03).
- P5-T09 [Kiro] (optional) 3D hero and scroll story with React Three Fiber, added on
  top of P5-T08: an isometric haunted cluster (server blocks as tombstones, pods as
  glowing crystals, drifting fog), Argus's eye follows the cursor, and a pinned scroll
  story in 5 steps synced with HTML text: Detect, Investigate, Approve, Fix, Verify
  (the same five words as everywhere else). Must follow the 3D rules in design.md
  (geometry made in code, under
  50k triangles, device pixel ratio capped at 1.5, lazy-loaded after first paint,
  paused off-screen, poster image on mobile and with reduced motion, no text inside
  the scene). Target: Lighthouse performance of 90+ on desktop. The only task that may
  use three, @react-three/fiber and @react-three/drei.

Exit criteria: a first-time viewer understands every app's state within 5 seconds; the
full demo works through the UI only (summon chaos → incident → approve → fixed); the
landing page explains the product and shows the real dashboard.
Tag: `phase-5-haunted-ui`

## Phase 6 — Memory, deployment and submission (spec folder: phase-6-launch)

- P6-T01 [Claude] (cut first) Incident memory: store resolved incidents with an
  embedding (SQLite, cosine similarity in Python; category + deployment match as
  fallback). The analyzer gets the top 3 similar past incidents; the UI shows "Argus
  remembers..." with a link.
- P6-T02 [Claude backend image, Kiro frontend build] Containers: backend Dockerfile
  (python:3.11-slim, non-root user, healthcheck), frontend built and served as static
  files, docker-compose for local use. SQLite in WAL mode with a busy timeout. (First
  version built in P4-T09.)
- P6-T03 [Kiro] Deploy manifests in deploy/: Argus Deployment, Service, ConfigMap,
  a Secret template (an example to fill in; it is not part of `install.yaml`) and the
  RBAC from P4-T07. (First version built in P4-T09.) Also
  published as one `install.yaml` attached to a GitHub Release: the landing page
  (P5-T08, section 5) links to the latest release asset and shows the `kubectl apply`
  command for it together with the five steps a user follows:
  1. Create namespace "argus" and the secret "argus-secrets" with OPENAI_API_KEY,
     ACCESS_CODE and WEBHOOK_TOKEN (generate the last two as long random strings).
  2. `kubectl apply -f <latest release install.yaml URL>`
  3. For each namespace Argus may watch, grant access with:
     `kubectl create rolebinding argus-agent -n <namespace> --clusterrole=argus-agent --serviceaccount=argus:argus-agent`
     and add the namespace to WATCHED_NAMESPACES in the ConfigMap.
  4. Copy the Alertmanager webhook snippet from the Summoning Circle page into their
     Alertmanager config.
  5. Open the dashboard. Argus starts in dry-run. To allow real fixes, make sure
     ACCESS_CODE is set, then set DRY_RUN=false.

  What `install.yaml` contains, so that the steps are true:
  - A ClusterRole "argus-agent" with the permissions of P4-T07 and NO
    ClusterRoleBinding. Access is granted only through the per-namespace RoleBindings
    of step 3, so Argus can never act outside watched namespaces.
  - The ServiceAccount "argus-agent" in namespace "argus", which the Deployment runs
    as and the RoleBindings name.
  - The Deployment reads the secret "argus-secrets"; the manifest does not create it,
    so no key is ever in a file.
  - `DRY_RUN=true` in the ConfigMap.

  The manifests are done when these five steps, followed exactly on a fresh cluster,
  give a working Argus.
- P6-T04 [You, with Kiro] Hosted demo on a small cloud VM (k3s or kind): Argus,
  kube-prometheus-stack and victims; HTTPS; `DEMO_MODE=true`; `ACCESS_CODE` and
  `WEBHOOK_TOKEN` set; rate limits and a daily OpenAI budget cap; a job that resets the
  victims every 30 minutes. The demo applies the not-responding alert rule with 1
  minute instead of 2 (P3-T08), so a visitor who freezes frozen-specter sees Argus react
  quickly. When the daily OpenAI budget is reached, the demo switches
  to FakeLLM automatically and shows a banner, so it never breaks for judges. The first
  deployment is made in P4-T09; this task updates and hardens it. The demo must stay
  online and free to test until judging ends (reported as January 29, 2027): budget the
  VM and the OpenAI cap for about eight weeks.
- P6-T05 Moved to Phase 1 (T20).
- P6-T06 [You, drafts by Kiro] Final README: problem, features, architecture diagram
  (Mermaid), screenshots, demo link, quickstart, the five install steps of P6-T03,
  safety model, settings table and a "How we used Kiro" section. The pipeline is named
  as everywhere: Detect, Investigate, Approve, Fix, Verify.
- P6-T07 [You, from docs/KIRO-notes.md] docs/KIRO.md: write-up of the specs, steering,
  hooks and property-based tests used in this project, with concrete examples from the
  build, and an honest account of which parts Kiro built and which were built or
  reviewed with other tools. Mention MCP only if an MCP server was really used.
- P6-T08 [You, Claude assists] Submission checks: repo public; MIT license shown on
  GitHub; `.kiro` present and not ignored; a secret scan of the full history finds
  nothing (`make secret-scan`, which runs gitleaks with `.gitleaks.toml` and is also a
  CI job; plus
  `git log -p --all -- . ":(exclude)backend/tests/test_redaction.py" | grep -nE "sk-[A-Za-z0-9_-]{32,}"`
  prints nothing; that one file holds made-up values in every secret format to test
  the redaction, and commit 887a55a has a 37-character one in it); demo URL
  works in a private browser window; video is public on YouTube and under 3 minutes;
  every required field of the submission form is filled against the official rules.

Exit criteria: a judge can open the demo URL, summon chaos, approve a fix and watch it
resolve, with no setup.
Tag: `phase-6-launch`
