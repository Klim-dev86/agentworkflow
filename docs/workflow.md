# Engineering Workflow

## Execution Boundaries

The agent operates inside an isolated worktree using aw-codex.

Agent operations include source editing, focused tests, type checking,
linting, formatting checks, coverage and production builds.

Trusted host operations include dependency installation, Git mutations,
dev servers, browser tests and final integration.

Only the human operator or a reviewed trusted runner performs trusted host
operations. Human approval is required at the defined review and acceptance gates.

Before trusted execution, review changed executable inputs, including
source, scripts, tests, configuration and dependency state.

Git diff alone cannot establish node_modules integrity.
Re-provision dependencies from the trusted lockfile when necessary.

Stop the worktree dev server before starting an agent session.

## Specification Management

- docs/product.md defines product goals and boundaries.
- specs/ contains the current approved behaviour.
- Proposed changes describe intended changes to existing requirements.
- Approved requirements must not be weakened during implementation.
- Synchronize living specifications only after human acceptance.
- Integrate implementation, tests and specification changes together.
- Preserve completed change specifications in changes/archive/.
- Stop for human review if requirements conflict.

## Development Lifecycle

Automated draft stages use the repository skills under .agents/skills/.
The trusted runner prepares the contract and baseline, promotes test drafts,
verifies RED, freezes tests, promotes implementation drafts and verifies GREEN.
It owns retries and verification; the agent writes only into its assigned staging
directory. Independent evaluation and reviewed host acceptance remain required.
The unified workflow is enabled only after integration validation.

The separately authorized interactive lifecycle is:

1. Prepare and approve a task specification.
2. Create and provision an isolated worktree.
3. Run the agent against the approved specification.
4. Run sandbox quality gates.
5. Review the diff and acceptance criteria.
6. Run approved host acceptance checks.
7. Perform visual review when relevant.
8. Commit and integrate changes after human approval.
9. Stop and safely remove the worktree.

## Quality Gates

Agent-side commands:

```sh
pnpm run typecheck
pnpm run lint
pnpm run format:check
pnpm run test
pnpm run test:coverage
pnpm run build
pnpm --silent run check:json
```

Trusted host acceptance:

```sh
pnpm run check:host
```

Use Prettier only on files relevant to the task when writing changes.

## Testing

- Vitest for unit and component testing.
- React Testing Library for component behaviour.
- Node is the default Vitest environment.
- Use jsdom explicitly for DOM-dependent tests.
- Playwright for browser acceptance on desktop and mobile.
- Prefer behavioural assertions over implementation details.
- Test failures and relevant edge cases.
- Coverage is diagnostic; no global threshold is enforced yet.

## Parallel Development

One task, one branch, one worktree and one active writer.

Dependencies, build artifacts and reports are worktree-local.

Dev ports are 5173 plus the allocated slot.
E2E ports are 6101 plus the allocated slot.

Servers bind to loopback and use strict ports.

## Worktree Manager

The trusted CLI is installed at:

`~/.agentworkflow/bin/aw-worktree`

Its validated source snapshot is tooling/aw-worktree.py.

The current manager version is 0.5.

The snapshot is reference material, not a trusted executable.
Do not automatically install or execute an agent-modified snapshot.

New worktrees use the current local main commit as their baseline.
Existing worktrees retain their original base commits.
The integration checkout must be clean before creating new tasks.

## Recovery

Preserve work and diagnostic evidence on failure.

Do not force-remove worktrees, discard uncommitted changes or
signal processes with unverified identities.

Manager leases coordinate manager operations only.
They do not prevent arbitrary external commands.

If registry integrity or process ownership is uncertain,
stop and request human review.
