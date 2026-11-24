---
inclusion: always
---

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
│   │   ├── watcher.py      # Argus looks at the watched pods itself, so no
│   │   │                   # Alertmanager is needed (WATCH_INTERVAL_SECONDS)
│   │   ├── alerting/       # the alert rule template the Summoning Circle fills in
│   │   ├── api/            # HTTP routes, SSE stream, agent runner; decisions.py (the
│   │   │                   # claim every decision goes through), telegram.py (presses)
│   │   ├── agents/         # graph.py, state.py, evidence.py, diagnosis.py,
│   │   │                   # patterns.py, guardrails.py, prompt.py, nodes/
│   │   ├── prompts/        # prompt templates, one file per version (never edited)
│   │   ├── integrations/   # kubernetes.py (interface), kubernetes_fake.py,
│   │   │                   # kubernetes_real.py, prometheus.py, redaction.py,
│   │   │                   # clients.py (chooses fake or real), llm.py, notify.py,
│   │                   # messages.py (an incident in plain words), telegram.py,
│   │                   # hidden_urls.py (secret addresses kept out of the logs)
│   │   ├── actions/        # registry (allowlist, execute_action), bounds (against
│   │   │                   # the live Deployment), records, intents (at most once)
│   │   └── db/             # models, session
│   ├── scripts/            # record_llm_fixtures.py (run by hand, with a key),
│   │                       # rbac_check.py (run by make rbac-check),
│   │                       # telegram_check.py (run by make telegram-check)
│   └── tests/              # kube_fixtures.py is the recorded cluster for real-client
│                           # tests; fixtures/llm/ holds recorded LLM answers
├── frontend/             # src/pages/LandingPage.tsx (/), landing/ConnectSection.tsx (#connect),
│                         # src/lib/install.ts (client-only install file),
│                         # src/App.tsx (the dashboard),
│                         # src/components/landing/ (the page's sections, content.ts),
│                         # src/components/magicui/ (Magic UI, MIT, adapted)
├── cluster/
│   ├── kind-config.yaml    # local kind cluster "argus"
│   ├── monitoring/         # Helm values, alert rules, Alertmanager routing
│   ├── rbac/               # binds Argus's permissions in namespace "crypt"
│   └── victims/            # demo apps that break on purpose (namespace "crypt")
├── deploy/                 # RBAC, ConfigMap, Deployment, volume, Service and
│                           # Kustomize install; demo-only chaos RBAC stays separate
├── examples/memos/         # independent upstream app, isolated cluster and recording guide
├── docs/                   # KIRO.md, KIRO-notes.md, VERIFICATION.md,
│                           # SUBMISSION.md, DEMO.md and screenshots in images/
├── scripts/
├── .github/workflows/      # CI
├── Makefile
├── LICENSE                 # MIT
└── README.md
```
