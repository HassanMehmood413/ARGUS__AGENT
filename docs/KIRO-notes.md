# Kiro notes — running log

Raw material for `docs/KIRO.md` (roadmap task P6-T07). Add to it at the end of every
phase. Only write down what really happened; examples must be things that can be
pointed at in the repository.

## How the work is split

- **Kiro** generates the specs, builds the haunted UI (Phase 5) and writes the cluster
  and deployment manifests. Kiro built foundation tasks T01–T10.
- **Claude Code** builds the backend on `claude/<phase>` branches and reviews Kiro's
  specs and tasks. It also built the plain Phase 1 frontend (T11, T12), the Phase 1
  follow-up tasks (T13–T20) and, in Phase 2, the alert rules, the Alertmanager routing
  and the plain UI changes, so that the phase could be checked on the real cluster.
- The split is recorded per task in `.kiro/steering/roadmap.md`, and the git history
  shows it: Claude's commits carry a `Co-Authored-By: Claude` line.

## Phase 1 — Foundation

### Specs

- The whole phase was specified before any code: `.kiro/specs/foundation/`
  (requirements.md, design.md, tasks.md). Tasks T01–T10 were built from tasks.md.
- Kiro's spec validator shaped the documents. It rejected the first requirements.md
  and design.md for missing sections; both were restructured into its layout
  (Introduction / Glossary / Requirements, and Overview / Architecture / Components and
  Interfaces / Data Models / Correctness Properties / Error Handling / Testing
  Strategy).
- The "Correctness Properties" section of design.md lists five properties, each linked
  to requirement numbers and to the Hypothesis test that checks it.

### Steering

- `product.md`, `tech.md`, `structure.md` from the first commit; `git-workflow.md` and
  `roadmap.md` added when the work was split into two tracks.
- The "Safety rules (never break these)" block in tech.md is the source of the
  namespace guard, the action allowlist, dry-run by default and mandatory approval for
  medium and high risk.
- tech.md gained a "Definition of done" section after tasks were marked finished while
  lint was failing.

### Hooks

- `.kiro/hooks/ruff-on-save.json`: lints the backend on every Python save.
- `.kiro/hooks/quality-gate-after-task.json`: runs `make backend-check` (ruff, mypy
  strict, full test suite) after each spec task.
- Why they were added: two tasks in a row finished with `make lint` failing.
- To record after first use inside Kiro: did they fire, and what did they catch?

### Property-based tests (Hypothesis)

- Risky fixes always wait for a human, for any list of proposed actions and any
  confidence (`test_any_medium_or_high_risk_forces_human_approval`).
- A proposal cannot lower an action's risk to skip approval
  (`test_risky_or_unknown_proposals_are_never_auto_applied`).
- Configuration cannot switch the approval rule off
  (`test_loaded_settings_never_auto_approve_medium_or_high`).
- A dry run never calls a Kubernetes write (`test_dry_run_never_calls_the_write_client`).
- Unwatched namespaces are refused for every read and write
  (`test_any_unwatched_namespace_refused_reads`, `..._writes`).

### What review found in generated code (lessons)

- Tasks T06–T10 had 202 passing tests while the human-approval path did not work: the
  graph was "resumed" by passing new input, which restarted the investigation instead.
  The approve/reject tests never paused the graph, so they could not see it. Fixes: the
  `medium_risk_proposal` test fixture, a resume guard in `resume_agent`, and the
  steering rule "a test must exercise what its name claims".
- Stub code reported success for Kubernetes writes that did nothing. Rule added to
  tech.md: "Never report a fix that was not made."
- Tests wrote to the real `argus.db`. Fix: autouse fixtures in `tests/conftest.py`.

### End of phase (November 22)

- All 20 foundation tasks are done. Kiro built T01–T10; Claude Code built T11–T20
  and reviewed T01–T10.
- Numbers at the end of the phase: 443 backend tests (pytest, 6 of them Hypothesis
  properties), 57 frontend tests (Vitest), ruff and mypy strict clean.
