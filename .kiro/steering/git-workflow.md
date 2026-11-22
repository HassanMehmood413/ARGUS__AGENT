# Git workflow

`main` is always runnable. Every commit on it passes the quality gate.

## Two builders, two working folders

| Builder | Folder                 | Branch            | Area it may change                                  |
|---------|------------------------|-------------------|-----------------------------------------------------|
| Kiro    | main checkout          | `main`            | `frontend/`, `cluster/`, `deploy/`, `.kiro/specs/`  |
| Claude  | separate git worktree  | `claude/<phase>`  | `backend/`, `.github/`, `.kiro/` reviews, `docs/`   |

A builder never edits the other builder's area. If a task needs a change there, write
down what is needed and let the owner make it. Exceptions, recorded per task in
roadmap.md: Claude built the plain Phase 1 frontend (T11, T12), the cluster files of
Phase 1 and Phase 2 (T13, P2-T05, P2-T06) and the plain UI part of P2-T07, so that each
phase could be finished and checked on the real cluster. `frontend/`, `cluster/` and
`deploy/` belong to Kiro from Phase 5 on.

## Finishing a task

1. Run the gate for the area you changed:
   - backend: `make backend-check` (ruff, mypy strict, full pytest suite)
   - frontend: `make frontend-check` (typecheck, tests, build)
   - frontend dependencies changed: run `make frontend-lock` first, then the gate. The
     lockfile is always written on Linux (in Docker): npm on Windows or macOS leaves out
     packages only Linux needs, and CI runs on Linux. Install with `npm ci` (which is
     what the make targets do), never with a bare `npm install`.
   - the change touched keys, tokens or `.env` handling: also `make secret-scan`
     (gitleaks over every commit; CI runs the same scan on each push).
2. Stage only the files of this task, by path. Never `git add -A` or `git add .`.
3. One task, one commit.
4. Kiro: `git pull --ff-only`, then push `main`.
   Claude: commit on the branch and stop. The human merges and pushes:

   ```
   git merge --ff-only claude/<phase>      # in the main checkout
   git push origin main
   ```

   If the fast-forward is refused because `main` moved, the branch owner rebases the
   branch onto `main`, re-runs the gate, and the merge is tried again.

## Commit messages

Conventional Commits: `<type>(<scope>): <summary>`.

- Types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`, `ci`.
- Scopes: `api`, `agent`, `actions`, `k8s`, `llm`, `db`, `config`, `ui`, `cluster`,
  `deploy`, `spec`, `design`.
- Summary: imperative, lower case, at most 72 characters, no trailing period.
- Body (when it helps): what changed and why, wrapped at 72 characters.
- Last line of the body names the task: `Task: P2-T03`.

Example:

```
feat(api): add manual incident trigger

POST /api/v1/incidents starts an investigation for a named fake
scenario, so the dashboard can be demonstrated without a cluster.

Task: T16
```

## Never

- Never commit `.env`, `*.db`, API keys, tokens, `node_modules/` or `.venv/`.
- Never force-push `main` and never rewrite commits that have been pushed.
- Never skip hooks or checks (`--no-verify`).
- Never commit with the gate failing "to fix it later".
- Never call a push finished before CI on GitHub is green for that commit. A gate that
  passes on your machine can still fail on the Linux runner.
- Never tick a task in tasks.md in a commit that does not contain the finished task.

## Tags

When a phase's exit criteria pass on `main`, the human creates the annotated tag from
the roadmap and pushes it:

```
git tag -a phase-1-foundation -m "Phase 1: foundation"
git push origin phase-1-foundation
```
