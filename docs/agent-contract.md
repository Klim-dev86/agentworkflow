# Agent Task Contract

## Input

An approved task specification is the source of task requirements.

The specification must be available inside the assigned worktree
before the agent session starts.

Follow AGENTS.md and applicable project documentation.

## Execution

1. Read the assigned specification.
2. Inspect relevant implementation and tests.
3. Identify constraints and a minimal implementation approach.
4. Implement the requested behaviour.
5. Add or update relevant behavioural tests.
6. Run focused verification.
7. Run the final sandbox quality gate.
8. Report completion and stop for human review.

Avoid unrelated exploration, refactoring and repeated full checks.

## Escalation

Stop and request clarification when:

- Requirements are materially ambiguous or contradictory.
- A protected operation is necessary.
- The task requires changes outside its approved scope.
- A dependency or environment issue prevents verification.
- Continuing would risk existing work or data.

Resolve ordinary implementation details independently.

Do not repeatedly retry unchanged failing commands.
Investigate failures before retrying.

## Completion Report

Use the following structure.

### Summary

<Implemented behaviour.>

### Changed Files

<Relevant files and reasons for changes.>

### Acceptance Criteria

<Each criterion: passed, failed or not verified, with evidence.>

### Verification

<Executed commands and actual results.>

### Risks and Blockers

<Remaining issues or none identified.>

Keep the report concise, targeting 200 words or fewer.

## Completion Boundary

Implementation completion does not mean human acceptance.

Passing tests does not establish that all requirements are satisfied.

Do not modify acceptance criteria or weaken existing checks
to obtain a passing result.

Report unverified criteria explicitly.

The human operator owns final acceptance, Git mutations
and integration decisions.
