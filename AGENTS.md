# Agent Instructions

## Project

AgentWorkflow is an educational agent-first engineering project.
Task Manager is its reference application.

The application uses React, TypeScript, Vite, Tailwind CSS and pnpm.

## Context

- Follow the assigned approved change and acceptance criteria.
- Read only the relevant living specifications in specs/.
- An approved change may supersede existing requirements within its scope.
- Archived changes are historical context, not current requirements.
- Follow docs/agent-contract.md for task execution and reporting.
- Read docs/product.md for product behaviour when relevant.
- Read docs/workflow.md for engineering and execution rules when needed.
- Inspect relevant source files and tests only.
- Do not load historical logs, generated reports or unrelated files
  without a specific reason.

## Boundaries

- Work only inside the assigned worktree.
- Keep changes within the task scope.
- Do not modify unrelated files or reformat the entire repository.
- Do not install dependencies or modify dependency configuration.
- Do not commit, push, merge, switch branches or create worktrees.
- Do not change sandbox policies, tooling or quality gates.
- Do not access credentials or attempt to bypass restrictions.
- Request human approval when the task requires a protected operation.

## Engineering

- Prefer simple, typed and maintainable solutions.
- Follow existing React, TypeScript and formatting conventions.
- Preserve accessibility and responsive behaviour.
- Avoid unnecessary abstractions and dependencies.
- Add or update tests for changed behaviour.
- Do not weaken tests merely to make them pass.

## Verification

Run focused checks during implementation.

Before reporting completion, run:

```sh
pnpm --silent run check:json
```

Fix failures introduced by the task.
Report unrelated failures instead of expanding the task scope.

Browser tests and trusted host execution require human review.

## Completion

Report:

- Summary of implemented behaviour.
- Changed files.
- Acceptance criteria status.
- Verification results.
- Remaining risks, blockers or unverified behaviour.

Do not claim that checks passed unless they were executed.
Stop at the human review gate.
