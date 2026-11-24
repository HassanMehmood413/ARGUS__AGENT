# How we built Argus with Kiro

Argus turns a Kubernetes incident into a bounded, reviewable recovery: Detect,
Investigate, Approve, Fix, Verify. We used Kiro's specifications and steering to
make those boundaries part of the implementation, then tested them against real
workloads. The `.kiro` directory preserves the requirements, designs and task lists.

## Specifications before implementation

Kiro generated the foundation specification and implemented foundation tasks T01
through T10. It also generated the Phase 2 monitoring specification. Each phase
separates requirements, design and implementation tasks; correctness properties
link requirements to tests.

Review made the specification more useful. The first monitoring spec proposed
sending Argus's webhook token to Prometheus. Review removed that and required that
no Argus secret be sent there. It also moved client construction out of individual
agent nodes and into startup, so every run uses the same guarded clients.

The detailed record and review findings are in [KIRO-notes.md](KIRO-notes.md).
Later specifications use the same requirements/design/tasks structure, with review
findings and real-cluster checks recorded alongside implementation. The phase notes
preserve the contribution and review record for each part of the build.

## Steering that changed the result

[tech.md](../.kiro/steering/tech.md) makes risky changes require a human, limits the
action allowlist, protects namespaces and forbids reporting changes that did not
happen. Those rules become executable guards rather than prompt instructions alone.
[design.md](../.kiro/steering/design.md) makes the haunted theme communicate state:
every grave has an icon and plain words, and motion stops for reduced-motion users.

A useful surprise was that 202 passing foundation tests still hid a broken approval
resume path. The tests had never actually paused the graph. Review led to a fixture
that forces approval and a steering rule that a test must exercise what its name
claims. Passing a new input is no longer mistaken for resuming a paused investigation.

## Hooks and property tests

[ruff-on-save.json](../.kiro/hooks/ruff-on-save.json) runs Ruff on Python saves.
[quality-gate-after-task.json](../.kiro/hooks/quality-gate-after-task.json) runs the
backend gate after spec tasks. The continuation adds a matching
[frontend gate](../.kiro/hooks/frontend-quality-gate-after-task.json).
Their commands are exercised by the local gates and CI. Automatic firing inside a
Kiro session still needs a captured execution log; configuration alone is not proof
that a hook ran.

Hypothesis checks properties across generated inputs: unwatched namespaces stay
inaccessible, dry runs do not write, proposals cannot lower their own risk, memory
and replica increases stay bounded, and secrets are redacted. It found two real
redaction leaks involving neighboring lines and overlapping secret formats. The
implementation now finds secrets in the original text before replacing any of them.

The final integration check uses a fresh kind cluster without Prometheus. A file
downloaded through Connect installs Argus; its watcher detects failures, the dashboard
collects approval, and Kubernetes recovery is verified. This checks the boundary
between the specification and the running product, beyond a successful test suite.
