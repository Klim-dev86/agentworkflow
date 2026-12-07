# AgentWorkflow

An agent-first, human-led frontend engineering workflow
using a minimal Task Manager application as a reference project.

## Project Purpose

AgentWorkflow is an educational environment for agent-first
software development. Task Manager is its reference application.

The goal is to validate engineering practices before building
a separate reusable agent development framework.

## Engineering Workflow

Development uses isolated Git worktrees, sandboxed Codex sessions,
deterministic quality gates and human-controlled acceptance.

See:

- [Product specification](docs/product.md)
- [Engineering workflow](docs/workflow.md)
- [Agent instructions](AGENTS.md)
- [Agent task contract](docs/agent-contract.md)
- [Task specification template](specs/_template.md)

## Worktree Manager

The trusted, project-specific CLI is installed outside the repository:

```sh
AW="$HOME/.agentworkflow/bin/aw-worktree"

"$AW" list
"$AW" status feature-a
"$AW" check feature-a
```

The validated manager source is preserved in
[tooling/aw-worktree.py](tooling/aw-worktree.py).

Trusted host execution requires human review.
Do not execute agent-modified tooling without approval.

The current manager uses a fixed engineering baseline.
Update that baseline before creating real feature worktrees
from the integrated documentation checkpoint.

## Current Status

Engineering baseline only. Product features are not implemented yet.

Universal project support and a management dashboard are deferred
to a separate future framework.
