# Project structure

> **Never create a nested `argus-agent/` folder. The workspace root IS the project
> root. All paths below are relative to the workspace root.**

```
(repository root)/
├── .kiro/                  # specs, steering, hooks (NEVER gitignore this)
│   ├── specs/              # one folder per phase: requirements.md, design.md, tasks.md
│   ├── steering/           # product.md, tech.md, structure.md
│   └── hooks/              # agent hooks (*.json)
├── backend/
│   ├── app/
│   │   ├── main.py         # FastAPI app factory
│   │   ├── config.py       # settings
│   │   ├── api/            # HTTP routes, SSE stream, agent runner
│   │   ├── agents/         # graph.py, state.py, nodes/
│   │   ├── integrations/   # kubernetes.py, prometheus.py, llm.py
│   │   ├── actions/        # allowlisted fix actions + registry
│   │   └── db/             # models, session
│   └── tests/
├── frontend/
├── cluster/
│   ├── kind-config.yaml
│   ├── monitoring/         # Helm values
│   └── victims/            # demo apps that break on purpose
├── scripts/
├── Makefile
├── LICENSE                 # MIT
└── README.md
```
