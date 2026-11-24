# Kiro project guide

This directory is part of the source distribution and must stay tracked. It contains
the specifications, steering and hooks used to develop Argus. The project enters
Kiroween 2026 in **Costume Contest**.

## Specifications

Every feature folder under `specs/` contains `requirements.md`, `design.md` and
`tasks.md`. Requirements describe observable behavior; designs link invariants to
tests; tasks are checked only after verification. The folders cover foundation,
monitoring, diagnosis, real fixes, the haunted dashboard, the landing page and
cluster onboarding. The Memos integration spec covers an independent upstream app,
the customer installer and a real outage-to-recovery recording.

Kiro generated the foundation and monitoring specifications and implemented
foundation tasks T01 to T10. Later specifications preserve that structure and are
reviewed against the running implementation. The [build write-up](../docs/KIRO.md)
and [phase notes](../docs/KIRO-notes.md) describe the actual process and findings.

## Steering

- `product.md`: audience, problem and product boundaries, always included.
- `tech.md`: architecture, safety invariants and definition of done, always included.
- `structure.md`: repository layout and root-directory rule, always included.
- `git-workflow.md`: task branches, checks and release discipline, always included.
- `design.md`: actual theme, state language, accessibility and motion, included for
  frontend files.
- `roadmap.md`: phase history and remaining launch requirements, manually included.
- `submission.md`: contest and evidence checks, manually included.

## Hooks

All hooks use the versioned JSON format in `hooks/`. Ruff runs after Python saves;
the backend and frontend gates run after spec tasks. Their commands are also the
documented local and CI gates. Capture a Kiro execution log when demonstrating
automatic hook firing; a configuration file alone is not execution evidence.

Do not put credentials, environment files or private session exports in this folder.
