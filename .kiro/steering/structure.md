# Project structure

> **Never create a nested `argus-agent/` folder. The workspace root IS the project
> root. All paths below are relative to the workspace root.**

```
(repository root)/
├── .kiro/                  # specs, steering, hooks (NEVER gitignore this)
│   ├── specs/              # one folder per phase: requirements.md, design.md, tasks.md
│   ├── steering/           # product.md, tech.md, structure.md, git-workflow.md,
│   │                       # roadmap.md, design.md
│   └── hooks/              # agent hooks (*.json)
├── backend/
│   ├── app/
│   │   ├── main.py         # FastAPI app factory
│   │   ├── config.py       # settings
│   │   ├── api/            # HTTP routes, SSE stream, agent runner
│   │   ├── agents/         # graph.py, state.py, evidence.py, diagnosis.py,
│   │   │                   # patterns.py, nodes/
│   │   ├── integrations/   # kubernetes.py (interface), kubernetes_fake.py,
│   │   │                   # kubernetes_real.py, prometheus.py, redaction.py,
│   │   │                   # clients.py (chooses fake or real), llm.py
│   │   ├── actions/        # allowlisted fix actions + registry
│   │   └── db/             # models, session
│   └── tests/              # kube_fixtures.py is the recorded cluster for real-client tests
├── frontend/
├── cluster/
│   ├── kind-config.yaml    # local kind cluster "argus"
│   ├── monitoring/         # Helm values, alert rules, Alertmanager routing
│   └── victims/            # demo apps that break on purpose (namespace "crypt")
├── deploy/                 # manifests for running Argus in a cluster (Phase 6)
├── docs/                   # KIRO-notes.md (running log), later KIRO.md
├── scripts/
├── .github/workflows/      # CI
├── Makefile
├── LICENSE                 # MIT
└── README.md
```