- The cluster task (T13) was checked on a real kind cluster, not only written: the
  three broken victims show exactly the signals the fake data imitates (exit code 1,
  `OOMKilled`, `ErrImagePull`), and the two fixes Argus proposes were applied by hand
  and healed the victims (memory limit 256Mi; rollback to revision 1).
- Found while doing that, and written into roadmap task P2-T01 before Phase 2 starts:
  on kind, a crashed container's previous log is sometimes not retrievable, and real
  pods report phase `Running` with the failure in the container state.
- The spec was kept in step with the code in every commit (rule in tech.md). By the
  end, requirements.md had grown from 10 requirement groups to 11 and design.md had
  six correctness properties.
- The first push of the frontend failed CI although every local gate was green: the
  lockfile had been written on Windows and lacked two packages only Linux needs, so
  `npm ci` failed on the runner. The first fix did not hold: `make frontend-check` ran
  `npm install`, which rewrote the lockfile on Windows and removed the two packages
  again. The real fix was to make the make targets install with `npm ci` (which never
  rewrites the lockfile) and to write the lockfile only on Linux (`make frontend-lock`).
  A rule in git-workflow.md ("a push is not finished until CI is green") was added.
- To record after first use inside Kiro: the validator result for the final spec
  files, and whether the two hooks fired.

## Phase 2 — Real monitoring

### Spec: generated by Kiro, changed by review before any code

- Kiro generated `.kiro/specs/phase-2-monitoring/` (requirements, design, tasks) from
  the roadmap in its own layout: user story plus numbered acceptance criteria, and a
  task dependency graph.
- Claude Code reviewed it against the code and the safety rules. What the review
  changed, each of which would have become a bug or a contradiction:
  - A requirement told the Prometheus client to send `WEBHOOK_TOKEN` to Prometheus as
    a bearer token: a secret sent to the wrong system. Removed, and replaced by "no
    Argus secret is sent to Prometheus".
  - The design built the clients inside the `collect_evidence` node, while its own
    requirement said they must be passed in. Now built once at startup and passed in.
  - One criterion mapped a crash loop onto `last_termination_reason`, overwriting the
    real reason (`Error`, `OOMKilled`). The pod status is now a field of its own.
  - The sample mapping code used `[{}]` as a fallback and then read attributes from
    it, and always took the first container of a pod.
  - The task ids did not match the roadmap (the spec's P2-T02 was the roadmap's
    P2-T03, and so on).
  - Missing altogether: one incident per problem, the choice of cluster
    (`KUBERNETES_CONTEXT`), validation of names taken from alert labels.
- The spec was committed first, then the code, and each task was ticked in the commit
  that finished it.

### Property-based tests, and what they caught

- Four properties in design.md, six Hypothesis tests: redaction (the redacted log is
  the same for any two secrets; idempotence), the namespace guard on every read of
  both clients, "any combination of failing reads still yields evidence with a
  warning each", and "only valid names reach a Prometheus query".
- Hypothesis found a flaw in the first version of a property, not in the code: with
  the secret `Authorizatio` the assertion "the secret is not in the output" failed,
  because that string is part of the header name that is kept on purpose. It had
  passed on every earlier run and would have failed at random in CI. The property was
  restated as "the output does not depend on the secret", which is stronger and has
  no such coincidence. tech.md now has the rule.
- Ordinary example tests written from the properties' edge cases found two real bugs:
  the name check accepted `web\n` (a pattern ending in `$` matches before a trailing
  newline), and urllib3 reports "connection refused" as a connect timeout, so an
  unreachable cluster was reported as a slow one.

### The real cluster as the source of truth

- Before writing the fake data and the tests, the kind cluster was read with kubectl
  and its state copied into `backend/tests/kube_fixtures.py` (the official client's own
  model objects). The real-client tests and the integration tests run on that record.
