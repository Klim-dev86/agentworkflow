# Agent Task Contract

## Input

The approved change package defines the target behaviour, scope and acceptance
criteria. Living specifications define current behaviour; the proposed spec.patch
may add or supersede requirements. A newly proposed specification need not exist
in specs/ until synchronization after acceptance.

The approved package must be available in the assigned worktree before execution.

Follow AGENTS.md and applicable project documentation.

## Execution

### Automated stages

1. Read the selected skill, approved change and relevant current files.
2. Produce complete draft files only at the assigned staging paths.
3. Preserve all real project files; the runner promotes and verifies drafts.
4. Report changed draft paths, relevant criteria and unverified behaviour; stop.

Test writing precedes implementation. The runner must verify RED and freeze the
tests before implementation. Implementation and fix stages may not change tests.
Do not run quality gates, permission probes or protected operations in draft stages.
Stop and report blockers rather than requesting permission escalation.

### Interactive work

For separately authorized interactive work, follow the approved task scope, write
behavioural tests before implementation, run focused checks and the sandbox quality
gate, then stop for human review. Interactive work is not an automated TDD run.

Avoid unrelated exploration, refactoring and repeated full checks.

## Escalation

Stop and report a blocker (request clarification in interactive mode) when:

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
