# Kiro notes — running log

Raw material for `docs/KIRO.md` (roadmap task P6-T07). Add to it at the end of every
phase. Only write down what really happened; examples must be things that can be
pointed at in the repository.

## How the work is split

- **Kiro** generates the specs, builds the haunted UI (Phase 5) and writes the cluster
  and deployment manifests. Kiro built foundation tasks T01–T10.
- **Claude Code** builds the backend on `claude/<phase>` branches and reviews Kiro's
  tasks. It also built the plain Phase 1 frontend (T11, T12) and the Phase 1 follow-up
  tasks (T14–T20).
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

### MCP

- No MCP server has been used so far. If one is added (for example a Kubernetes MCP
  server for inspecting the kind cluster from Kiro), record here what it was used for.

### Vibe coding vs spec-driven

- To fill in: which parts were built conversationally and which from spec tasks, with
  one concrete example of each.