- What the cluster showed that the Phase 1 fake data had wrong: a crash-looping pod has
  phase `Running`; an OOM kill leaves no event on the pod; an image-pull back-off is a
  Normal event whose reason is also `BackOff`; a Deployment in a failed rollout still
  has a healthy pod, which is listed first. The fake data was reshaped to match, so
  the default tests take the same code paths as real data.
- The exit criteria were checked on the cluster itself with `make dev-cluster`: three
  incidents, one per broken app, 60, 90 and 150 seconds after the backend started;
  Alertmanager showed the crash-loop alert of the OOM-killed pod as inhibited; approving
  the memory fix left the Deployment at generation 1 (dry run).

### Steering that changed

- tech.md gained the rules that came out of this phase: cluster text is untrusted and
  is redacted before it is stored; names from alert labels are validated; clients are
  passed in; the namespace guard lives in the base classes; the fake keeps the shape
  of a real cluster; `fullmatch` for untrusted strings; how to state a property.
- roadmap.md records, under Phase 2, what Phases 3, 4 and 6 have to build on.
- New steering file design.md (the "Haunted cluster" design system) for Phase 5.

### Numbers at the end of the phase

- 821 backend tests (14 of them Hypothesis properties), 66 frontend tests, ruff and
  mypy strict clean.
- Each commit of the phase was checked by itself: the staged files were exported to an
  empty folder and the full gate was run there, not only on the working tree.

### To record after use inside Kiro

- The validator result for the Phase 2 spec files as corrected.
- Whether the quality-gate hook ran after the tasks, and what it reported.

### MCP

- No MCP server has been used so far. If one is added (for example a Kubernetes MCP
  server for inspecting the kind cluster from Kiro), record here what it was used for.

### Vibe coding vs spec-driven

- To fill in: which parts were built conversationally and which from spec tasks, with
  one concrete example of each.

## Phase 3 — AI analyzer

### Spec: written by Claude Code, not by Kiro

- For this phase the owner asked Claude Code to write the spec
  (`.kiro/specs/phase-3-analyzer/`), in the layout Kiro used for Phases 1 and 2. The
  commit that added it says so. Kiro did not generate this spec.
- The owner decided seven points before it was committed: no memory fix without a
  known current limit; a memory fix at most doubles; a fifth victim, frozen-specter,
  that a restart really fixes; no crash loop is ever restarted; a fallback is never
  applied by itself; 1200 output tokens; and a freeze on demand for the chaos panel.

### Built in this order, one commit per task

frozen-specter (P3-T08), escalation (T06), pattern rules (T01), guardrails (T03),
prompt (T04), structured output (T02), retry and fallback (T05), recorded answers and
the exit check (T07). Two redaction fixes and two rounds of prompt changes came in
between, each in its own commit, as they were found.

### What property tests and the real systems caught

- Hypothesis found two ways the Phase 2 redaction let a secret through. "bearer" at
  the end of one log line made the bearer rule take the next line's key name as its
  token, so that line's password stayed. "bearer postgres://app:<password>@db" made one
  rule hide a URL from another. Now no rule crosses a line break, and every rule finds
  its secrets in the original text.
- The cluster showed that "never restarted" was the wrong test for a hung process: a
  node restart (Docker Desktop restarting) had given every container two restarts.
- The freeze on demand was first built with a 60-second window. A test on the cluster
  showed that a restart 55 seconds after the freeze froze again. The pod now reads its
  restart annotation instead.
- The real model, in four rounds: it escalated the hung process ("needs a developer"),
  phrased crash-wraith's reason without saying why a restart cannot help, proposed a
  rollback and escalated at the same time, and twice wrote a memory limit as
  `128Mi}],`. Each time the guardrails kept Argus safe, and the prompt (v2 to v4) or
  the guardrails were changed so that the result was also right.

### Numbers at the end of the phase

- 1,191 backend tests (Hypothesis properties among them: guardrails, prompt fences,
  the call budget, fallback never automatic, severity never changes the route,
  redaction line by line and side by side), 75 frontend tests, ruff and mypy strict
  clean.
- Real LLM calls made during the phase: about 35, all with gpt-4o-mini, together about
  one cent.

## Phase 4 — Real fixes

### Spec: written by Claude Code, not by Kiro

- As for Phase 3, the spec (`.kiro/specs/phase-4-executor/`) was written by Claude Code
  in the layout Kiro used for Phases 1 and 2; the commits that added and extended it say
  so. Kiro did not generate it. Each later commit that changed what was built also
  updated the spec, so it describes the code as it is.
- After the first exit check the owner asked for one more thing before any UI work: a
  conversation in Telegram or Slack. Argus fixes what is safe by itself and then says
  what happened and what it changed; before a major fix it says what it wants to do and
  why it asks, and in Telegram the answer is a button. That became requirement R12 and
  tasks P4-T11 to T13, written into the spec before the code.

### Built in this order, one commit per task

The access code first, so that no build of the phase could apply a real fix without
it (P4-T10); then real writes checked against the live Deployment (T01), at most one
write per action (T05), the changes in the incident (T02), verification (T03), the
cooldown (T04), the audit trail (T06), notifications (T08) and the permissions in a
cluster (T07). A fix to the failure note and the integration test of the phase came
after, each in its own commit. Then the three exit-check findings, each a commit, and
the chat: messages in plain words (T11), Telegram with threads (T12), approve or
reject in Telegram (T13).

### What reading, property tests and the real cluster caught

- Reading the installed Kubernetes client before writing the patches: it sends
  `application/json-patch+json` for any body unless told otherwise, so a strategic
  merge patch would have been rejected. Every write names its content type, and a
  test checks the header of each one.
- Review before commit: an action that failed validation would have left a claim
  "started" in the database, which a restart would then have reported as "may or may
  not have been applied". The action is now validated before it is claimed.
- Review after commit: the note of a failed run said "no fix was applied", which a
  live fix can make false. It is now built from the intents.
- The exit check on the kind cluster, first run: Alertmanager delivered an alert about
  a pod deleted a moment before. The evidence had no pod, the model diagnosed a hung app
  with confidence 0.8, and a restart was applied automatically to an app that was only
  starting. A fix for a pod Argus cannot see now waits for a human.
- Second run: an alert about a memory-zombie pod that had just been replaced. The
  evidence was the healthy current pod, and the model still called it "not
  responding" (0.8) and proposed a restart; only the cooldown held it. The guardrails
  now drop a restart of a pod that is running and ready, and the evidence says when
  the alert's pod is gone.
- Third run, with Telegram: an alert about the pod a fix had replaced arrived a minute
  after the fix, and the owner's phone said "memory-zombie needs a human" about an app
  that was fine. Such an alert is now closed as already over, from the evidence alone,
  before the model is asked.
- `httpx` logs the URL of every request at INFO, and a notification URL is a secret.
  A log filter hides it; the same filter later hid the Telegram API addresses, which
  contain the bot token.
- Hypothesis, on the redaction of notifications: a secret that is itself a key name;
  later, with the chat messages, two safe texts side by side that read like a secret
  (a person called "AUTHORIZATION:" followed by Argus's "rejected the fix"). Every
  text a channel sends is now redacted once more, as the last step.
- Reading the message wording against the incidents of the live run: "I was 100%
  sure" became "my confidence was 100%", and a rollback without a revision now names
  the revision it returns to and the image it brings back.

### Numbers at the end of the phase

- 1,626 backend tests and 97 frontend tests; properties 1 to 9 of the phase as
  Hypothesis tests; `make rbac-check`: 29 questions to the cluster, all as wanted.
- The exit check in three runs on the kind cluster (live with the dashboard, dry run,
  live with Telegram), with gpt-4o-mini through OpenRouter: every fix verified healthy
  about 25 seconds after it was written.
